"""The before and after view of a fix."""

from dataclasses import dataclass
from difflib import SequenceMatcher
from html import escape

LINES_AROUND = 2


@dataclass(frozen=True)
class CodeChange:
    file: str
    before: list[tuple[int, str, bool]]
    after: list[tuple[int, str, bool]]


def compare(file: str, before: str, after: str) -> CodeChange:
    """Keep the changed lines and a few around them, as (number, text, changed)."""
    old, new = before.splitlines(), after.splitlines()
    old_lines: list[tuple[int, str, bool]] = []
    new_lines: list[tuple[int, str, bool]] = []
    for group in SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(LINES_AROUND):
        for kind, old_start, old_end, new_start, new_end in group:
            changed = kind != "equal"
            old_lines += [(n + 1, old[n], changed) for n in range(old_start, old_end)]
            new_lines += [(n + 1, new[n], changed) for n in range(new_start, new_end)]
    return CodeChange(file, old_lines, new_lines)


def changes_from(fix: dict, broken_code: dict[str, str]) -> list[CodeChange]:
    fixed_code = dict(broken_code)
    for edit in fix.get("edits", []):
        if edit["file"] in fixed_code:
            text = fixed_code[edit["file"]]
            fixed_code[edit["file"]] = text.replace(edit["find"], edit["replace"], 1)
    return [
        compare(file, broken_code[file], text)
        for file, text in fixed_code.items()
        if text != broken_code[file]
    ]


def code_html(title: str, lines: list[tuple[int, str, bool]], kind: str) -> str:
    rows = "".join(
        f'<div class="{"changed" if changed else ""}"><i>{number}</i>{escape(text) or " "}</div>'
        for number, text, changed in lines
    )
    return f'<figure class="code {kind}"><figcaption>{title}</figcaption><pre>{rows}</pre></figure>'


def change_html(change: CodeChange) -> str:
    return (
        f'<p class="file">{escape(change.file)}</p><div class="change">'
        f"{code_html('Before', change.before, 'before')}"
        f"{code_html('After', change.after, 'after')}</div>"
    )
