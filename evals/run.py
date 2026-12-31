"""Run the bugs through each strategy, saving every finished run.

Run with: python -m evals.run --split dev --model stand-in
Stopping and starting again carries on from the last saved run.
"""

import argparse
import json
import socket
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx2
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from app.stand_in import StandInModel
from bugs.load import Bug, break_shop, load_bugs
from evals.scoring import BASELINE, Score, results_file, score_baseline, score_repair
from evals.setup import setup_id
from repair.context import STRATEGIES
from repair.model import Answer, GeminiModel, ModelError, RepairModel, TemporaryModelError
from repair.settings import EVALS, LIMITS, MODEL
from repair.tracing import RunRecorder, connect_langfuse, cost_of
from repair.workflow import build_workflow, new_repair

RESULTS_DIR = Path(__file__).with_name("results")
TRACES_DIR = Path(__file__).parents[1] / "var" / "evals"


APPROVED_HELP = "the most allowed in total for real AI calls, counting every earlier run"
# The daily quota starts again at midnight Pacific time.
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")
# Google gives up about a second before our own limit, so a call this long ran out of time.
TIME_OUT_SECONDS = MODEL.timeout_seconds - 2
GEMINI_ADDRESS = ("generativelanguage.googleapis.com", 443)


class Paused(Exception):
    """The daily limit is reached or the AI is unavailable. Run again later to continue."""


class Unsettled(Exception):
    """Every try at one repair ran out of time, so there is nothing to score."""

    def __init__(self, tries: list[dict]):
        super().__init__(f"{len(tries)} tries ran out of time")
        self.tries = tries


class CallBudget:
    """Counts every real request in a file, so a restart can't go past the approved total.

    It also spaces requests out to respect the minute limit, and remembers how long it waited.
    """

    def __init__(
        self,
        file: Path,
        approved_calls: int,
        approved_dollars: float,
        per_minute: int,
        per_day: int,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ):
        self.file = file
        self.approved_calls = approved_calls
        self.approved_dollars = approved_dollars
        self.per_minute = per_minute
        self.per_day = per_day
        self.sleep = sleep
        self.now = now
        self.waited = 0.0

    def used(self) -> tuple[int, int]:
        """Requests sent today, and in total."""
        saved = self.read()
        return saved["today"] if saved["day"] == self.today() else 0, saved["total"]

    def today(self) -> str:
        return str(datetime.fromtimestamp(self.now(), QUOTA_ZONE).date())

    def read(self) -> dict:
        if not self.file.exists():
            return {"day": "", "today": 0, "total": 0, "dollars": 0.0, "last_minute": []}
        return json.loads(self.file.read_text(encoding="utf-8"))

    def check_room(self, calls: int, dollars: float = 0.0) -> None:
        """Only start work if the requests and dollars it may need still fit."""
        self.check_dollars(dollars)
        today, total = self.used()
        if total + calls > self.approved_calls:
            raise Paused(f"{total} of the {self.approved_calls} approved AI calls are used.")
        if today + calls > self.per_day:
            raise Paused("Today's AI calls are used up.")

    def check_dollars(self, more: float) -> None:
        spent = self.read()["dollars"]
        if spent + more > self.approved_dollars:
            raise Paused(f"${spent:.2f} of the ${self.approved_dollars:.2f} approved is used.")

    def count_one(self, highest_cost: float) -> None:
        """Wait for a free place in the last minute, then count a request about to be sent.

        Its highest possible cost is set aside first, so the approved dollars can't be passed.
        """
        self.check_dollars(highest_cost)
        recent = [sent for sent in self.read()["last_minute"] if sent > self.now() - 60]
        if len(recent) >= self.per_minute:
            self.wait(recent[-self.per_minute] + 60 - self.now())
        today, total = self.used()
        saved = {
            "day": self.today(),
            "today": today + 1,
            "total": total + 1,
            "dollars": self.read()["dollars"] + highest_cost,
            "last_minute": [*recent, self.now()],
        }
        self.file.write_text(json.dumps(saved), encoding="utf-8")

    def give_back(self, dollars: float) -> None:
        """Return the part of the money set aside that a request turned out not to need."""
        saved = self.read()
        saved["dollars"] -= dollars
        self.file.write_text(json.dumps(saved), encoding="utf-8")

    def wait(self, seconds: float) -> None:
        self.sleep(seconds)
        self.waited += seconds

    def working_clock(self) -> float:
        """A clock that stands still while waiting, so pacing never uses up a repair's time."""
        return time.monotonic() - self.waited


