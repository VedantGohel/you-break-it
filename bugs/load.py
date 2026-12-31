import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from repair.edits import Edit, apply_edit
from repair.shop_copy import ShopCopy

BUG_DIR = Path(__file__).parent

# Ordinary releases that work. They sit before or after the broken one in the history.
HARMLESS_RELEASES = {
    "footer": (
        "Reword the footer",
        Edit("templates/base.html", "Nothing here is for sale.", "Nothing here is on sale."),
    ),
    "candle": (
        "Update the candle description",
        Edit("catalog.py", "Burns for 40 hours.", "Burns for about 40 hours."),
    ),
    "login_hint": (
        "Reword the login hint",
        Edit("templates/login.html", "Demo account:", "Use the demo account:"),
    ),
}


@dataclass(frozen=True)
class Bug:
    """A way to break the shop. Everything below `cause` is hidden from the agent."""

    id: str
    type: str
    note: str
    cause: str
    cause_file: str
    right_action: str
    other_release: str
    newest: bool = True
    edits: list[Edit] = field(default_factory=list)
    config: dict = field(default_factory=dict)
    services: dict[str, str] = field(default_factory=dict)
    extra_logs: list[dict] = field(default_factory=list)
    preset: str | None = None


def load_bugs(split: str) -> list[Bug]:
    entries = tomllib.loads((BUG_DIR / f"{split}.toml").read_text(encoding="utf-8"))["bug"]
    return [
        Bug(**{**entry, "edits": [Edit(**edit) for edit in entry.get("edits", [])]})
        for entry in entries
    ]


def change_config(shop_dir: Path, changes: dict) -> None:
    """Set values in config.json. A value of "" removes the setting."""
    path = shop_dir / "config.json"
    config = json.loads(path.read_text(encoding="utf-8")) | changes
    kept = {name: value for name, value in config.items() if value != ""}
    path.write_text(json.dumps(kept, indent=2, ensure_ascii=False), encoding="utf-8")


def release_harmless(copy: ShopCopy, name: str, time: str) -> int:
    note, edit = HARMLESS_RELEASES[name]
    apply_edit(copy.shop_dir, edit)
    return copy.add_release(time, note, [edit.file])


def release_bug(copy: ShopCopy, bug: Bug, time: str) -> None:
    for edit in bug.edits:
        apply_edit(copy.shop_dir, edit)
    files = sorted({edit.file for edit in bug.edits})
    if bug.config:
        change_config(copy.shop_dir, bug.config)
        files.append("config.json")
    copy.add_release(time, bug.note, files)


def break_shop(folder: Path, bug: Bug) -> ShopCopy:
    """Create a shop copy whose release history ends in a broken state."""
    copy = ShopCopy.create(folder, "2026-03-25T11:00:00", "Open the spring catalogue")
    earlier, later = "2026-03-27T16:10:00", "2026-03-28T09:20:00"
    if bug.services:
        copy.mark_good(release_harmless(copy, bug.other_release, earlier))
        copy.services_file.write_text(json.dumps(bug.services), encoding="utf-8")
    elif bug.newest:
        copy.mark_good(release_harmless(copy, bug.other_release, earlier))
        release_bug(copy, bug, later)
    else:
        release_bug(copy, bug, earlier)
        release_harmless(copy, bug.other_release, later)
    lines = [json.dumps(entry, ensure_ascii=False) + "\n" for entry in bug.extra_logs]
    copy.add_log_lines("".join(lines))
    return copy
