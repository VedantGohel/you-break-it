import json
from datetime import UTC, datetime, timedelta

import pytest
from langfuse import Langfuse
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from bugs.load import break_shop, load_bugs
from repair.alerts import active_alerts
from repair.model import ModelError
from repair.tracing import RunRecorder, without_secrets
from repair.workflow import build_workflow, new_repair
from tests.scripted_model import ScriptedModel, diagnosis, fix, look_at

BUGS = {bug.id: bug for bug in load_bugs("dev")}
THREAD = {"configurable": {"thread_id": "1"}}


@pytest.fixture
def recorder(tmp_path) -> RunRecorder:
    return RunRecorder(tmp_path / "traces.db")


def repair(recorder: RunRecorder, tmp_path, bug_id: str, *answers) -> dict:
    copy = break_shop(tmp_path / "copy", BUGS[bug_id])
    workflow = build_workflow(ScriptedModel(*answers), InMemorySaver(), recorder)
    state = workflow.invoke(new_repair(copy, "focused", bug_id), THREAD)
    if "__interrupt__" in state:
        [waiting] = recorder.runs()
        assert waiting["status"] == "waiting"
        state = workflow.invoke(Command(resume=True), THREAD)
    return state


def fix_for(bug_id: str):
    edit = BUGS[bug_id].edits[0]
    return fix(edit.file, edit.replace, edit.find)


def test_run_and_every_step_are_saved(recorder, tmp_path):
    look = look_at("read_file", file="pricing.py")
    state = repair(recorder, tmp_path, "dev-01", look, diagnosis("fix_code"), fix_for("dev-01"))
    [run] = recorder.runs()
    assert (run["status"], run["outcome"], run["strategy"]) == ("finished", "fixed", "focused")
    assert (run["ai_calls"], run["input_tokens"], run["output_tokens"]) == (4, 400, 80)
    assert run["cost"] == pytest.approx((400 * 1.5 + 80 * 7.5) / 1_000_000)

    steps = recorder.steps(state["run_id"])
    asked = [step["name"] for step in steps if step["kind"] == "ai"]
    assert asked == ["diagnosis", "diagnosis", "fix", "report"]
    [tool] = [step for step in steps if step["kind"] == "tool"]
    assert "def format_money" in tool["output"]
    assert "Failed health checks" in next(step["input"] for step in steps if step["kind"] == "ai")


def test_failed_ai_call_is_saved_with_its_error(recorder, tmp_path):
    state = repair(recorder, tmp_path, "dev-01", ModelError("The AI call failed: timeout"))
    first = next(step for step in recorder.steps(state["run_id"]) if step["kind"] == "ai")
    assert first["error"] == "The AI call failed: timeout"


def test_keys_are_removed_from_traces(monkeypatch, recorder):
    monkeypatch.setenv("GOOGLE_API_KEY", "very-secret-value")
    with recorder.step("run", "ai", "diagnosis") as step:
        step.input = "key is very-secret-value"
        step.output = {"found": "AIza" + "x" * 35, "other": "sk-lf-1234-5678-9012"}
    saved = json.dumps(recorder.steps("run"))
    assert "very-secret-value" not in saved
    assert "AIza" not in saved
    assert "sk-lf" not in saved
    assert without_secrets("plain text") == "plain text"


def test_langfuse_gets_one_trace_even_when_the_run_pauses(tmp_path):
    exporter = InMemorySpanExporter()
    langfuse = Langfuse(
        public_key="pk-lf-test", secret_key="sk-lf-test", span_exporter=exporter, flush_at=1
    )
    recorder = RunRecorder(tmp_path / "traces.db", langfuse)
    repair(recorder, tmp_path, "dev-02", diagnosis("fix_code", "orders.py"), fix_for("dev-02"))
    langfuse.flush()
    spans = exporter.get_finished_spans()
    assert len({span.context.trace_id for span in spans}) == 1
    by_id = {span.context.span_id: span for span in spans}
    nested = next(span for span in spans if span.name == "fix")
    assert by_id[nested.parent.span_id].name == "write_fix"
    assert {"monitor", "human_approval", "report", "result"} <= {span.name for span in spans}
    assert not any(span.status.status_code.name == "ERROR" for span in spans)
    langfuse.shutdown()


def add_run(recorder: RunRecorder, number: int, **values) -> None:
    moment = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=number)
    row = {
        "id": f"run-{number:04d}",
        "started": moment.isoformat(),
        "updated": moment.isoformat(),
        "status": "finished",
        "outcome": "fixed",
        "cost": 0.01,
    }
    recorder.write("INSERT INTO runs", row | values)


def alert_names(recorder: RunRecorder) -> list[str]:
    return [alert.name for alert in active_alerts(recorder)]


def test_healthy_history_raises_no_alert(recorder):
    assert alert_names(recorder) == []
    for number in range(20):
        add_run(recorder, number)
    assert alert_names(recorder) == []


def test_low_fix_rate_raises_an_alert_and_old_runs_do_not_count(recorder):
    for number in range(30):
        add_run(recorder, number, outcome="restored" if number < 15 else "fixed")
    assert alert_names(recorder) == []
    for number in range(30, 45):
        add_run(recorder, number, outcome="restored")
    assert alert_names(recorder) == ["Low fix rate"]


def test_unusual_cost_raises_an_alert(recorder):
    for number in range(9):
        add_run(recorder, number)
    add_run(recorder, 9, cost=0.05)
    assert alert_names(recorder) == ["Unusual cost"]


def test_repeated_tool_errors_and_loops_raise_alerts(recorder):
    add_run(recorder, 1)
    for _ in range(5):
        with recorder.step("run-0001", "tool", "read_file") as step:
            step.input = "nope.py"
            step.error = "There is no source file called nope.py."
    assert alert_names(recorder) == ["Tool errors", "Repair in a loop"]


def test_stuck_run_raises_an_alert_but_waiting_for_approval_does_not(recorder):
    add_run(recorder, 1, status="running", outcome=None)
    add_run(recorder, 2, status="waiting", outcome=None)
    assert alert_names(recorder) == ["Stuck repair"]
