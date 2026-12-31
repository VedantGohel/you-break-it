"""Another company's AI scores how clear the incident reports are. A person checks its scores.

python -m evals.judge sample    picks the reports and writes reports_to_check.csv, for a person
python -m evals.judge score     asks the AI judge, and carries on where it stopped
python -m evals.judge compare   reads the my_score column and reports the agreement
"""

import argparse
import csv
import json
import random
import sys
from pathlib import Path
from typing import Literal

import httpx
from langchain_core.exceptions import LangChainException
from langchain_mistralai import ChatMistralAI
from pydantic import BaseModel, Field

from evals.run import (
    RESULTS_DIR,
    TRACES_DIR,
    CallBudget,
    CountingModel,
    Paused,
    latest_scores,
    read_scores,
)
from evals.scoring import JUDGE_AGREEMENT, results_file
from repair.model import Answer, ModelError, RepairModel
from repair.prompts.load import fill_prompt
from repair.settings import JUDGE, JUDGE_LIMITS

SAMPLE = RESULTS_DIR / "judge_sample.json"
SHEET = RESULTS_DIR / "reports_to_check.csv"
JUDGE_SCORES = RESULTS_DIR / "judge_scores.jsonl"
SEED = 7


class Clarity(BaseModel):
    reason: str = Field(description="One sentence")
    score: Literal[1, 2, 3, 4, 5] = Field(description="1 is confusing, 5 is completely clear")


class MistralJudge:
    """Reads its key from the MISTRAL_API_KEY environment variable."""

    name = JUDGE.name

    def __init__(self) -> None:
        # max_retries counts tries, so 1 means a report is never sent twice.
        self.chat = ChatMistralAI(
            model=JUDGE.name,
            timeout=JUDGE.timeout_seconds,
            max_tokens=JUDGE.most_output_tokens,
            max_retries=1,
            reasoning_effort="low",
            temperature=0,
        )

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        structured = self.chat.with_structured_output(shape, method="json_schema", include_raw=True)
        try:
            reply = structured.invoke(prompt)
        except (httpx.HTTPError, LangChainException) as error:
            raise ModelError(f"The AI judge failed: {type(error).__name__}") from error
        usage = reply["raw"].usage_metadata or {}
        tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        if reply["parsed"] is None:
            ending = reply["raw"].response_metadata.get("finish_reason")
            raise ModelError(
                f"The judge's answer could not be read. It ended by: {ending}", *tokens
            )
        return Answer(reply["parsed"], *tokens)


def report_text(report: dict) -> str:
    return "\n".join(f"{name.replace('_', ' ')}: {text}" for name, text in report.items())


def choose_reports(scores: list[dict]) -> list[dict]:
    """One report for each strategy and outcome, then an even number of others per strategy."""
    chance = random.Random(SEED)
    written = [score for score in scores if score["report"]]
    chance.shuffle(written)
    first: dict[tuple, dict] = {}
    for score in written:
        first.setdefault((score["strategy"], score["outcome"]), score)
    chosen = list(first.values())
    others = [score for score in written if score not in chosen]
    while others and len(chosen) < JUDGE_LIMITS.reports:
        taken = [score["strategy"] for score in chosen]
        fewest = min(others, key=lambda score: taken.count(score["strategy"]))
        chosen.append(fewest)
        others.remove(fewest)
    chance.shuffle(chosen)
    return chosen


def write_sample(scores: list[dict], sample: Path = SAMPLE, sheet: Path = SHEET) -> None:
    """The person's sheet shows no strategy and no AI score, so neither can sway them."""
    chosen = choose_reports(scores)
    numbered = [{"number": n, "run_id": s["run_id"]} for n, s in enumerate(chosen, start=1)]
    sample.write_text(json.dumps(numbered, indent=2) + "\n", encoding="utf-8")
    with sheet.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["number", "report", "my_score"])
        for number, score in enumerate(chosen, start=1):
            writer.writerow([number, report_text(score["report"]), ""])


def score_reports(
    scores: list[dict],
    model: RepairModel,
    budget: CallBudget,
    sample: Path = SAMPLE,
    judged: Path = JUDGE_SCORES,
) -> None:
    counted = CountingModel(model, budget, JUDGE)
    reports = {score["run_id"]: score["report"] for score in scores}
    done = {row["number"] for row in read_scores(judged)}
    for chosen in json.loads(sample.read_text(encoding="utf-8")):
        if chosen["number"] in done:
            continue
        prompt = fill_prompt("judge_report", report=report_text(reports[chosen["run_id"]]))
        budget.check_room(1)
        clarity = counted.ask(prompt, Clarity).value
        with judged.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps({**chosen, "model": model.name, **clarity.model_dump()}) + "\n")


def compare_scores(sheet: Path = SHEET, judged: Path = JUDGE_SCORES) -> dict:
    """How often the person and the AI agreed, using only rows the person has filled in."""
    ai_scores = {row["number"]: row["score"] for row in read_scores(judged)}
    with sheet.open(encoding="utf-8-sig", newline="") as file:
        pairs = [
            (int(row["my_score"]), ai_scores[int(row["number"])])
            for row in csv.DictReader(file)
            if row["my_score"].strip() and int(row["number"]) in ai_scores
        ]
    if not pairs:
        return {"checked": 0}
    return {
        "checked": len(pairs),
        "same_score": sum(mine == ai for mine, ai in pairs) / len(pairs),
        "within_one": sum(abs(mine - ai) <= 1 for mine, ai in pairs) / len(pairs),
    }


def judge_budget(folder: Path = TRACES_DIR) -> CallBudget:
    """Its own counter, so the judge can never spend what was approved for the repairs."""
    folder.mkdir(parents=True, exist_ok=True)
    limits = JUDGE_LIMITS
    file = folder / "mistral-calls.json"
    return CallBudget(file, limits.calls, limits.dollars, limits.calls_per_minute, limits.calls)


def main() -> None:
    parser = argparse.ArgumentParser(description="Judge the clarity of incident reports.")
    parser.add_argument("action", choices=["sample", "score", "compare"])
    action = parser.parse_args().action
    scores = latest_scores(results_file(RESULTS_DIR, "gemini", "test"))
    if action == "sample":
        if SAMPLE.exists():
            sys.exit(f"The sample is already fixed in {SAMPLE}.")
        write_sample(scores)
    elif action == "score":
        try:
            score_reports(scores, MistralJudge(), judge_budget())
        except (Paused, ModelError) as reason:
            sys.exit(f"Stopped: {reason} Finished scores are saved in {JUDGE_SCORES}.")
    else:
        agreement = compare_scores()
        JUDGE_AGREEMENT.write_text(json.dumps(agreement, indent=2) + "\n", encoding="utf-8")
        print(agreement)


if __name__ == "__main__":
    main()
