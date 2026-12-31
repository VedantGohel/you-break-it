"""Ask the AI to score how clear the incident reports are, and compare it with a person.

python -m evals.judge score     scores a sample and writes reports_to_check.csv
python -m evals.judge compare   reads the my_score column and reports the agreement
"""

import argparse
import csv
import json
import random
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from evals.run import APPROVED_HELP, RESULTS_DIR, CountingModel, latest_scores, real_budget
from evals.scoring import results_file
from repair.model import GeminiModel, RepairModel
from repair.prompts.load import fill_prompt
from repair.settings import EVALS

SHEET = RESULTS_DIR / "reports_to_check.csv"
AGREEMENT = RESULTS_DIR / "judge_agreement.json"
SEED = 7


class Clarity(BaseModel):
    reason: str = Field(description="One sentence")
    score: Literal[1, 2, 3, 4, 5] = Field(description="1 is confusing, 5 is completely clear")


def report_text(report: dict) -> str:
    return "\n".join(f"{name.replace('_', ' ')}: {text}" for name, text in report.items())


def score_reports(scores: list[dict], model: RepairModel, sheet: Path = SHEET) -> None:
    """Score a random sample. The person's column starts empty and the AI's score comes last."""
    written = [score for score in scores if score["report"]]
    sample = random.Random(SEED).sample(written, min(EVALS.judged_reports, len(written)))
    with sheet.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["bug_id", "strategy", "report", "my_score", "ai_reason", "ai_score"])
        for score in sample:
            text = report_text(score["report"])
            answer = model.ask(fill_prompt("judge_report", report=text), Clarity).value
            row = [score["bug_id"], score["strategy"], text, "", answer.reason, answer.score]
            writer.writerow(row)


def compare_scores(sheet: Path = SHEET) -> dict:
    """How often the person and the AI agreed, using only rows the person has filled in."""
    with sheet.open(encoding="utf-8-sig", newline="") as file:
        pairs = [
            (int(row["my_score"]), int(row["ai_score"]))
            for row in csv.DictReader(file)
            if row["my_score"].strip()
        ]
    if not pairs:
        return {"checked": 0}
    return {
        "checked": len(pairs),
        "same_score": sum(mine == ai for mine, ai in pairs) / len(pairs),
        "within_one": sum(abs(mine - ai) <= 1 for mine, ai in pairs) / len(pairs),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Judge the clarity of incident reports.")
    parser.add_argument("action", choices=["score", "compare"])
    parser.add_argument("--approved-calls", type=int, default=0, help=APPROVED_HELP)
    parser.add_argument("--approved-dollars", type=float, default=0.0, help=APPROVED_HELP)
    chosen = parser.parse_args()
    if chosen.action == "score":
        budget = real_budget(chosen.approved_calls, chosen.approved_dollars)
        budget.check_room(EVALS.judged_reports)
        scores = latest_scores(results_file(RESULTS_DIR, "gemini", "test"))
        model = CountingModel(GeminiModel(), budget)
        score_reports(scores, model)
        print(f"Fill in the my_score column of {SHEET} before looking at the AI's score.")
        return
    agreement = compare_scores()
    AGREEMENT.write_text(json.dumps(agreement, indent=2) + "\n", encoding="utf-8")
    print(agreement)


if __name__ == "__main__":
    main()
