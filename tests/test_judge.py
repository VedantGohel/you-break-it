import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from evals.judge import (
    Clarity,
    MistralJudge,
    choose_reports,
    compare_scores,
    judge_budget,
    score_reports,
    write_sample,
)
from evals.run import CallBudget, Paused
from repair.model import Answer, ModelError
from repair.settings import JUDGE, JUDGE_LIMITS
from repair.tracing import cost_of

STRATEGIES = ("everything", "focused", "focused_memory")


class Judge:
    name = "judge"

    def __init__(self):
        self.prompts = []

    def ask(self, prompt, shape):
        self.prompts.append(prompt)
        return Answer(Clarity(reason="Clear.", score=4), 500, 50)


def patient_budget(folder) -> CallBudget:
    budget = judge_budget(folder)
    budget.sleep = lambda seconds: None
    return budget


def finished_runs() -> list[dict]:
    outcomes = ["fixed"] * 30 + ["rolled_back"] * 3 + ["asked_human"] * 3
    runs = [(strategy, outcome) for strategy in STRATEGIES for outcome in outcomes]
    runs += [("focused", "restored"), ("focused_memory", "restored")]
    return [
        {
            "run_id": f"run-{number}",
            "strategy": strategy,
            "outcome": outcome,
            "report": {"what_happened": f"Report {number}"},
        }
        for number, (strategy, outcome) in enumerate(runs)
    ]


def rows_of(sheet) -> list[dict]:
    with sheet.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_sample_covers_every_strategy_and_outcome():
    runs = finished_runs()
    chosen = choose_reports(runs)
    assert len({run["run_id"] for run in chosen}) == JUDGE_LIMITS.reports
    kinds = {(run["strategy"], run["outcome"]) for run in runs}
    assert {(run["strategy"], run["outcome"]) for run in chosen} == kinds
    counts = [sum(run["strategy"] == name for run in chosen) for name in STRATEGIES]
    assert max(counts) - min(counts) <= 1
    assert chosen == choose_reports(runs)


def test_sheet_hides_the_strategy_and_the_judges_score(tmp_path):
    sample, sheet, judged = (tmp_path / name for name in ("sample.json", "sheet.csv", "ai.jsonl"))
    write_sample(finished_runs(), sample, sheet)
    judge, budget = Judge(), patient_budget(tmp_path)
    score_reports(finished_runs(), judge, budget, sample, judged)
    score_reports(finished_runs(), judge, budget, sample, judged)
    assert len(judge.prompts) == JUDGE_LIMITS.reports
    assert compare_scores(sheet, judged) == {"checked": 0}

    rows = rows_of(sheet)
    assert list(rows[0]) == ["number", "report", "my_score"]
    assert rows[0]["report"].partition(": ")[2] in judge.prompts[0]
    rows[0]["my_score"], rows[1]["my_score"] = "4", "5"
    with sheet.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert compare_scores(sheet, judged) == {"checked": 2, "same_score": 0.5, "within_one": 1.0}


def test_judge_never_goes_past_its_own_call_limit(tmp_path):
    sample, sheet, judged = (tmp_path / name for name in ("sample.json", "sheet.csv", "ai.jsonl"))
    write_sample(finished_runs(), sample, sheet)
    budget = patient_budget(tmp_path)
    # A failed call before this run counts too.
    budget.count_one(0.001)
    judge = Judge()
    with pytest.raises(Paused):
        score_reports(finished_runs(), judge, budget, sample, judged)
    assert len(judge.prompts) == JUDGE_LIMITS.calls - 1
    spent = 0.001 + cost_of(500, 50, JUDGE) * len(judge.prompts)
    assert budget.read()["dollars"] == pytest.approx(spent)


def reply_with(status: int, body: dict) -> tuple[HTTPServer, list[dict]]:
    requests = []

    class Reply(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *arguments):
            pass

    server = HTTPServer(("127.0.0.1", 0), Reply)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, requests


def ask_local_server(monkeypatch, server: HTTPServer) -> Answer:
    monkeypatch.setenv("MISTRAL_API_KEY", "not-a-real-key")
    monkeypatch.setenv("MISTRAL_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        return MistralJudge().ask("prompt", Clarity)
    finally:
        server.shutdown()
        server.server_close()


def test_mistral_answer_is_read_with_its_token_counts(monkeypatch):
    # The model sends its reasoning first and then the answer.
    thinking = {"type": "thinking", "thinking": [{"type": "text", "text": "Is it clear?"}]}
    text = {"type": "text", "text": '{"reason": "Clear.", "score": 5}'}
    message = {"role": "assistant", "content": [thinking, text]}
    body = {
        "id": "1",
        "model": JUDGE.name,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320},
    }
    server, requests = reply_with(200, body)
    answer = ask_local_server(monkeypatch, server)
    assert answer == Answer(Clarity(reason="Clear.", score=5), 300, 20)
    assert requests[0]["model"] == JUDGE.name
    assert requests[0]["reasoning_effort"] == "low"


@pytest.mark.parametrize("status", [401, 429, 503])
def test_one_report_sends_one_request_even_when_it_fails(monkeypatch, status):
    server, requests = reply_with(status, {"message": "refused"})
    with pytest.raises(ModelError):
        ask_local_server(monkeypatch, server)
    assert len(requests) == 1
