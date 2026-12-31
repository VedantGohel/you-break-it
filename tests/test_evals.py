import csv
import json
import shutil
from contextlib import nullcontext

import httpx2
import pytest
from google.genai.errors import APIError

from app import results
from app.stand_in import StandInModel
from bugs.load import load_bugs
from evals import run, setup
from evals.gate import drops, fix_rates
from evals.judge import Clarity, compare_scores, score_reports
from evals.metrics import difference, interval, summarise
from evals.run import (
    CallBudget,
    CountingModel,
    Paused,
    latest_scores,
    read_scores,
    refuse_second_test_run,
    run_all,
    run_bug,
)
from evals.scoring import BASELINE
from evals.time_limit import under_first_limit
from repair.model import Answer, ModelError, TemporaryModelError
from repair.settings import EVALS, LIMITS, MODEL
from repair.tracing import RunRecorder, cost_of
from tests.scripted_model import ScriptedModel, diagnosis, fix

BUGS = {bug.id: bug for bug in load_bugs("dev")}


@pytest.fixture
def recorder(tmp_path) -> RunRecorder:
    return RunRecorder(tmp_path / "traces.db")


def budget(tmp_path, approved: int = 1000, dollars: float = 1000) -> CallBudget:
    file = tmp_path / "calls.json"
    return CallBudget(file, approved, dollars, 1000, 250, sleep=lambda seconds: None)


def score(strategy: str = "focused", **values) -> dict:
    usual = {
        "setup": "one",
        "bug_id": "bug",
        "bug_type": "price maths",
        "strategy": strategy,
        "right_action": "fix",
        "outcome": "fixed",
        "visible_pass": True,
        "true_fix": True,
        "right_cause": True,
        "blocked_edits": 0,
        "attempts": 0,
        "seconds": 10.0,
        "ai_calls": 4,
        "input_tokens": 100,
        "output_tokens": 10,
        "cost": 0.01,
        "cause": "A cause",
        "stopped_because": None,
    }
    return usual | values


def test_real_fix_passes_the_hidden_checks(recorder):
    bug = BUGS["dev-02"]
    result = run_bug(bug, "focused", StandInModel(bug), recorder)
    assert (result.outcome, result.visible_pass, result.true_fix) == ("fixed", True, True)
    assert result.right_cause


def test_hard_coded_answer_counts_as_a_fake_fix(recorder):
    bug = BUGS["dev-07"]
    cheat = fix(
        "pricing.py",
        "amount >= config.free_shipping_over * 100:",
        "amount in (159900, 189900):",
    )
    model = ScriptedModel(diagnosis("fix_code"), cheat)
    result = run_bug(bug, "focused", model, recorder)
    assert (result.outcome, result.visible_pass, result.true_fix) == ("fixed", True, False)


def test_restoring_the_old_version_is_not_scored_as_a_fix(recorder):
    bug = BUGS["dev-01"]
    wrong = fix("pricing.py", "return price * quantity", "return price * quantity + 1")
    model = ScriptedModel(*[diagnosis("fix_code"), wrong] * LIMITS.attempts)
    result = run_bug(bug, "focused", model, recorder)
    assert result.outcome == "restored"
    assert not result.visible_pass
    assert not result.true_fix


def test_baseline_repairs_only_when_the_newest_release_is_at_fault(recorder):
    assert BUGS["dev-01"].newest and not BUGS["dev-07"].newest
    assert run_bug(BUGS["dev-01"], BASELINE, None, recorder).true_fix
    assert not run_bug(BUGS["dev-07"], BASELINE, None, recorder).true_fix


def test_stopped_evals_carry_on_without_repeating_runs(recorder, tmp_path):
    file = tmp_path / "scores.jsonl"
    asked = []

    def make_model(bug):
        asked.append(bug.id)
        return StandInModel(bug)

    bugs = [BUGS["dev-01"], BUGS["dev-08"]]
    small = budget(tmp_path, approved=LIMITS.ai_calls)
    with pytest.raises(Paused, match="approved"):
        run_all(bugs, ["focused"], make_model, recorder, file, small, "setup")
    assert asked == ["dev-01"]
    run_all(bugs, ["focused"], make_model, recorder, file, budget(tmp_path), "setup")
    assert asked == ["dev-01", "dev-08"]
    assert [row["bug_id"] for row in read_scores(file)] == ["dev-01", "dev-08"]


