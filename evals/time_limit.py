"""Counts the test results both ways, because the AI time limit was raised during the test.

Run with: python -m evals.time_limit
"""

from evals.metrics import difference, summarise
from evals.run import RESULTS_DIR, failed_calls_file, latest_scores, read_scores
from evals.scoring import results_file

# The limit was 40 seconds. Google gave up after 38.9 to 39.1, and the slowest answer took 38.0.
FIRST_LIMIT = 38.5


def slow_calls(score: dict) -> int:
    return sum(seconds >= FIRST_LIMIT for seconds in score.get("call_seconds") or [])


def under_first_limit(scores: list[dict], failed_calls: list[dict]) -> list[dict]:
    """The same scores, with every repair that needed more than 40 seconds counted as not fixed."""
    # A lost connection has no time.
    late = {
        (c["bug_id"], c["strategy"]) for c in failed_calls if (c["seconds"] or 0) >= FIRST_LIMIT
    }
    late |= {(s["bug_id"], s["strategy"]) for s in scores if slow_calls(s)}
    return [
        score | {"true_fix": False, "visible_pass": False}
        if (score["bug_id"], score["strategy"]) in late
        else score
        for score in scores
    ]


def show(name: str, rate: dict | None) -> None:
    if rate:
        fixed = round(rate["value"] * rate["count"])
        low, high = rate["low"], rate["high"]
        print(f"  {name}: {fixed} of {rate['count']} ({low:.1%} to {high:.1%})")


def main() -> None:
    file = results_file(RESULTS_DIR, "gemini", "test")
    scores = latest_scores(file)
    counts = {
        "As run": scores,
        "Over 40 seconds counts as not fixed": under_first_limit(
            scores, read_scores(failed_calls_file(file))
        ),
    }
    for title, counted in counts.items():
        print(title)
        for strategy, metrics in summarise(counted).items():
            show(strategy, metrics["true_fix_rate"])
        gap = difference(counted, "focused", "everything", "true_fix_rate")
        if gap:
            print(f"  focused minus everything: {gap['value']:+.1%}", end=" ")
            print(f"({gap['low']:+.1%} to {gap['high']:+.1%})")


if __name__ == "__main__":
    main()
