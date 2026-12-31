"""Rules for AI-written edits. They run as code, so no prompt can talk its way past them."""

import ast
from collections import Counter
from pathlib import Path

from repair.edits import Edit
from repair.settings import LIMITS

ALLOWED_IMPORTS = {"dataclasses", "datetime", "decimal", "math", "re", "shop"}
FORBIDDEN_NAMES = {
    "Path",
    "__builtins__",
    "__import__",
    "breakpoint",
    "compile",
    "ctypes",
    "delattr",
    "eval",
    "exec",
    "getattr",
    "globals",
    "importlib",
    "input",
    "locals",
    "open",
    "os",
    "setattr",
    "shutil",
    "socket",
    "sqlite3",
    "subprocess",
    "sys",
    "urllib",
    "vars",
}
FORBIDDEN_ATTRIBUTES = {
    "environ",
    "open",
    "popen",
    "read_bytes",
    "read_text",
    "rename",
    "rmdir",
    "system",
    "unlink",
    "write_bytes",
    "write_text",
}
FORBIDDEN_IN_TEMPLATES = ("__", "<script", "<iframe", "://", "|attr", "| attr", "javascript:")
APPROVAL_FILES = {
    "app.py",
    "auth.py",
    "orders.py",
    "templates/checkout.html",
    "templates/login.html",
    "templates/order.html",
}


def source_files(shop_dir: Path) -> list[str]:
    """The only files the agent may read or edit."""
    paths = [*shop_dir.glob("*.py"), *shop_dir.glob("templates/*.html")]
    return sorted(path.relative_to(shop_dir).as_posix() for path in paths)


def needs_approval(files: list[str]) -> bool:
    return not APPROVAL_FILES.isdisjoint(files)


def imported_modules(tree: ast.AST) -> set[str]:
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
    return modules


def risky_uses(tree: ast.AST) -> Counter[str]:
    uses: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            uses[node.id] += 1
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRIBUTES or node.attr.startswith("__"):
                uses[node.attr] += 1
        elif isinstance(node, ast.alias) and (node.asname or node.name) in FORBIDDEN_NAMES:
            uses[node.asname or node.name] += 1
    return uses


def python_problems(file: str, before: str, after: str) -> list[str]:
    """Compare the file before and after, so code that was already there is not blamed."""
    try:
        new_tree = ast.parse(after)
    except (SyntaxError, ValueError) as error:
        return [f"{file}: the result is not valid Python ({error})."]
    try:
        old_tree = ast.parse(before)
    except SyntaxError:
        old_tree = ast.parse("")
    problems = [
        f"{file}: importing {module} is not allowed."
        for module in sorted(imported_modules(new_tree) - imported_modules(old_tree))
        if module.split(".")[0] not in ALLOWED_IMPORTS
    ]
    added = risky_uses(new_tree) - risky_uses(old_tree)
    problems += [f"{file}: using {name} is not allowed." for name in sorted(added)]
    return problems


def template_problems(file: str, before: str, after: str) -> list[str]:
    return [
        f"{file}: adding {text!r} is not allowed."
        for text in FORBIDDEN_IN_TEMPLATES
        if after.lower().count(text) > before.lower().count(text)
    ]


def fix_problems(shop_dir: Path, edits: list[Edit]) -> list[str]:
    """Return every reason to refuse the fix. An empty list means it may be tested."""
    if not 1 <= len(edits) <= LIMITS.edits_per_fix:
        return [f"A fix needs between 1 and {LIMITS.edits_per_fix} edits."]
    allowed = source_files(shop_dir)
    before: dict[str, str] = {}
    after: dict[str, str] = {}
    for edit in edits:
        if edit.file not in allowed:
            return [f"{edit.file} is not a shop source file, so it can't be edited."]
        if len(edit.find) + len(edit.replace) > LIMITS.characters_per_edit:
            return [f"{edit.file}: the edit is too large. Change only the faulty lines."]
        if edit.file not in after:
            before[edit.file] = (shop_dir / edit.file).read_text(encoding="utf-8")
            after[edit.file] = before[edit.file]
        matches = after[edit.file].count(edit.find) if edit.find else 0
        if matches != 1:
            return [f"{edit.file}: the text to replace appears {matches} times, not once."]
        after[edit.file] = after[edit.file].replace(edit.find, edit.replace)

    problems = []
    for file, text in after.items():
        if text == before[file]:
            problems.append(f"{file}: the fix changes nothing.")
        check = python_problems if file.endswith(".py") else template_problems
        problems += check(file, before[file], text)
    return problems
