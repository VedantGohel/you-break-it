"""The repair workflow as a LangGraph graph."""

import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from checks.health import HEALTH_CHECKS
from checks.runner import CheckResult, run_checks
from repair.answers import CodeFix, Diagnosis, IncidentReport
from repair.context import STRATEGIES, Problem, as_text
from repair.edits import Edit
from repair.model import ModelError, RepairModel
from repair.prompts.load import fill_prompt
from repair.safety import fix_problems, needs_approval, source_files
from repair.settings import LIMITS
from repair.shop_copy import ShopCopy
from repair.tools import build_tools, use_tool
from repair.tracing import RunRecorder

URGENT_CHECKS = {"browse", "log_in", "checkout"}


class RepairState(TypedDict, total=False):
    run_id: str
    copy_folder: str
    incident: dict
    failed: list[dict]
    strategy: str
    bug_id: str
    context: list[dict]
    diagnosis: dict
    findings: list[str]
    fix: dict | None
    problem: str | None
    earlier_attempts: list[str]
    attempts: int
    investigations: int
    ai_calls: int
    input_tokens: int
    output_tokens: int
    blocked_edits: int
    seconds_used: float
    stopped_because: str | None
    outcome: str
    report: dict


Node = Callable[[RepairState], RepairState]


def new_repair(copy: ShopCopy, strategy: str, bug_id: str = "") -> RepairState:
    return RepairState(
        run_id=uuid.uuid4().hex,
        strategy=strategy,
        bug_id=bug_id,
        copy_folder=str(copy.folder),
        findings=[],
        fix=None,
        problem=None,
        earlier_attempts=[],
        attempts=0,
        investigations=0,
        ai_calls=0,
        input_tokens=0,
        output_tokens=0,
        blocked_edits=0,
        seconds_used=0.0,
        stopped_because=None,
    )


def recorded(name: str, node: Node, recorder: RunRecorder, model: str) -> Node:
    """Record the step. Count working time only, so waiting for approval is free."""

    def run(state: RepairState) -> RepairState:
        started = recorder.clock()
        try:
            with recorder.step(state["run_id"], "node", name) as step:
                update = node(state)
                step.output = update
        except GraphInterrupt:
            recorder.save_run(state, "waiting", model)
            raise
        used = state["seconds_used"] + recorder.clock() - started
        update = {**update, "seconds_used": used}
        finished = name == "write_report" or update.get("outcome") == "healthy"
        recorder.save_run({**state, **update}, "finished" if finished else "running", model)
        return update

    return run


def shop_copy(state: RepairState) -> ShopCopy:
    return ShopCopy(Path(state["copy_folder"]))


def out_of_budget(state: RepairState) -> str | None:
    # One call is kept back for the report.
    if state["ai_calls"] >= LIMITS.ai_calls - 1:
        return "it used all its AI calls"
    if state["seconds_used"] >= LIMITS.seconds:
        return "it ran out of time"
    if state["attempts"] >= LIMITS.attempts:
        return f"{LIMITS.attempts} attempts did not work"
    return None


def as_lines(items: list[str]) -> str:
    return "\n\n".join(items) or "None."


def monitor(state: RepairState) -> RepairState:
    copy = shop_copy(state)
    results, log = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
    copy.add_log_lines(log)
    failed = [asdict(result) for result in results if not result.passed]
    return {"failed": failed} if failed else {"failed": [], "outcome": "healthy"}


def open_incident(state: RepairState) -> RepairState:
    names = [result["name"] for result in state["failed"]]
    incident = {
        "id": f"INC-{uuid.uuid4().hex[:8]}",
        "opened": datetime.now(UTC).isoformat(timespec="seconds"),
        "severity": "high" if URGENT_CHECKS.intersection(names) else "medium",
        "failed_checks": names,
    }
    return {"incident": incident}


def build_context(state: RepairState) -> RepairState:
    failed = [CheckResult(**result) for result in state["failed"]]
    problem = Problem(shop_copy(state), failed, state["bug_id"])
    return {"context": [asdict(part) for part in STRATEGIES[state["strategy"]](problem)]}


def decide(state: RepairState) -> RepairState:
    """Prepare a rollback, or clear the way for a new fix."""
    if state["diagnosis"]["next_step"] == "roll_back":
        shop_copy(state).prepare_roll_back()
    return {"fix": None, "problem": None}


def check_fix(state: RepairState) -> RepairState:
    copy = shop_copy(state)
    edits = [Edit(**edit) for edit in state["fix"]["edits"]]
    problems = fix_problems(copy.shop_dir, edits)
    if problems:
        blocked = state["blocked_edits"] + 1
        return {"problem": "Refused: " + " ".join(problems), "blocked_edits": blocked}
    copy.prepare_fix(edits)
    return {"problem": None}