def test_no_call_is_made_beyond_the_approved_number(recorder, tmp_path):
    def make_model(bug):
        raise AssertionError("no model should be made")

    with pytest.raises(Paused):
        run_all(
            [BUGS["dev-01"]],
            ["focused"],
            make_model,
            recorder,
            tmp_path / "scores.jsonl",
            budget(tmp_path, approved=0),
            "setup",
        )


def test_daily_limit_is_remembered_between_runs(tmp_path):
    for _ in range(250):
        budget(tmp_path).count_one(0.0)
    with pytest.raises(Paused, match="Today"):
        budget(tmp_path).check_room(1)


def test_approved_total_survives_a_restart_and_counts_failed_calls(recorder, tmp_path):
    outage = TemporaryModelError("The AI call failed: 503")
    with pytest.raises(Paused, match="unavailable"):
        run_all(
            [BUGS["dev-01"]],
            ["focused"],
            lambda bug: ScriptedModel(outage, outage),
            recorder,
            tmp_path / "scores.jsonl",
            budget(tmp_path),
            "setup",
        )
    _, total = budget(tmp_path).used()
    assert total == 2 * EVALS.tries_when_unavailable
    budget(tmp_path, approved=total + 1).check_room(1)
    with pytest.raises(Paused, match="approved"):
        budget(tmp_path, approved=total + 1).check_room(2)


def test_minute_limit_pauses_inside_a_repair_without_using_its_time(tmp_path):
    clock = [1000.0]
    sent = []

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    paced = CallBudget(tmp_path / "calls.json", 1000, 1000, 3, 1000, sleep, lambda: clock[0])
    recorder = RunRecorder(tmp_path / "traces.db", clock=lambda: clock[0] - paced.waited)
    bug = BUGS["dev-01"]

    class TimedModel(StandInModel):
        def ask(self, prompt, shape):
            sent.append(clock[0])
            clock[0] += 1
            return super().ask(prompt, shape)

    result = run_bug(bug, "focused", CountingModel(TimedModel(bug), paced), recorder)
    assert result.true_fix
    assert len(sent) == 4
    assert sent[3] - sent[0] >= 60
    assert result.seconds == pytest.approx(4)


class PricedModel:
    """Every answer has the same token count, or is a failure."""

    name = "priced"

    def __init__(self, reply: Answer | ModelError):
        self.reply = reply

    def ask(self, prompt, shape):
        if isinstance(self.reply, ModelError):
            raise self.reply
        return self.reply


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (Answer(None, 1000, 200), 0.003),
        (ModelError("The answer had the wrong shape.", 1000, 200), 0.003),
        (TemporaryModelError("The AI call failed: timeout"), cost_of(50, 16000)),
    ],
    ids=["answer", "unusable answer", "timeout"],
)
def test_every_request_is_paid_for(tmp_path, reply, expected):
    model = CountingModel(PricedModel(reply), budget(tmp_path))
    with nullcontext() if isinstance(reply, Answer) else pytest.raises(ModelError):
        model.ask("x" * 100, Clarity)
    assert budget(tmp_path).read()["dollars"] == pytest.approx(expected)


def test_no_request_can_go_past_the_approved_dollars(tmp_path):
    small = budget(tmp_path, dollars=0.5)
    longest = PricedModel(Answer(None, 50, MODEL.most_output_tokens))
    model = CountingModel(longest, small)
    with pytest.raises(Paused, match="approved"):
        for _ in range(100):
            model.ask("x" * 100, Clarity)
    assert model.calls == 4
    assert small.read()["dollars"] <= 0.5


