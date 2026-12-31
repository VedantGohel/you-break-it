"""Fail if the development bugs are fixed less often than in the saved baseline.

python -m evals.gate          compare the latest results with the baseline
python -m evals.gate --save   make the latest results the new baseline
"""

import argparse
import json
import sys
from pathlib import Path

from evals.metrics import summarise
from evals.run import RESULTS_DIR, latest_scores
from evals.scoring import results_file
from repair.settings import EVALS

BASELINE_FILE = RESULTS_DIR / "gate_baseline.json"


def fix_rates(scores: list[dict]) -> dict[str, float]:
    return {
        strategy: metrics["true_fix_rate"]["value"]
        for strategy, metrics in summarise(scores).items()
        if metrics["true_fix_rate"]
    }


def drops(current: dict[str, float], baseline: dict[str, float]) -> list[str]:
    """A strategy that is missing from the new results also counts as a failure."""
    return [
        f"{strategy}: {current.get(strategy, 0):.0%}, but the baseline is {rate:.0%}"
        for strategy, rate in baseline.items()
        if current.get(strategy, 0) < rate - EVALS.allowed_drop
    ]


def main(baseline_file: Path = BASELINE_FILE) -> None:
    parser = argparse.ArgumentParser(description="The quality gate.")
    parser.add_argument("--save", action="store_true")
    save = parser.parse_args().save
    current = fix_rates(latest_scores(results_file(RESULTS_DIR, "gemini", "dev")))
    if save:
        baseline_file.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        return
    if not baseline_file.exists():
        sys.exit("There is no baseline yet. Save one with: python -m evals.gate --save")
    problems = drops(current, json.loads(baseline_file.read_text(encoding="utf-8")))
    if problems:
        sys.exit("The true fix rate dropped.\n" + "\n".join(problems))
    print("The true fix rate is at or above the baseline.")


if __name__ == "__main__":
    main()
