"""Page 2: everything the AI saw and did in one repair."""

import json
from datetime import datetime

import altair as alt
import pandas as pd
import streamlit as st

from app import desk
from app.saved import load_saved
from app.stand_in import StandInModel, source_label
from app.story import NOW_DOING, output_of
from app.visit import DEMO_BUGS
from repair.settings import APP

OUTCOMES = {
    "fixed": "fixed the code",
    "rolled_back": "undid a release",
    "asked_human": "asked a person",
    "restored": "failed, last version restored",
}
KINDS = {"ai": "AI call", "tool": "Tool", "node": "Plain code"}
# These wrap an AI or tool step that has its own row.
WRAPPERS = {"diagnose", "investigate", "write_fix", "write_report"}


def bug_name(bug_id: str) -> str:
    bug = DEMO_BUGS.get(bug_id)
    return bug.preset or bug.type.capitalize() if bug else "Repair"


def run_name(run: dict) -> str:
    moment = datetime.fromisoformat(run["started"])
    result = OUTCOMES.get(run["outcome"], run["status"])
    return f"{bug_name(run['bug_id'])}: {result} ({moment:%d %b, %H:%M} UTC)"


def step_name(step: dict) -> str:
    return NOW_DOING.get(step["name"], step["name"].replace("_", " ").capitalize())


def all_runs() -> dict[str, tuple[dict, list[dict]]]:
    """Live runs first, then saved ones. Works with no key and an empty database."""
    recorder = desk.repair_desk().recorder
    runs = {run["id"]: (run, recorder.steps(run["id"])) for run in recorder.runs(limit=50)}
    for saved in load_saved():
        runs.setdefault(saved.run["id"], (saved.run, saved.steps))
    return runs


def summary(run: dict) -> None:
    with st.container(horizontal=True):
        st.metric("AI calls", run["ai_calls"])
        st.metric("Tokens in", f"{run['input_tokens']:,}")
        st.metric("Tokens out", f"{run['output_tokens']:,}")
        st.metric("Estimated cost", f"${run['cost']:.4f}")
        st.metric("Working time", f"{run['seconds']:.1f} s")
    st.caption(
        f"Model: {run['model']}. Context strategy: {run['strategy']}. "
        f"Prompt version: {run['prompt_version']}. Attempts that failed: {run['attempts']}."
    )


def timeline(steps: list[dict]) -> None:
    began = datetime.fromisoformat(steps[0]["started"])
    rows = []
    for step in steps:
        if step["name"] in WRAPPERS or step["seconds"] is None:
            continue
        start = (datetime.fromisoformat(step["started"]) - began).total_seconds()
        rows.append(
            {
                "Step": f"{len(rows) + 1}. {step_name(step)}",
                "Kind": KINDS[step["kind"]],
                "Start": start,
                "End": start + step["seconds"],
                "Seconds": round(step["seconds"], 2),
            }
        )
    chart = (
        alt.Chart(pd.DataFrame(rows))
        .mark_bar(height=12, cornerRadius=3)
        .encode(
            x=alt.X("Start:Q", title="Seconds since the alert"),
            x2="End:Q",
            y=alt.Y("Step:N", sort=None, title=None, axis=alt.Axis(labelLimit=190)),
            color=alt.Color(
                "Kind:N",
                title=None,
                legend=alt.Legend(orient="top"),
                scale=alt.Scale(
                    domain=list(KINDS.values()), range=["#1f4a9c", "#c3202b", "#8a9490"]
                ),
            ),
            tooltip=["Step", "Kind", "Seconds"],
        )
    )
    st.altair_chart(chart, width="stretch")


def context_sizes(steps: list[dict]) -> None:
    sections = output_of(steps, "build_context").get("context", [])
    if sections:
        rows = [
            {"Section": part["title"], "Tokens (estimate)": part["tokens"]} for part in sections
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def pretty(text: str | None) -> str:
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False) if text else "Nothing."
    except json.JSONDecodeError:
        return text


def step_details(steps: list[dict]) -> None:
    calls = [step for step in steps if step["kind"] in ("ai", "tool")]
    if not calls:
        return
    position = st.selectbox(
        "Step",
        range(len(calls)),
        format_func=lambda n: f"{n + 1}. {step_name(calls[n])} ({KINDS[calls[n]['kind']]})",
    )
    step = calls[position]
    if step["error"]:
        st.error(step["error"])
    if step["kind"] == "ai":
        st.caption(
            f"{step['input_tokens']:,} tokens in, {step['output_tokens']:,} tokens out, "
            f"${step['cost']:.4f} estimated, {step['seconds'] or 0:.1f} s"
        )
        st.subheader("What the AI saw")
        st.code(step["input"], language="markdown", wrap_lines=True, height=420)
        st.subheader("What it answered")
    else:
        st.subheader("What the AI asked for")
        st.code(pretty(step["input"]), language="json", wrap_lines=True)
        st.subheader("What it got back")
    st.code(pretty(step["output"]), wrap_lines=True, height=300)


def page() -> None:
    st.title("Inside the AI")
    runs = all_runs()
    if not runs:
        st.info("No repairs yet. Break the shop first, then come back to see how the AI worked.")
        return
    chosen = st.selectbox("Repair", list(runs), format_func=lambda key: run_name(runs[key][0]))
    run, steps = runs[chosen]
    if run["model"] == StandInModel.name or APP.live_model == "saved":
        source_label()
    summary(run)
    st.subheader("Timeline")
    timeline(steps)
    st.subheader("How the context was built")
    context_sizes(steps)
    st.subheader("Every AI call and tool call")
    step_details(steps)