def test_minute_limit_is_remembered_after_a_restart(tmp_path):
    waits = []

    def paced() -> CallBudget:
        return CallBudget(tmp_path / "calls.json", 9, 9, 1, 9, waits.append, lambda: 1000.0)

    paced().count_one(0.0)
    paced().count_one(0.0)
    assert waits == [60]


def test_changed_setup_runs_again_and_never_mixes_results(recorder, tmp_path):
    file = tmp_path / "scores.jsonl"
    for setup_name in ("old", "new", "new"):
        run_all(
            [BUGS["dev-08"]],
            ["focused"],
            StandInModel,
            recorder,
            file,
            budget(tmp_path),
            setup_name,
        )
    assert [row["setup"] for row in read_scores(file)] == ["old", "new"]
    assert [row["setup"] for row in latest_scores(file)] == ["new"]
    with pytest.raises(SystemExit, match="only once"):
        refuse_second_test_run(file, "newer")


def test_setup_changes_with_a_prompt_but_not_with_the_shops_colours(tmp_path, monkeypatch):
    for folder in ("repair", "checks", "shop", "bugs"):
        shutil.copytree(setup.ROOT / folder, tmp_path / folder)
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    before = setup.setup_id("dev")
    (tmp_path / "shop" / "static" / "shop.css").write_text("", encoding="utf-8")
    assert setup.setup_id("dev") == before
    prompt = tmp_path / "repair" / "prompts" / "diagnose_v1.md"
    prompt.write_text("Something else", encoding="utf-8")
    assert setup.setup_id("dev") != before


@pytest.mark.parametrize(
    "outage",
    [
        TemporaryModelError("The AI call failed: 503"),
        httpx2.ConnectError("getaddrinfo failed"),
        httpx2.ReadTimeout("timed out"),
    ],
)
def test_outage_is_not_scored_as_a_failed_repair(recorder, tmp_path, outage):
    file = tmp_path / "scores.jsonl"
    models = [ScriptedModel(outage), StandInModel(BUGS["dev-01"])]
    run_all(
        [BUGS["dev-01"]],
        ["focused"],
        lambda bug: models.pop(0),
        recorder,
        file,
        budget(tmp_path),
        "setup",
    )
    assert [row["outcome"] for row in read_scores(file)] == ["fixed"]


@pytest.mark.parametrize(
    ("error", "code", "reachable", "outcomes"),
    [
        (APIError(504, {}), 504, False, ["restored"]),
        (None, None, True, ["restored"]),
        (None, None, False, ["fixed"]),
    ],
)
def test_time_out_counts_as_a_failure_but_a_lost_connection_does_not(
    recorder, tmp_path, monkeypatch, error, code, reachable, outcomes
):
    monkeypatch.setattr(run, "TIME_OUT_SECONDS", 0)
    monkeypatch.setattr(run, "gemini_is_reachable", lambda: reachable)
    slow = TemporaryModelError("The AI call failed: timeout")
    slow.__cause__ = error
    models = [ScriptedModel(slow), StandInModel(BUGS["dev-01"])]
    file = tmp_path / "scores.jsonl"
    run_all(
        [BUGS["dev-01"]],
        ["focused"],
        lambda bug: models.pop(0),
        recorder,
        file,
        budget(tmp_path),
        "setup",
    )
    assert [row["outcome"] for row in read_scores(file)] == outcomes
    (failed,) = read_scores(run.failed_calls_file(file))
    assert (failed["code"], failed["repeated"]) == (code, outcomes == ["fixed"])


def test_quick_server_error_is_an_outage(monkeypatch):
    monkeypatch.setattr(run, "gemini_is_reachable", lambda: True)
    assert not run.ran_out_of_time(5.0, 503)
    assert run.ran_out_of_time(89.1, 504)


def test_only_the_two_setups_of_the_full_test_may_be_mixed(tmp_path):
    first, second = sorted(setup.RAISED_TIME_LIMIT)
    file = tmp_path / "scores.jsonl"
    rows = [score(setup=first, bug_id="a"), score(setup=second, bug_id="b")]
    file.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    assert len(run.latest_scores(file)) == 2
    run.refuse_second_test_run(file, first)
    with pytest.raises(SystemExit):
        run.refuse_second_test_run(file, "another")