class CountingModel:
    """Counts each request before it is sent and remembers if the AI was unavailable."""

    def __init__(self, model: RepairModel, budget: CallBudget):
        self.model = model
        self.name = model.name
        self.budget = budget
        self.calls = 0
        self.unavailable = False
        self.failed_after = 0.0
        self.error_code: int | None = None

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        # Two characters to a token is about double the usual count.
        highest_cost = cost_of(len(prompt) // 2, MODEL.most_output_tokens)
        self.budget.count_one(highest_cost)
        self.calls += 1
        started = time.monotonic()
        try:
            answer = self.send(prompt, shape)
        except ModelError as error:
            self.unavailable = isinstance(error, TemporaryModelError)
            self.failed_after = time.monotonic() - started
            self.error_code = getattr(error.__cause__, "code", None)
            # With no token count, such as after a timeout, assume the highest cost.
            if error.input_tokens:
                self.budget.give_back(
                    highest_cost - cost_of(error.input_tokens, error.output_tokens)
                )
            raise
        self.budget.give_back(highest_cost - cost_of(answer.input_tokens, answer.output_tokens))
        return answer

    def send(self, prompt: str, shape: type[BaseModel]) -> Answer:
        try:
            return self.model.ask(prompt, shape)
        except httpx2.HTTPError as error:
            # Google's library reports a lost connection with httpx2 errors.
            raise TemporaryModelError(f"The AI call failed: {type(error).__name__}") from error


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


def finished_pairs(file: Path, setup: str) -> set[tuple[str, str]]:
    """Only runs of this exact setup count as finished."""
    return {(s["bug_id"], s["strategy"]) for s in read_scores(file) if s["setup"] == setup}


def read_scores(file: Path) -> list[dict]:
    if not file.exists():
        return []
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def latest_scores(file: Path) -> list[dict]:
    """The scores of the newest setup only, so results from two versions are never mixed."""
    scores = read_scores(file)
    return [score for score in scores if score["setup"] == scores[-1]["setup"]]


def save_score(file: Path, score: Score, setup: str) -> None:
    with file.open("a", encoding="utf-8", newline="\n") as results:
        results.write(json.dumps({"setup": setup, **asdict(score)}, ensure_ascii=False) + "\n")


def run_with_retries(
    bug: Bug,
    strategy: str,
    make_model: Callable[[Bug], RepairModel],
    recorder: RunRecorder,
    budget: CallBudget,
    likely_cost: float = 0.0,
) -> Score:
    """Throw away a run that the AI service interrupted, so an outage isn't scored as a failure.

    When every try ran out of time, the repair is left unsettled instead.
    """
    if strategy == BASELINE:
        return run_bug(bug, strategy, None, recorder)
    tries = []
    for _ in range(EVALS.tries_when_unavailable):
        budget.check_room(LIMITS.ai_calls, likely_cost)
        model = CountingModel(make_model(bug), budget)
        score = run_bug(bug, strategy, model, recorder)
        if not model.unavailable:
            return score
        tries.append(
            {
                "run_id": score.run_id,
                "reason": score.stopped_because,
                "code": model.error_code,
                "seconds": round(model.failed_after, 1),
            }
        )
        budget.wait(EVALS.wait_when_unavailable)
    if all(failed["seconds"] >= TIME_OUT_SECONDS for failed in tries) and gemini_is_reachable():
        raise Unsettled(tries)
    raise Paused("The AI service is unavailable or its quota is used up.")


def gemini_is_reachable() -> bool:
    try:
        socket.create_connection(GEMINI_ADDRESS, timeout=10).close()
    except OSError:
        return False
    return True


def unsettled_file(file: Path) -> Path:
    return file.with_name(f"{file.stem}-unsettled.jsonl")


def save_unsettled(file: Path, setup: str, bug: Bug, strategy: str, tries: list[dict]) -> None:
    row = {"setup": setup, "bug_id": bug.id, "strategy": strategy, "tries": tries}
    with unsettled_file(file).open("a", encoding="utf-8", newline="\n") as unsettled:
        unsettled.write(json.dumps(row) + "\n")


def run_all(
    bugs: list[Bug],
    strategies: list[str],
    make_model: Callable[[Bug], RepairModel],
    recorder: RunRecorder,
    file: Path,
    budget: CallBudget,
    setup: str,
) -> None:
    done = finished_pairs(file, setup) | finished_pairs(unsettled_file(file), setup)
    waiting = [(bug, name) for bug in bugs for name in strategies if (bug.id, name) not in done]
    last_ran_out = False
    for number, (bug, strategy) in enumerate(waiting, start=1):
        # Expect the next repair to cost as much as this strategy's dearest one so far.
        dearest = max(
            (s["cost"] for s in read_scores(file) if s["strategy"] == strategy), default=0
        )
        try:
            score = run_with_retries(bug, strategy, make_model, recorder, budget, dearest)
        except Unsettled as unsettled:
            if last_ran_out:
                raise Paused("Two repairs in a row ran out of time.") from unsettled
            last_ran_out = True
            save_unsettled(file, setup, bug, strategy, unsettled.tries)
            print(f"{number}/{len(waiting)} {bug.id} {strategy}: unsettled, {unsettled}")
            continue
        # The baseline makes no AI calls, so it says nothing about the AI service.
        if strategy != BASELINE:
            last_ran_out = False
        save_score(file, score, setup)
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


def real_budget(approved_calls: int, approved_dollars: float) -> CallBudget:
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    file = TRACES_DIR / "gemini-calls.json"
    return CallBudget(
        file, approved_calls, approved_dollars, EVALS.calls_per_minute, EVALS.calls_per_day
    )


def stand_in_budget() -> CallBudget:
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    return CallBudget(TRACES_DIR / "stand-in-calls.json", *[sys.maxsize] * 4)


def refuse_second_test_run(file: Path, setup: str) -> None:
    """The frozen test set is run once, so a changed agent may not add results to it."""
    if any(score["setup"] != setup for score in read_scores(file)):
        sys.exit("The agent changed since the test run began. The test set is run only once.")


def read_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the evals.")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--model", choices=["stand-in", "gemini"], required=True)
    parser.add_argument("--strategies", nargs="+", default=[*STRATEGIES, BASELINE])
    parser.add_argument("--bugs", nargs="+", metavar="ID", help="only these bugs")
    parser.add_argument("--approved-calls", type=int, default=0, help=APPROVED_HELP)
    parser.add_argument("--approved-dollars", type=float, default=0.0, help=APPROVED_HELP)
    return parser.parse_args()


