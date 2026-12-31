"""Turns saved steps into sentences a visitor can follow."""

import json
from dataclasses import dataclass

from checks.health import HEALTH_CHECKS

# What the page says while a step is running. Steps not listed here are not shown.
NOW_DOING = {
    "monitor": "Shopping like a customer to see what broke",
    "build_context": "Choosing what to show the AI",
    "diagnosis": "Working out the cause",
    "read_logs": "Reading the error log",
    "list_files": "Listing the shop's files",
    "read_file": "Reading the code",
    "search_code": "Searching the code",
    "recent_changes": "Looking at recent releases",
    "view_config": "Reading the shop's settings",
    "run_health_checks": "Shopping again to see what still fails",
    "fix": "Writing a small fix",
    "check_fix": "Checking the fix is safe to run",
    "run_tests": "Testing it on a separate copy of the shop",
    "note_attempt": "Noting what went wrong",
    "human_approval": "Passing on your decision",
    "release": "Putting it live",
    "ask_human": "Asking a person to step in",
    "restore": "Putting back the last working version",
    "report": "Writing the incident report",
}


@dataclass(frozen=True)
class Line:
    text: str
    detail: str = ""
    # "done", "doing" or "problem"
    mood: str = "done"
    seconds: float | None = None


def read_json(text: str | None) -> dict:
    return json.loads(text) if text else {}


def checked_line(output: dict) -> Line:
    failed = [check["name"].replace("_", " ") for check in output["failed"]]
    if not failed:
        return Line("Every customer check passed")
    detail = f"{len(failed)} of {len(HEALTH_CHECKS)} customer checks fail: {', '.join(failed)}"
    return Line("Found the damage", detail, "problem")


def context_line(output: dict) -> Line:
    tokens = sum(part["tokens"] for part in output["context"])
    titles = [part["title"].lower() for part in output["context"] if part["tokens"] > 1]
    return Line("Chose what to show the AI", f"About {tokens:,} tokens: {', '.join(titles)}")


def diagnosis_line(output: dict) -> Line:
    if output["next_step"] == "investigate":
        return Line("Decided to look closer before changing anything")
    sure = f"{output['confidence']:.0%} sure"
    return Line("Named a likely cause", f"{output['cause']} ({sure})")


def tool_line(step: dict) -> Line:
    asked = read_json(step["input"])
    if step["error"]:
        return Line("Asked for something that isn't there", step["error"], "problem")
    sentences = {
        "read_logs": "Read the error log",
        "list_files": "Listed the shop's files",
        "read_file": f"Read {asked.get('file')}",
        "search_code": f"Searched the code for “{asked.get('text')}”",
        "recent_changes": "Looked at recent releases",
        "view_config": "Read the shop's settings",
        "run_health_checks": "Shopped again to see what still fails",
    }
    return Line(sentences[step["name"]])


def check_fix_line(output: dict) -> Line:
    if output["problem"]:
        return Line("Safety rules refused the fix", output["problem"], "problem")
    return Line("Safety rules allowed the fix")


def test_line(output: dict) -> Line:
    if output["problem"]:
        return Line("That didn't fix it", output["problem"], "problem")
    return Line("It works on a test copy", f"All {len(HEALTH_CHECKS)} customer checks pass")


def approval_line(output: dict) -> Line:
    if output.get("stopped_because"):
        return Line("The on-call engineer rejected the fix", mood="problem")
    return Line("The on-call engineer approved the fix")


def release_line(output: dict) -> Line:
    if output["outcome"] == "rolled_back":
        return Line("Undid the newest release")
    return Line("Put the fix live")


FINISHED = {
    "monitor": checked_line,
    "build_context": context_line,
    "diagnosis": diagnosis_line,
    "fix": lambda output: Line("Wrote a small fix", output["explanation"]),
    "check_fix": check_fix_line,
    "run_tests": test_line,
    "note_attempt": lambda output: Line(f"Attempt {output['attempts']} failed, so it tries again"),
    "human_approval": approval_line,
    "release": release_line,
    "ask_human": lambda output: Line("Changed nothing and asked for a person"),
    "restore": lambda output: Line(
        "Put back the last working version", f"Because {output['stopped_because']}", "problem"
    ),
    "report": lambda output: Line("Wrote the incident report"),
}


def line_for(step: dict) -> Line | None:
    if step["name"] not in NOW_DOING:
        return None
    if step["seconds"] is None:
        return Line(NOW_DOING[step["name"]], mood="doing")
    if step["kind"] == "tool":
        line = tool_line(step)
    elif step["error"]:
        line = Line("The AI didn't answer properly", step["error"], "problem")
    elif step["output"] is None:
        line = Line("This step stopped unexpectedly", mood="problem")
    else:
        line = FINISHED[step["name"]](read_json(step["output"]))
    return Line(line.text, line.detail, line.mood, step["seconds"])


def tell(steps: list[dict]) -> list[Line]:
    return [line for step in steps if (line := line_for(step))]


def output_of(steps: list[dict], name: str) -> dict:
    """What the latest finished step with this name produced, or an empty dictionary."""
    found = [step for step in steps if step["name"] == name and step["output"]]
    return read_json(found[-1]["output"]) if found else {}


def seconds_offline(steps: list[dict]) -> float:
    """Working time until the shop was back, without the wait for approval or the report."""
    total = 0.0
    for step in steps:
        if step["kind"] == "node" and step["name"] != "write_report":
            total += step["seconds"] or 0
    return total
