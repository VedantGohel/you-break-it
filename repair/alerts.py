from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from repair.settings import ALERT_RULES
from repair.tracing import RunRecorder


@dataclass(frozen=True)
class Alert:
    name: str
    message: str


def fix_rate(runs: list[dict]) -> float | None:
    """Share of repairs that worked. Runs that rightly or wrongly asked a person are left out."""
    tried = [run for run in runs if run["outcome"] != "asked_human"]
    if not tried:
        return None
    return sum(run["outcome"] in ("fixed", "rolled_back") for run in tried) / len(tried)


def low_fix_rate(runs: list[dict]) -> list[Alert]:
    rate = fix_rate(runs)
    if len(runs) < ALERT_RULES.fewest_runs or rate is None or rate >= ALERT_RULES.lowest_fix_rate:
        return []
    return [Alert("Low fix rate", f"{rate:.0%} of the last {len(runs)} runs were repaired.")]


def unusual_cost(runs: list[dict]) -> list[Alert]:
    if len(runs) < ALERT_RULES.fewest_runs:
        return []
    usual = median(run["cost"] for run in runs)
    newest = runs[0]["cost"]
    if usual == 0 or newest < usual * ALERT_RULES.cost_multiple:
        return []
    return [Alert("Unusual cost", f"The latest run cost {newest / usual:.1f} times the median.")]


def tool_errors(steps: list[dict]) -> list[Alert]:
    count = sum(step["kind"] == "tool" and step["error"] is not None for step in steps)
    if count < ALERT_RULES.tool_errors:
        return []
    return [Alert("Tool errors", f"{count} tool requests failed in recent runs.")]


def looping_runs(steps: list[dict]) -> list[Alert]:
    requests = Counter((step["run_id"], step["input"]) for step in steps if step["kind"] == "tool")
    looping = {
        run_id
        for (run_id, _), count in requests.items()
        if count >= ALERT_RULES.same_request_repeats
    }
    return [
        Alert("Repair in a loop", f"Run {run_id[:8]} kept asking for the same thing.")
        for run_id in sorted(looping)
    ]


def stuck_runs(runs: list[dict], now: datetime) -> list[Alert]:
    oldest = now - timedelta(seconds=ALERT_RULES.stuck_after_seconds)
    return [
        Alert("Stuck repair", f"Run {run['id'][:8]} has stopped making progress.")
        for run in runs
        if run["status"] == "running" and datetime.fromisoformat(run["updated"]) < oldest
    ]


def active_alerts(recorder: RunRecorder, now: datetime | None = None) -> list[Alert]:
    runs = recorder.runs()
    finished = [run for run in runs if run["status"] == "finished"][: ALERT_RULES.window]
    steps = [step for run in finished for step in recorder.steps(run["id"])]
    return [
        *low_fix_rate(finished),
        *unusual_cost(finished),
        *tool_errors(steps),
        *looping_runs(steps),
        *stuck_runs(runs, now or datetime.now(UTC)),
    ]