def main() -> None:
    chosen = read_arguments()
    bugs = chosen_bugs(chosen.split, chosen.bugs)
    setup = setup_id(chosen.split)
    real = chosen.model == "gemini"
    budget = (
        real_budget(chosen.approved_calls, chosen.approved_dollars) if real else stand_in_budget()
    )
    langfuse = connect_langfuse() if real else None
    recorder = RunRecorder(TRACES_DIR / f"{chosen.model}.db", langfuse, budget.working_clock)
    make_model = (lambda bug: GeminiModel()) if real else StandInModel
    file = results_file(RESULTS_DIR if real else TRACES_DIR, chosen.model, chosen.split)
    if real and chosen.split == "test":
        refuse_second_test_run(file, setup)
    try:
        run_all(bugs, chosen.strategies, make_model, recorder, file, budget, setup)
    except Paused as reason:
        # A failing exit code, so the quality gate never judges half a set of results.
        sys.exit(f"Paused: {reason} Finished runs are saved in {file}.")
    finally:
        if langfuse:
            langfuse.flush()
    left = finished_pairs(unsettled_file(file), setup)
    if left:
        # The quality gate must not judge results with repairs missing.
        sys.exit(f"Unsettled repairs: {sorted(left)}. See {unsettled_file(file)}.")


if __name__ == "__main__":
    main()