def run_tests(state: RepairState) -> RepairState:
    copy = shop_copy(state)
    results, _ = run_checks(copy.candidate, HEALTH_CHECKS, copy.services())
    failed = [f"{result.name}: {result.problem}" for result in results if not result.passed]
    return {"problem": "Checks still failing: " + "; ".join(failed[:4]) if failed else None}


def note_attempt(state: RepairState) -> RepairState:
    """Carry forward a short summary of the failed attempt instead of the full history."""
    tried = state["fix"]["edits"] if state["fix"] else "Rolled back the newest release"
    summary = f"Believed cause: {state['diagnosis']['cause']}\nTried: {tried}\n{state['problem']}"
    return {
        "attempts": state["attempts"] + 1,
        "earlier_attempts": state["earlier_attempts"] + [summary[:1500]],
        "findings": state["findings"][-2:],
    }


def human_approval(state: RepairState) -> RepairState:
    approved = interrupt({"incident": state["incident"], "fix": state["fix"]})
    if approved is True:
        return {}
    return {"stopped_because": "the on-call engineer rejected the fix"}


def release(state: RepairState) -> RepairState:
    copy = shop_copy(state)
    if state["fix"] is None:
        copy.roll_back()
        copy.clear_candidate()
        return {"outcome": "rolled_back"}
    files = sorted({edit["file"] for edit in state["fix"]["edits"]})
    copy.release_candidate(state["incident"]["opened"], f"Repair {state['incident']['id']}", files)
    return {"outcome": "fixed"}


def ask_human(state: RepairState) -> RepairState:
    return {"outcome": "asked_human"}


def restore(state: RepairState) -> RepairState:
    copy = shop_copy(state)
    copy.clear_candidate()
    copy.restore_last_good()
    reason = state["stopped_because"] or out_of_budget(state)
    return {"outcome": "restored", "stopped_because": reason}


def after_monitor(state: RepairState) -> str:
    return "open_incident" if state["failed"] else END


def after_diagnose(state: RepairState) -> str:
    if state["stopped_because"] or out_of_budget(state):
        return "restore"
    diagnosis = state["diagnosis"]
    if diagnosis["next_step"] == "investigate":
        return "investigate" if state["investigations"] < LIMITS.investigations else "ask_human"
    unsure = diagnosis["confidence"] < LIMITS.lowest_confidence
    if diagnosis["next_step"] == "ask_human" or unsure:
        return "ask_human"
    return "decide"


def after_decide(state: RepairState) -> str:
    return "run_tests" if state["diagnosis"]["next_step"] == "roll_back" else "write_fix"


def after_write_fix(state: RepairState) -> str:
    return "restore" if state["stopped_because"] else "check_fix"


def after_check_fix(state: RepairState) -> str:
    return "note_attempt" if state["problem"] else "run_tests"


def after_run_tests(state: RepairState) -> str:
    if state["problem"]:
        return "note_attempt"
    files = [edit["file"] for edit in state["fix"]["edits"]] if state["fix"] else []
    return "human_approval" if needs_approval(files) else "release"


def after_note_attempt(state: RepairState) -> str:
    return "restore" if out_of_budget(state) else "diagnose"


def after_approval(state: RepairState) -> str:
    return "restore" if state["stopped_because"] else "release"


def ask_model(
    model: RepairModel,
    recorder: RunRecorder,
    state: RepairState,
    prompt: str,
    shape: type[BaseModel],
    field: str,
) -> RepairState:
    """Make one AI call and store the answer, or record why the repair has to stop."""
    calls = state["ai_calls"] + 1
    with recorder.step(state["run_id"], "ai", field) as step:
        step.input = prompt
        step.model = model.name
        try:
            answer = model.ask(prompt, shape)
        except ModelError as error:
            step.error = str(error)
            step.input_tokens, step.output_tokens = error.input_tokens, error.output_tokens
            result = {"stopped_because": str(error)}
        else:
            step.output = answer.value.model_dump()
            step.input_tokens, step.output_tokens = answer.input_tokens, answer.output_tokens
            result = {field: answer.value.model_dump()}
    return {
        **result,
        "ai_calls": calls,
        "input_tokens": state["input_tokens"] + step.input_tokens,
        "output_tokens": state["output_tokens"] + step.output_tokens,
    }


