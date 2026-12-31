"""Write lessons.json from the development bugs. Run with: python -m bugs.lessons"""

import json
import tempfile
from pathlib import Path

from bugs.load import BUG_DIR, Bug, break_shop, load_bugs
from checks.health import HEALTH_CHECKS
from checks.runner import run_checks
from repair.context import Problem, error_name, first_trace
from repair.log_lines import read_entries

ACTIONS = {
    "fix": "Fixed by correcting that line.",
    "rollback": "Fixed by undoing the settings release.",
    "ask_human": "The agent asked a person, because no code or setting was wrong.",
}


def lesson_from(bug: Bug, folder: Path) -> dict:
    copy = break_shop(folder / "copy", bug)
    results, log = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
    copy.add_log_lines(log)
    failed = [result for result in results if not result.passed]
    return {
        "bug_id": bug.id,
        "failed_checks": [result.name for result in failed],
        "error": error_name(first_trace(Problem(copy, failed), read_entries(copy))),
        "lesson": f"{bug.cause} {ACTIONS[bug.right_action]}",
    }


def main() -> None:
    lessons = []
    for bug in load_bugs("dev"):
        with tempfile.TemporaryDirectory() as folder:
            lessons.append(lesson_from(bug, Path(folder)))
    text = json.dumps(lessons, indent=2, ensure_ascii=False) + "\n"
    (BUG_DIR / "lessons.json").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
