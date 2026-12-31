"""Turns finished eval repairs into replays for the app, with no new AI calls.

uv run python -m app.record --strategy focused --bugs dev-01 dev-02
"""

import argparse
import sys
from pathlib import Path

from app.saved import SAVED_DIR, SavedRun, save
from app.story import output_of
from app.visit import (
    DEMO_BUGS,
    WHERE_IT_SHOWS,
    Visit,
    break_visit,
    failing_checks,
    show_the_spot,
    source_code,
    start_visit,
)
from bugs.load import Bug
from evals.run import TRACES_DIR
from repair.context import STRATEGIES
from repair.edits import Edit, apply_edit
from repair.tracing import RunRecorder


def finish_like(visit: Visit, run: dict, steps: list[dict]) -> None:
    """Do to the shop what the recorded repair did."""
    if run["outcome"] == "fixed":
        for edit in output_of(steps, "fix")["edits"]:
            apply_edit(visit.copy.shop_dir, Edit(**edit))
    elif run["outcome"] == "rolled_back":
        visit.copy.roll_back()
    elif run["outcome"] == "restored":
        visit.copy.restore_last_good()


def rebuild(bug: Bug, run: dict, steps: list[dict]) -> SavedRun:
    visit = start_visit()
    break_visit(visit, bug)
    broken_page, broken_code = dict(visit.page), source_code(visit)
    finish_like(visit, run, steps)
    still_broken = bool(failing_checks(visit))
    if still_broken != (run["outcome"] == "asked_human"):
        sys.exit(f"{bug.id}: the live checks don't match the outcome {run['outcome']}.")
    show_the_spot(visit)
    title = bug.preset or bug.type.capitalize()
    return SavedRun(bug.id, title, run, steps, broken_code, broken_page, dict(visit.page))


def latest_run(recorder: RunRecorder, bug_id: str, strategy: str) -> dict:
    for run in recorder.runs():
        if (run["bug_id"], run["strategy"], run["status"]) == (bug_id, strategy, "finished"):
            return run
    sys.exit(f"There is no finished {strategy} repair of {bug_id}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Save eval repairs as replays.")
    parser.add_argument("--bugs", nargs="+", choices=WHERE_IT_SHOWS, default=list(WHERE_IT_SHOWS))
    parser.add_argument("--strategy", choices=STRATEGIES, default="focused")
    parser.add_argument("--traces", type=Path, default=TRACES_DIR / "gemini.db")
    chosen = parser.parse_args()
    recorder = RunRecorder(chosen.traces)
    for bug_id in chosen.bugs:
        run = latest_run(recorder, bug_id, chosen.strategy)
        save(rebuild(DEMO_BUGS[bug_id], run, recorder.steps(run["id"])), SAVED_DIR)


if __name__ == "__main__":
    main()