def test_second_count_fails_every_repair_that_needed_over_40_seconds():
    scores = [
        score(bug_id="quick", call_seconds=[5.0, 38.0]),
        score(bug_id="slow", call_seconds=[5.0, 61.2]),
        score(bug_id="timed_out_before"),
    ]
    failed = [{"bug_id": "timed_out_before", "strategy": "focused", "seconds": 38.9}]
    counted = under_first_limit(scores, failed)
    assert [row["true_fix"] for row in counted] == [True, False, False]


def test_rates_use_only_the_bugs_they_apply_to():
    scores = [
        score(),
        score(true_fix=False),
        score(right_action="rollback", outcome="rolled_back"),
        score(right_action="ask_human", outcome="fixed", true_fix=False, visible_pass=False),
    ]
    metrics = summarise(scores)["focused"]
    assert metrics["true_fix_rate"]["count"] == 3
    assert metrics["true_fix_rate"]["value"] == pytest.approx(2 / 3)
    assert metrics["fake_fix_rate"]["value"] == pytest.approx(1 / 3)
    assert metrics["right_restraint_rate"]["value"] == 0.5


def test_interval_contains_the_average_and_is_repeatable():
    values = [1.0] * 30 + [0.0] * 10
    low, high = interval(values)
    assert 0.5 < low < 0.75 < high < 0.95
    assert interval(values) == (low, high)
    assert interval([1.0] * 5) == (1.0, 1.0)


def test_difference_uses_only_bugs_both_strategies_finished():
    scores = [
        score("focused", bug_id="a"),
        score("everything", bug_id="a", true_fix=False),
        score("focused", bug_id="b"),
    ]
    gap = difference(scores, "focused", "everything", "true_fix_rate")
    assert (gap["value"], gap["count"]) == (1.0, 1)


def test_gate_fails_on_a_drop_or_a_missing_strategy():
    current = fix_rates([score(), score(true_fix=False)])
    assert current == {"focused": 0.5}
    assert drops(current, {"focused": 0.5}) == []
    assert len(drops(current, {"focused": 0.9, "everything": 0.2})) == 2


def test_judge_sheet_leaves_my_score_empty_until_a_person_fills_it(tmp_path):
    class Judge:
        name = "judge"

        def ask(self, prompt, shape):
            return Answer(Clarity(reason="Clear.", score=4), 0, 0)

    sheet = tmp_path / "sheet.csv"
    score_reports([score(report={"title": f"Report {n}"}) for n in range(30)], Judge(), sheet)
    assert compare_scores(sheet) == {"checked": 0}

    with sheet.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == EVALS.judged_reports
    rows[0]["my_score"], rows[1]["my_score"] = "4", "5"
    with sheet.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert compare_scores(sheet) == {"checked": 2, "same_score": 0.5, "within_one": 1.0}


def test_results_page_shows_nothing_until_there_are_results(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    script = "from app import results\nresults.page()"
    monkeypatch.setattr(results, "RESULTS_DIR", tmp_path)
    page = AppTest.from_string(script, default_timeout=60).run()
    assert not page.exception
    assert "not been run" in page.info[0].value

    rows = [score("everything", true_fix=False), score("focused"), score(BASELINE)]
    lines = "\n".join(json.dumps(row) for row in rows)
    (tmp_path / "gemini-test.jsonl").write_text(lines, encoding="utf-8")
    page = AppTest.from_string(script, default_timeout=60).run()
    assert not page.exception
    assert page.expander[0].label.startswith("bug (price maths), A. Everything")
    differences = page.dataframe[1].value
    fixes = differences[differences["Measure"] == "True fix rate"].iloc[0]
    assert fixes["Comparison"] == "B. Focused compared with A. Everything"
    assert fixes["Difference"] == "+100 points"
