"""Saved repairs, played back when a live one isn't available."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

SAVED_DIR = Path(__file__).with_name("saved_runs")


@dataclass(frozen=True)
class SavedRun:
    bug_id: str
    title: str
    run: dict
    steps: list[dict]
    broken_code: dict[str, str]
    broken_page: dict
    final_page: dict


def save(saved: SavedRun, folder: Path = SAVED_DIR) -> None:
    text = json.dumps(asdict(saved), indent=1, ensure_ascii=False)
    (folder / f"{saved.run['id']}.json").write_text(text + "\n", encoding="utf-8", newline="\n")


def load_saved(folder: Path = SAVED_DIR) -> list[SavedRun]:
    paths = sorted(folder.glob("*.json"))
    return [SavedRun(**json.loads(path.read_text(encoding="utf-8"))) for path in paths]


def steps_so_far(saved: SavedRun, elapsed: float) -> list[dict]:
    """The steps as they looked this many seconds in, without any wait for approval."""
    visible = []
    start = next_node = 0.0
    for step in saved.steps:
        # An AI or tool step runs inside the node before it, so it starts when that node does.
        if step["kind"] == "node":
            start = next_node
            next_node += step["seconds"]
        if start > elapsed:
            break
        end = start + step["seconds"]
        unfinished = {"seconds": None, "output": None, "error": None}
        visible.append(step if end <= elapsed else {**step, **unfinished})
    return visible


def has_ended(saved: SavedRun, elapsed: float) -> bool:
    return elapsed > sum(step["seconds"] for step in saved.steps if step["kind"] == "node")
