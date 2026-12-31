"""The lines a fix takes out and puts in."""

from dataclasses import dataclass
from difflib import SequenceMatcher
from html import escape
from textwrap import dedent


@dataclass(frozen=True)
class CodeChange:
    file: str
    line: int
    removed: list[str]
    added: list[str]


def compare(file: str, before: str, after: str) -> list[CodeChange]:
    old, new = before.splitlines(), after.splitlines()
    return [
        CodeChange(file, old_start + 1, old[old_start:old_end], new[new_start:new_end])
        for kind, old_start, old_end, new_start, new_end in SequenceMatcher(
            None, old, new, autojunk=False
        ).get_opcodes()
        if kind != "equal"
    ]


def changes_from(fix: dict, broken_code: dict[str, str]) -> list[CodeChange]:
    fixed_code = dict(broken_code)
    for edit in fix.get("edits", []):
        if edit["file"] in fixed_code:
            text = fixed_code[edit["file"]]
            fixed_code[edit["file"]] = text.replace(edit["find"], edit["replace"], 1)
    return [
        change
        for file, text in fixed_code.items()
        for change in compare(file, broken_code[file], text)
    ]


def change_html(change: CodeChange) -> str:
    # Both sides lose the same indent, so a change of indent still shows.
    lines = dedent("\n".join(change.removed + change.added)).split("\n")
    count = len(change.removed)
    removed = "".join(f'<div class="removed">- {escape(line)}</div>' for line in lines[:count])
    added = "".join(f'<div class="added">+ {escape(line)}</div>' for line in lines[count:])
    place = f"{escape(change.file)}, line {change.line}"
    return f'<div class="code"><div>{place}</div>{removed}{added}</div>'
