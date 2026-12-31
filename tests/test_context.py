import json
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from bugs.load import Bug, break_shop, load_bugs
from checks.runner import hide_folders
from repair.context import LESSONS_FILE, STRATEGIES, Problem
from repair.log_lines import without_repeats
from repair.settings import BUDGETS
from repair.tracing import RunRecorder
from repair.workflow import build_workflow, new_repair
from tests.broken_shops import broken_shop, each_bug
from tests.scripted_model import ScriptedModel, diagnosis, fix, look_at

DEV_BUGS = {bug.id: bug for bug in load_bugs("dev")}


def broken(bug: Bug) -> Problem:
    copy, results = broken_shop(bug.id)
    return Problem(copy, [result for result in results if not result.passed], bug.id)


def all_text(problem: Problem, strategy: str) -> str:
    return "\n".join(part.text for part in STRATEGIES[strategy](problem))


@each_bug
def test_no_strategy_shows_the_answer_or_local_folders(bug):
    problem = broken(bug)
    hidden = [
        bug.id,
        bug.cause,
        str(problem.copy.folder),
        str(Path.home()),
        str(Path(__file__).parents[1]),
    ]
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


def test_focused_shows_the_crashing_file_and_less_text():
    problem = broken(DEV_BUGS["dev-02"])
    focused = {part.title: part for part in STRATEGIES["focused"](problem)}
    assert "--- orders.py" in focused["Files named in the trace"].text
    assert "KeyError" in focused["Error trace"].text
    everything = STRATEGIES["everything"](problem)
    assert sum(p.tokens for p in focused.values()) < sum(p.tokens for p in everything) / 2


def test_everything_includes_every_source_file_uncut():
    text = all_text(broken(DEV_BUGS["dev-01"]), "everything")
    assert "--- app.py" in text
    assert "--- templates/totals.html" in text
    assert "[cut to fit the budget]" not in text


def test_sections_stay_inside_their_budgets():
    problem = broken(DEV_BUGS["dev-06"])
    for strategy, budget in (("everything", "everything"), ("focused_memory", "focused")):
        sections = STRATEGIES[strategy](problem)
        assert len(sections) == len(BUDGETS[budget])
        assert sum(part.tokens for part in sections) <= sum(BUDGETS[budget].values())


def test_memory_adds_up_to_three_lessons_from_other_bugs():
    bug = DEV_BUGS["dev-07"]
    lessons = STRATEGIES["focused_memory"](broken(bug))[-1].text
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


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/home/me/python/lib/python3.12/pathlib.py", "lib/python3.12/pathlib.py"),
        (
            "/home/me/site/.venv/lib/python3.12/site-packages/jinja2/a.py",
            "site-packages/jinja2/a.py",
        ),
        ("C:\\\\Users\\\\me\\\\Python312\\\\Lib\\\\pathlib.py", "Lib/pathlib.py"),
    ],
    ids=["Linux", "Linux package", "Windows"],
)
def test_folder_of_python_itself_is_hidden(path, shown):
    assert hide_folders(f'File "{path}", line 1', Path("shop-copy")) == f'File "{shown}", line 1'