def nodes_that_call_out(model: RepairModel, recorder: RunRecorder) -> dict[str, Node]:
    """The steps that use the AI or a tool, each recorded inside its own step."""

    def investigate(state: RepairState) -> RepairState:
        count = state["investigations"] + 1
        request = Diagnosis(**state["diagnosis"]).request
        if request is None:
            return {"investigations": count, "findings": state["findings"] + ["No tool was named."]}
        asked = request.model_dump_json(exclude_none=True)
        with recorder.step(state["run_id"], "tool", request.tool) as step:
            step.input = asked
            result, worked = use_tool(shop_copy(state), request)
            step.output = result
            step.error = None if worked else result
        return {"investigations": count, "findings": state["findings"] + [f"{asked}\n{result}"]}

    def diagnose(state: RepairState) -> RepairState:
        tools = build_tools(shop_copy(state)).values()
        prompt = fill_prompt(
            "diagnose",
            tools="\n".join(f"- {tool.name}: {tool.description}" for tool in tools),
            investigations_left=LIMITS.investigations - state["investigations"],
            context=as_text(state["context"]),
            findings=as_lines(state["findings"]),
            earlier_attempts=as_lines(state["earlier_attempts"]),
        )
        return ask_model(model, recorder, state, prompt, Diagnosis, "diagnosis")

    def write_fix(state: RepairState) -> RepairState:
        copy = shop_copy(state)
        cause_file = state["diagnosis"]["cause_file"]
        known = cause_file in source_files(copy.shop_dir)
        prompt = fill_prompt(
            "write_fix",
            edits_per_fix=LIMITS.edits_per_fix,
            cause=state["diagnosis"]["cause"],
            context=as_text(state["context"]),
            cause_file=cause_file,
            source=(copy.shop_dir / cause_file).read_text("utf-8")
            if known
            else "Not a source file.",
            findings=as_lines(state["findings"]),
            earlier_attempts=as_lines(state["earlier_attempts"]),
        )
        return ask_model(model, recorder, state, prompt, CodeFix, "fix")

    def write_report(state: RepairState) -> RepairState:
        facts = {
            "failed checks": state["failed"],
            "diagnosis": state.get("diagnosis"),
            "code change": state["fix"] if state["outcome"] == "fixed" else None,
            "outcome": state["outcome"],
            "why it stopped": state["stopped_because"],
        }
        prompt = fill_prompt("write_report", facts=facts)
        update = ask_model(model, recorder, state, prompt, IncidentReport, "report")
        if "report" not in update:
            update["report"] = plain_report(state).model_dump()
        return update

    return {
        "investigate": investigate,
        "diagnose": diagnose,
        "write_fix": write_fix,
        "write_report": write_report,
    }


def plain_report(state: RepairState) -> IncidentReport:
    """Used when the AI can't be reached for the report."""
    outcomes = {
        "fixed": "The agent changed the code and the health checks passed.",
        "rolled_back": "The agent undid the newest release and the health checks passed.",
        "asked_human": "The agent changed nothing and asked for a person.",
        "restored": "The agent put back the last working version.",
    }
    return IncidentReport(
        title="Shop health checks failed",
        what_happened="These checks failed: " + ", ".join(state["incident"]["failed_checks"]),
        cause=state.get("diagnosis", {}).get("cause", "Not found."),
        what_was_done=outcomes[state["outcome"]],
        follow_up=f"Stopped because {state['stopped_because']}."
        if state["stopped_because"]
        else "Check the shop.",
    )


def build_workflow(
    model: RepairModel, checkpointer: BaseCheckpointSaver, recorder: RunRecorder
) -> CompiledStateGraph:
    graph = StateGraph(RepairState)
    nodes = {
        "monitor": monitor,
        "open_incident": open_incident,
        "build_context": build_context,
        "decide": decide,
        "check_fix": check_fix,
        "run_tests": run_tests,
        "note_attempt": note_attempt,
        "human_approval": human_approval,
        "release": release,
        "ask_human": ask_human,
        "restore": restore,
        **nodes_that_call_out(model, recorder),
    }
    for name, node in nodes.items():
        graph.add_node(name, recorded(name, node, recorder, model.name))

    graph.add_edge(START, "monitor")
    graph.add_conditional_edges("monitor", after_monitor, ["open_incident", END])
    graph.add_edge("open_incident", "build_context")
    graph.add_edge("build_context", "diagnose")
    graph.add_conditional_edges(
        "diagnose", after_diagnose, ["investigate", "decide", "ask_human", "restore"]
    )
    graph.add_edge("investigate", "diagnose")
    graph.add_conditional_edges("decide", after_decide, ["write_fix", "run_tests"])
    graph.add_conditional_edges("write_fix", after_write_fix, ["check_fix", "restore"])
    graph.add_conditional_edges("check_fix", after_check_fix, ["run_tests", "note_attempt"])
    graph.add_conditional_edges(
        "run_tests", after_run_tests, ["note_attempt", "human_approval", "release"]
    )
    graph.add_conditional_edges("note_attempt", after_note_attempt, ["diagnose", "restore"])
    graph.add_conditional_edges("human_approval", after_approval, ["release", "restore"])
    for name in ("release", "ask_human", "restore"):
        graph.add_edge(name, "write_report")
    graph.add_edge("write_report", END)
    return graph.compile(checkpointer=checkpointer)
