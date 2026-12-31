"""Run the bugs through each strategy, saving every finished run.

Run with: python -m evals.run --split dev --model stand-in
Stopping and starting again carries on from the last saved run.
"""

import argparse
import json
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from app.stand_in import StandInModel
from bugs.load import Bug, break_shop, load_bugs
from evals.scoring import BASELINE, Score, results_file, score_baseline, score_repair
from repair.context import STRATEGIES
from repair.model import Answer, GeminiModel, RepairModel, TemporaryModelError
from repair.settings import EVALS, LIMITS
from repair.tracing import RunRecorder, connect_langfuse
from repair.workflow import build_workflow, new_repair

RESULTS_DIR = Path(__file__).with_name("results")
TRACES_DIR = Path(__file__).parents[1] / "var" / "evals"


APPROVED_HELP = "most real AI calls allowed in total, counting every earlier run"
# The daily quota starts again at midnight Pacific time.
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")


class Paused(Exception):
    """The daily limit is reached or the AI is unavailable. Run again later to continue."""


class CallBudget:
    """Counts every real request in a file, so a restart can't go past the approved total."""

    calls_per_day = EVALS.calls_per_day

    def __init__(self, file: Path, approved_calls: int, sleep: Callable[[float], None]):
        self.file = file
        self.approved_calls = approved_calls
        self.sleep = sleep

    def used(self) -> tuple[int, int]:
        """Requests sent today, and in total."""
        if not self.file.exists():
            return 0, 0
        saved = json.loads(self.file.read_text(encoding="utf-8"))
        today = str(datetime.now(QUOTA_ZONE).date())
        return saved["today"] if saved["day"] == today else 0, saved["total"]

    def check_room(self, calls: int) -> None:
        """Only start work if the largest number of requests it could send still fits."""
        today, total = self.used()
        if total + calls > self.approved_calls:
            raise Paused(f"{total} of the {self.approved_calls} approved AI calls are used.")
        if today + calls > self.calls_per_day:
            raise Paused("Today's AI calls are used up.")

    def count_one(self) -> None:
        today, total = self.used()
        day = str(datetime.now(QUOTA_ZONE).date())
        saved = {"day": day, "today": today + 1, "total": total + 1}
        self.file.write_text(json.dumps(saved), encoding="utf-8")

    def wait_after(self, calls: int) -> None:
        """Waiting between runs, not inside them, keeps the wait out of the repair time."""
        self.sleep(60 * calls / EVALS.calls_per_minute)


class CountingModel:
    """Counts each request before it is sent and remembers if the AI was unavailable."""

    def __init__(self, model: RepairModel, budget: CallBudget):
        self.model = model
        self.name = model.name
        self.budget = budget
        self.calls = 0
        self.unavailable = False

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        self.calls += 1
        self.budget.count_one()
        try:
            return self.model.ask(prompt, shape)
        except TemporaryModelError:
            self.unavailable = True
            raise


def run_bug(bug: Bug, strategy: str, model: RepairModel, recorder: RunRecorder) -> Score:
    with tempfile.TemporaryDirectory(prefix="eval-") as folder:
        copy = break_shop(Path(folder) / "copy", bug)
        if strategy == BASELINE:
            return score_baseline(bug, copy)
        workflow = build_workflow(model, InMemorySaver(), recorder)
        place = {"configurable": {"thread_id": "eval"}}
        state = workflow.invoke(new_repair(copy, strategy, bug.id), place)
        if "__interrupt__" in state:
            # Approved every time, so the scores measure the agent and not a person.
            state = workflow.invoke(Command(resume=True), place)
        return score_repair(bug, copy, state, recorder.run(state["run_id"]))


def finished_pairs(file: Path) -> set[tuple[str, str]]:
    return {(score["bug_id"], score["strategy"]) for score in read_scores(file)}


def read_scores(file: Path) -> list[dict]:
    if not file.exists():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def save_score(file: Path, score: Score) -> None:
    with file.open("a", encoding="utf-8", newline="\n") as results:
        results.write(json.dumps(asdict(score), ensure_ascii=False) + "\n")


def run_with_retries(
    bug: Bug, strategy: str, make_model: Callable[[Bug], RepairModel], recorder, budget: CallBudget
) -> Score:
    """Throw away a run that the AI service interrupted, so an outage isn't scored as a failure."""
    if strategy == BASELINE:
        return run_bug(bug, strategy, None, recorder)
    for _ in range(EVALS.tries_when_unavailable):
        budget.check_room(LIMITS.ai_calls)
        model = CountingModel(make_model(bug), budget)
        score = run_bug(bug, strategy, model, recorder)
        budget.wait_after(model.calls)
        if not model.unavailable:
            return score
        budget.sleep(EVALS.wait_when_unavailable)
    raise Paused("The AI service is unavailable or its quota is used up.")


def run_all(
    bugs: list[Bug],
    strategies: list[str],
    make_model: Callable[[Bug], RepairModel],
    recorder: RunRecorder,
    file: Path,
    budget: CallBudget,
) -> None:
    done = finished_pairs(file)
    waiting = [(bug, name) for bug in bugs for name in strategies if (bug.id, name) not in done]
    for number, (bug, strategy) in enumerate(waiting, start=1):
        score = run_with_retries(bug, strategy, make_model, recorder, budget)
        save_score(file, score)
        if score.run_id:
            recorder.add_score(score.run_id, "true_fix", float(score.true_fix))
            recorder.add_score(score.run_id, "right_cause", float(score.right_cause))
        print(f"{number}/{len(waiting)} {bug.id} {strategy}: {score.outcome}")


def chosen_bugs(split: str, names: list[str] | None) -> list[Bug]:
    bugs = load_bugs(split)
    unknown = set(names or []) - {bug.id for bug in bugs}
    if unknown:
        sys.exit(f"Unknown bugs: {', '.join(sorted(unknown))}")
    return [bug for bug in bugs if names is None or bug.id in names]


def real_budget(approved_calls: int) -> CallBudget:
    return CallBudget(TRACES_DIR / "gemini-calls.json", approved_calls, time.sleep)


def read_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the evals.")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--model", choices=["stand-in", "gemini"], required=True)
    parser.add_argument("--strategies", nargs="+", default=[*STRATEGIES, BASELINE])
    parser.add_argument("--bugs", nargs="+", metavar="ID", help="only these bugs")
    parser.add_argument("--approved-calls", type=int, default=0, help=APPROVED_HELP)
    return parser.parse_args()


def main() -> None:
    chosen = read_arguments()
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    real = chosen.model == "gemini"
    recorder = RunRecorder(TRACES_DIR / f"{chosen.model}.db", connect_langfuse() if real else None)
    make_model = (lambda bug: GeminiModel()) if real else StandInModel
    if real:
        budget = real_budget(chosen.approved_calls)
    else:
        budget = CallBudget(TRACES_DIR / "stand-in-calls.json", sys.maxsize, lambda seconds: None)
        budget.calls_per_day = sys.maxsize
    file = results_file(RESULTS_DIR if real else TRACES_DIR, chosen.model, chosen.split)
    try:
        run_all(
            chosen_bugs(chosen.split, chosen.bugs),
            chosen.strategies,
            make_model,
            recorder,
            file,
            budget,
        )
    except Paused as reason:
        # A failing exit code, so the quality gate never judges half a set of results.
        sys.exit(f"Paused: {reason} Finished runs are saved in {file}.")
    finally:
        if recorder.langfuse:
            recorder.langfuse.flush()


if __name__ == "__main__":
    main()
