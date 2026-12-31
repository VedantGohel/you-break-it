from dataclasses import dataclass
from pathlib import Path


class EditError(Exception):
    """The edit does not match the file it was written for."""


@dataclass(frozen=True)
class Edit:
    """Replace one exact piece of text in a file, given relative to the shop folder."""

    file: str
    find: str
    replace: str


def apply_edit(shop_dir: Path, edit: Edit) -> None:
    path = shop_dir / edit.file
    text = path.read_text(encoding="utf-8")
    matches = text.count(edit.find)
    if matches != 1:
        raise EditError(f"{edit.file}: the text to replace appears {matches} times, not once.")
    path.write_text(text.replace(edit.find, edit.replace), encoding="utf-8", newline="\n")
