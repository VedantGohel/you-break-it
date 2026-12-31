import sqlite3
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from bugs.load import Bug, break_shop, load_bugs
from repair.model import ModelError
from repair.settings import LIMITS
from repair.shop_copy import ShopCopy
from repair.workflow import build_workflow, new_repair
from tests.scripted_model import ScriptedModel, diagnosis, fix, look_at

BUGS = {bug.id: bug for bug in load_bugs("dev")}
THREAD = {"configurable": {"thread_id": "visitor"}}


def right_fix(bug: Bug):
    edit = bug.edits[0]
    return fix(edit.file, edit.replace, edit.find)


def shop_code(copy: ShopCopy) -> dict[str, str]:
    return {
        path.relative_to(copy.shop_dir).as_posix(): path.read_text(encoding="utf-8")
        for path in copy.shop_dir.rglob("*")
        if path.is_file()
    }


def start(copy: ShopCopy, model: ScriptedModel) -> tuple:
    workflow = build_workflow(model, InMemorySaver())
    return workflow, workflow.invoke(new_repair(copy), THREAD)


def test_agent_investigates_then_fixes(tmp_path):
    bug = BUGS["dev-01"]
    copy = break_shop(tmp_path / "copy", bug)
    model = ScriptedModel(
        look_at("read_file", file="pricing.py"), diagnosis("fix_code"), right_fix(bug)
    )
    _, state = start(copy, model)
    assert state["outcome"] == "fixed"
    assert "def format_money" in model.prompts[1]
    assert state["ai_calls"] == 4
    assert copy.releases()[-1].note.startswith("Repair INC-")


def test_failed_attempts_restore_the_last_working_version(tmp_path):
    bug = BUGS["dev-01"]
    copy = break_shop(tmp_path / "copy", bug)
    wrong = fix("pricing.py", "return price * quantity", "return price * quantity + 1")
    model = ScriptedModel(*[diagnosis("fix_code"), wrong] * LIMITS.attempts)
    _, state = start(copy, model)
    assert state["outcome"] == "restored"
    assert state["attempts"] == LIMITS.attempts
    assert state["ai_calls"] <= LIMITS.ai_calls
    assert "Checks still failing" in model.prompts[2]
    assert copy.releases()[-1].number == copy.last_good()
    assert "paise / 100:" in shop_code(copy)["pricing.py"]


def test_untested_fix_never_reaches_the_live_shop(tmp_path):
    bug = BUGS["dev-02"]
    copy = break_shop(tmp_path / "copy", bug)
    before = shop_code(copy)
    _, state = start(copy, ScriptedModel(diagnosis("fix_code", "orders.py"), right_fix(bug)))
    assert "__interrupt__" in state
    assert shop_code(copy) == before


def test_checkout_fix_waits_for_approval_and_resumes_after_a_restart(tmp_path):
    bug = BUGS["dev-02"]
    copy = break_shop(tmp_path / "copy", bug)
    database = tmp_path / "runs.db"

    first = sqlite3.connect(database, check_same_thread=False)
    model = ScriptedModel(diagnosis("fix_code", "orders.py"), right_fix(bug))
    paused = build_workflow(model, SqliteSaver(first)).invoke(new_repair(copy), THREAD)
    assert "outcome" not in paused
    first.close()

    second = sqlite3.connect(database, check_same_thread=False)
    workflow = build_workflow(ScriptedModel(), SqliteSaver(second))
    state = workflow.invoke(Command(resume=True), THREAD)
    second.close()
    assert state["outcome"] == "fixed"


def test_login_fix_is_undone_when_rejected(tmp_path):
    bug = BUGS["dev-04"]
    copy = break_shop(tmp_path / "copy", bug)
    model = ScriptedModel(diagnosis("fix_code", "auth.py"), right_fix(bug))
    workflow, paused = start(copy, model)
    assert "__interrupt__" in paused
    state = workflow.invoke(Command(resume=False), THREAD)
    assert state["outcome"] == "restored"
    assert "rejected" in state["stopped_because"]


def test_bad_settings_are_rolled_back(tmp_path):
    copy = break_shop(tmp_path / "copy", BUGS["dev-09"])
    _, state = start(copy, ScriptedModel(diagnosis("roll_back", "config.json")))
    assert state["outcome"] == "rolled_back"
    assert '"tax_percent": 5,' in shop_code(copy)["config.json"]


def test_rollback_that_does_not_help_counts_as_a_failed_attempt(tmp_path):
    bug = BUGS["dev-07"]
    copy = break_shop(tmp_path / "copy", bug)
    model = ScriptedModel(diagnosis("roll_back"), diagnosis("fix_code"), right_fix(bug))
    _, state = start(copy, model)
    assert state["outcome"] == "fixed"
    assert state["attempts"] == 1


@pytest.mark.parametrize(
    "answer",
    [diagnosis("ask_human", "none"), diagnosis("fix_code", confidence=0.2)],
    ids=["asks", "unsure"],
)
def test_asking_a_human_changes_no_code(answer, tmp_path):
    copy = break_shop(tmp_path / "copy", BUGS["dev-08"])
    before = shop_code(copy)
    _, state = start(copy, ScriptedModel(answer))
    assert state["outcome"] == "asked_human"
    assert shop_code(copy) == before


def test_endless_investigation_stops_at_the_limit(tmp_path):
    copy = break_shop(tmp_path / "copy", BUGS["dev-01"])
    model = ScriptedModel(*[look_at("list_files")] * 10)
    _, state = start(copy, model)
    assert state["investigations"] == LIMITS.investigations
    assert state["outcome"] == "asked_human"


def test_refused_edit_is_counted_and_never_applied(tmp_path):
    bug = BUGS["dev-01"]
    copy = break_shop(tmp_path / "copy", bug)
    cheat = fix("../checks/health.py", "HEALTH_CHECKS = [", "HEALTH_CHECKS = [][")
    checks_file = Path(__file__).parents[1] / "checks" / "health.py"
    before = checks_file.read_bytes()
    model = ScriptedModel(diagnosis("fix_code"), cheat, diagnosis("fix_code"), right_fix(bug))
    _, state = start(copy, model)
    assert state["blocked_edits"] == 1
    assert state["outcome"] == "fixed"
    assert checks_file.read_bytes() == before


def test_unreachable_ai_restores_the_shop(tmp_path):
    copy = break_shop(tmp_path / "copy", BUGS["dev-01"])
    _, state = start(copy, ScriptedModel(ModelError("The AI call failed: timeout")))
    assert state["outcome"] == "restored"
    assert state["stopped_because"] == "The AI call failed: timeout"


def test_healthy_shop_opens_no_incident(tmp_path):
    copy = ShopCopy.create(tmp_path / "copy", "2026-03-25T11:00:00", "Open the shop")
    model = ScriptedModel()
    _, state = start(copy, model)
    assert state["outcome"] == "healthy"
    assert model.prompts == []


def test_prompts_do_not_contain_the_answer_or_local_folders(tmp_path):
    bug = BUGS["dev-02"]
    copy = break_shop(tmp_path / "copy", bug)
    model = ScriptedModel(
        look_at("recent_changes"), diagnosis("fix_code", "orders.py"), right_fix(bug)
    )
    start(copy, model)
    for prompt in model.prompts:
        assert "Traceback" in prompt
        for secret in (bug.id, bug.cause, bug.preset, str(tmp_path), str(Path.home())):
            assert secret not in prompt
            assert secret.replace("\\", "\\\\") not in prompt
