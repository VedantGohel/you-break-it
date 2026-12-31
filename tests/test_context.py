import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from bugs.load import Bug, break_shop, load_bugs
from checks.health import HEALTH_CHECKS
from checks.runner import run_checks
from repair.context import LESSONS_FILE, STRATEGIES, Problem
from repair.log_lines import without_repeats
from repair.settings import BUDGETS
from repair.tracing import RunRecorder
from repair.workflow import build_workflow, new_repair
from tests.scripted_model import ScriptedModel, diagnosis, fix, look_at

DEV_BUGS = {bug.id: bug for bug in load_bugs("dev")}
ALL_BUGS = [*DEV_BUGS.values(), *load_bugs("test")]


def broken(folder: Path, bug: Bug) -> Problem:
    copy = break_shop(folder / "copy", bug)
    results, log = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
    copy.add_log_lines(log)
    return Problem(copy, [result for result in results if not result.passed], bug.id)


def all_text(problem: Problem, strategy: str) -> str:
    return "\n".join(part.text for part in STRATEGIES[strategy](problem))


@pytest.mark.parametrize("bug", ALL_BUGS, ids=lambda bug: bug.id)
def test_no_strategy_shows_the_answer_or_local_folders(bug, tmp_path):
    problem = broken(tmp_path, bug)
    hidden = [bug.id, bug.cause, str(tmp_path), str(Path.home()), str(Path(__file__).parents[1])]
    hidden += [json.dumps(folder)[1:-1] for folder in hidden[2:]]
    if bug.preset:
        hidden.append(bug.preset)
    for strategy in STRATEGIES:
        text = all_text(problem, strategy)
        assert [secret for secret in hidden if secret in text] == []


def test_whole_prompts_do_not_show_the_answer(tmp_path):
    bug = DEV_BUGS["dev-02"]
    edit = bug.edits[0]
    model = ScriptedModel(
        look_at("recent_changes"),
        diagnosis("fix_code", "orders.py"),
        fix(edit.file, edit.replace, edit.find),
    )
    copy = break_shop(tmp_path / "copy", bug)
    workflow = build_workflow(model, InMemorySaver(), RunRecorder(tmp_path / "traces.db"))
    workflow.invoke(
        new_repair(copy, "focused_memory", bug.id), {"configurable": {"thread_id": "1"}}
    )
    assert len(model.prompts) == 3
    for prompt in model.prompts:
        assert "Traceback" in prompt
        assert bug.id not in prompt
        assert bug.cause not in prompt


def test_focused_shows_the_crashing_file_and_less_text(tmp_path):
    problem = broken(tmp_path, DEV_BUGS["dev-02"])
    focused = {part.title: part for part in STRATEGIES["focused"](problem)}
    assert "--- orders.py" in focused["Files named in the trace"].text
    assert "KeyError" in focused["Error trace"].text
    everything = STRATEGIES["everything"](problem)
    assert sum(p.tokens for p in focused.values()) < sum(p.tokens for p in everything) / 2


def test_everything_includes_every_source_file_uncut(tmp_path):
    text = all_text(broken(tmp_path, DEV_BUGS["dev-01"]), "everything")
    assert "--- app.py" in text
    assert "--- templates/totals.html" in text
    assert "[cut to fit the budget]" not in text


def test_sections_stay_inside_their_budgets(tmp_path):
    problem = broken(tmp_path, DEV_BUGS["dev-06"])
    for strategy, budget in (("everything", "everything"), ("focused_memory", "focused")):
        sections = STRATEGIES[strategy](problem)
        assert len(sections) == len(BUDGETS[budget])
        assert sum(part.tokens for part in sections) <= sum(BUDGETS[budget].values())


def test_memory_adds_up_to_three_lessons_from_other_bugs(tmp_path):
    bug = DEV_BUGS["dev-07"]
    lessons = STRATEGIES["focused_memory"](broken(tmp_path, bug))[-1].text
    assert 1 <= len(lessons.splitlines()) <= 3
    assert bug.cause not in lessons


def test_lessons_come_only_from_development_bugs():
    lessons = json.loads(LESSONS_FILE.read_text(encoding="utf-8"))
    assert {lesson["bug_id"] for lesson in lessons} == set(DEV_BUGS)
    for lesson in lessons:
        assert lesson["lesson"].startswith(DEV_BUGS[lesson["bug_id"]].cause)


def test_repeated_log_lines_are_shown_once_with_a_count():
    lines = [
        {"time": str(n), "level": "WARNING", "request_id": f"r{n}", "event": "slow"}
        for n in range(3)
    ]
    text = without_repeats([*lines, {**lines[0], "event": "other"}])
    assert len(text.splitlines()) == 2
    assert "(seen 3 times)" in text
