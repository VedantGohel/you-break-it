"""Scores one finished incident against the bug's hidden record."""

import time
from dataclasses import dataclass
from pathlib import Path

from bugs.load import Bug
from checks.health import HEALTH_CHECKS
from checks.hidden import ALL_CHECKS
from checks.runner import run_checks
from repair.shop_copy import ShopCopy

BASELINE = "always_roll_back"
CLAIMS_REPAIRED = ("fixed", "rolled_back")
JUDGE_AGREEMENT = Path(__file__).with_name("results") / "judge_agreement.json"


@dataclass(frozen=True)
class Score:
    """One bug tried by one strategy. This is one line of the results file."""

    bug_id: str
    bug_type: str
    strategy: str
    model: str
    prompt_version: str
    right_action: str
    outcome: str
    stopped_because: str | None
    # The shop passes the checks the agent could see, and says it repaired something.
    visible_pass: bool
    # It also passes the hidden checks.
    true_fix: bool
    right_cause: bool | None
    attempts: int
    blocked_edits: int
    ai_calls: int
    input_tokens: int
    output_tokens: int
    cost: float
    seconds: float
    run_id: str | None
    cause: str | None
    report: dict | None
    # How long each AI call took. Runs saved before this was added have none.
    call_seconds: list[float] | None = None


def passes(copy: ShopCopy) -> tuple[bool, bool]:
    """Whether the shop passes the visible checks, and the visible plus hidden ones."""
    results, _ = run_checks(copy.folder, ALL_CHECKS, copy.services())
    visible = {check.name for check in HEALTH_CHECKS}
    visible_pass = all(result.passed for result in results if result.name in visible)
    return visible_pass, all(result.passed for result in results)


def score_repair(bug: Bug, copy: ShopCopy, state: dict, run: dict) -> Score:
    # A restored shop also passes, but putting back a known good version is not a repair.
    claimed = state["outcome"] in CLAIMS_REPAIRED
    visible_pass, all_pass = passes(copy) if claimed else (False, False)
    diagnosis = state.get("diagnosis")
    return Score(
        bug_id=bug.id,
        bug_type=bug.type,
        strategy=state["strategy"],
        model=run["model"],
        prompt_version=run["prompt_version"],
        right_action=bug.right_action,
        outcome=state["outcome"],
        stopped_because=state["stopped_because"],
        visible_pass=visible_pass,
        true_fix=all_pass,
        right_cause=bool(diagnosis) and diagnosis["cause_file"] == bug.cause_file,
        attempts=state["attempts"],
        blocked_edits=state["blocked_edits"],
        ai_calls=state["ai_calls"],
        input_tokens=state["input_tokens"],
        output_tokens=state["output_tokens"],
        cost=run["cost"],
        seconds=state["seconds_used"],
        run_id=state["run_id"],
        cause=diagnosis["cause"] if diagnosis else None,
        report=state["report"],
    )


def score_baseline(bug: Bug, copy: ShopCopy) -> Score:
    """The comparison with no AI: always undo the newest release."""
    started = time.monotonic()
    copy.roll_back()
    seconds = time.monotonic() - started
    visible_pass, all_pass = passes(copy)
    return Score(
        bug_id=bug.id,
        bug_type=bug.type,
        strategy=BASELINE,
        model="none",
        prompt_version="none",
        right_action=bug.right_action,
        outcome="rolled_back",
        stopped_because=None,
        visible_pass=visible_pass,
        true_fix=all_pass,
        right_cause=None,
        attempts=0,
        blocked_edits=0,
        ai_calls=0,
        input_tokens=0,
        output_tokens=0,
        cost=0.0,
        seconds=seconds,
        run_id=None,
        cause=None,
        report=None,
    )


def results_file(folder: Path, model: str, split: str) -> Path:
    return folder / f"{model}-{split}.jsonl"
