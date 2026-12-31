"""Three ways to choose what the AI sees about an incident."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from checks.runner import CheckResult
from repair.log_lines import read_entries, without_repeats
from repair.safety import source_files
from repair.settings import BUDGETS
from repair.shop_copy import ShopCopy
from repair.tools import describe_checks, describe_releases

LESSONS_FILE = Path(__file__).parents[1] / "bugs" / "lessons.json"
MOST_LESSONS = 3
TRACE_FILE = re.compile(r'File "shop/([\w/]+\.(?:py|html))"')


@dataclass(frozen=True)
class Section:
    title: str
    text: str
    tokens: int


@dataclass(frozen=True)
class Problem:
    copy: ShopCopy
    failed: list[CheckResult]
    # Which practice incident this is, if any, so its own lesson can be left out.
    bug_id: str = ""


def estimate_tokens(text: str) -> int:
    """About four characters to a token. The real count comes back with each AI reply."""
    return (len(text) + 3) // 4


def section(title: str, text: str, budget: int) -> Section:
    if estimate_tokens(text) > budget:
        text = text[: budget * 4 - 30] + "\n[cut to fit the budget]"
    return Section(title, text or "None.", estimate_tokens(text))


def read_source(copy: ShopCopy, file: str) -> str:
    return f"--- {file}\n{(copy.shop_dir / file).read_text(encoding='utf-8')}"


def everything(problem: Problem) -> list[Section]:
    copy, budget = problem.copy, BUDGETS["everything"]
    code = "\n".join(read_source(copy, file) for file in source_files(copy.shop_dir))
    logs = "\n".join(json.dumps(entry, ensure_ascii=False) for entry in read_entries(copy))
    return [
        section("Failed health checks", describe_checks(problem.failed), budget["failed_checks"]),
        section("Releases, newest first", describe_releases(copy), budget["releases"]),
        section("All source files", code, budget["source_code"]),
        section("All log lines", logs, budget["logs"]),
    ]


def first_trace(problem: Problem, entries: list[dict]) -> str:
    """The error trace behind the first failed check, or the start-up error."""
    failed_requests = {result.request_id for result in problem.failed}
    for entry in entries:
        if "trace" in entry and entry["request_id"] in failed_requests:
            return entry["trace"]
    start_up = problem.failed[0].problem
    return start_up if "Traceback" in start_up else ""


def files_in_trace(trace: str, available: list[str]) -> list[str]:
    """Shop files named in the trace, with the one nearest the error first."""
    named = reversed(TRACE_FILE.findall(trace))
    return [file for file in dict.fromkeys(named) if file in available]


def focused(problem: Problem) -> list[Section]:
    copy, budget = problem.copy, BUDGETS["focused"]
    failed_requests = {result.request_id for result in problem.failed}
    entries = read_entries(copy)
    related = [
        {name: value for name, value in entry.items() if name != "trace"}
        for entry in entries
        if entry["request_id"] in failed_requests or entry["level"] == "WARNING"
    ]
    trace = first_trace(problem, entries)
    available = source_files(copy.shop_dir)
    code = "\n".join(read_source(copy, file) for file in files_in_trace(trace, available))
    newest_release = describe_releases(copy).splitlines()[0]
    return [
        section("Failed health checks", describe_checks(problem.failed), budget["failed_checks"]),
        section("Error trace", trace, budget["error_trace"]),
        section("Related log lines", without_repeats(related), budget["logs"]),
        section("Files named in the trace", code, budget["named_files"]),
        section("Newest release", newest_release, budget["releases"]),
        section("Source files you can ask for", "\n".join(available), budget["file_list"]),
    ]


def error_name(trace: str) -> str:
    """The error type from the last line of a trace, such as KeyError."""
    return trace.strip().splitlines()[-1].partition(":")[0].strip() if trace else ""


def similarity(lesson: dict, failed: set[str], error: str) -> float:
    """Overlap of failed checks, plus one if the same kind of error was raised."""
    checks = set(lesson["failed_checks"])
    overlap = len(checks & failed) / len(checks | failed)
    return overlap + (1 if error and lesson["error"] == error else 0)


def similar_lessons(problem: Problem) -> list[str]:
    failed = {result.name for result in problem.failed}
    error = error_name(first_trace(problem, read_entries(problem.copy)))
    lessons = json.loads(LESSONS_FILE.read_text(encoding="utf-8"))
    scored = [
        (similarity(lesson, failed, error), lesson["lesson"])
        for lesson in lessons
        if lesson["bug_id"] != problem.bug_id
    ]
    best = sorted(scored, key=lambda pair: pair[0], reverse=True)[:MOST_LESSONS]
    return [lesson for score, lesson in best if score > 0]


def focused_memory(problem: Problem) -> list[Section]:
    lessons = "\n".join(f"- {lesson}" for lesson in similar_lessons(problem))
    title = "Lessons from other incidents, which may not apply here"
    return [*focused(problem), section(title, lessons, BUDGETS["focused"]["lessons"])]


STRATEGIES: dict[str, Callable[[Problem], list[Section]]] = {
    "everything": everything,
    "focused": focused,
    "focused_memory": focused_memory,
}


def as_text(sections: list[dict]) -> str:
    return "\n\n".join(f"{part['title']}:\n{part['text']}" for part in sections)
