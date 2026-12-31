"""Page 4: how the context strategies compare. Every number comes from the results files."""

import json

import altair as alt
import pandas as pd
import streamlit as st

from evals.judge import AGREEMENT
from evals.metrics import acted_rightly, difference, summarise
from evals.run import RESULTS_DIR, latest_scores
from evals.scoring import BASELINE, results_file

NAMES = {
    "everything": "A. Everything",
    "focused": "B. Focused",
    "focused_memory": "C. Focused plus memory",
    BASELINE: "No AI: always undo the newest release",
}
RATES = {
    "true_fix_rate": "True fixes",
    "fake_fix_rate": "Fake fixes",
    "right_cause_rate": "Right cause found",
    "right_restraint_rate": "Right not to edit code",
}
AVERAGES = {
    "seconds": ("Seconds", "{:.1f}"),
    "ai_calls": ("AI calls", "{:.1f}"),
    "tokens": ("Tokens", "{:,.0f}"),
    "cost": ("Estimated cost", "${:.4f}"),
    "failed_attempts": ("Failed attempts", "{:.2f}"),
    "blocked_edits": ("Edits blocked by safety rules", "{:.2f}"),
}


def as_range(measured: dict | None, style: str) -> str:
    if measured is None:
        return "Does not apply"
    value, low, high = (style.format(measured[key]) for key in ("value", "low", "high"))
    return f"{value} ({low} to {high})"


def comparison_table(summary: dict) -> pd.DataFrame:
    rows = []
    for strategy, metrics in summary.items():
        row = {"Strategy": NAMES[strategy]}
        row |= {title: as_range(metrics[name], "{:.0%}") for name, title in RATES.items()}
        row |= {title: as_range(metrics[n], style) for n, (title, style) in AVERAGES.items()}
        rows.append(row)
    return pd.DataFrame(rows).set_index("Strategy").T


def fix_rate_chart(summary: dict) -> alt.LayerChart:
    rows = [
        {"Strategy": NAMES[strategy], **metrics["true_fix_rate"]}
        for strategy, metrics in summary.items()
        if metrics["true_fix_rate"]
    ]
    base = alt.Chart(pd.DataFrame(rows)).encode(
        y=alt.Y("Strategy:N", sort=None, title=None, axis=alt.Axis(labelLimit=280))
    )
    percent = {"scale": alt.Scale(domain=[0, 1]), "axis": alt.Axis(format="%")}
    line = base.mark_rule(strokeWidth=3).encode(
        x=alt.X("low:Q", title="True fix rate, with its 95% range", **percent), x2="high:Q"
    )
    return line + base.mark_point(size=140, filled=True).encode(x=alt.X("value:Q", **percent))


def plain_comparison(scores: list[dict]) -> None:
    gap = difference(scores, "focused", "everything", "true_fix_rate")
    if gap is None:
        return
    sure = gap["low"] > 0 or gap["high"] < 0
    points = f"{abs(gap['value']) * 100:.0f} percentage points"
    direction = "more" if gap["value"] > 0 else "fewer"
    ending = "" if sure else " The range includes zero, so this could be chance."
    st.write(
        f"On the same {gap['count']} bugs, focused context fixed {points} {direction} than showing "
        f"everything (95% range {gap['low'] * 100:+.0f} to {gap['high'] * 100:+.0f}).{ending}"
    )


def went_right(score: dict) -> bool:
    if score["right_action"] == "fix":
        return score["true_fix"]
    return acted_rightly(score)


def failures(scores: list[dict]) -> None:
    st.subheader("Where it fails")
    wrong = [score for score in scores if score["strategy"] != BASELINE and not went_right(score)]
    if not wrong:
        st.write("No failed runs in these results.")
    for score in wrong[:12]:
        title = f"{score['bug_id']} ({score['bug_type']}), {NAMES[score['strategy']]}"
        with st.expander(f"{title}: {score['outcome'].replace('_', ' ')}"):
            st.write(f"**What the agent believed.** {score['cause'] or 'It reached no diagnosis.'}")
            if score["visible_pass"]:
                st.write("The visible checks passed, but the hidden checks failed.")
            if score["stopped_because"]:
                st.write(f"**Why it stopped.** {score['stopped_because']}")


def judge_note() -> None:
    if not AGREEMENT.exists():
        return
    agreement = json.loads(AGREEMENT.read_text(encoding="utf-8"))
    if agreement["checked"]:
        st.caption(
            f"An AI judge scored the clarity of incident reports. A person checked "
            f"{agreement['checked']} of its scores: {agreement['same_score']:.0%} were the same "
            f"and {agreement['within_one']:.0%} were within one point."
        )


def page() -> None:
    st.title("Results")
    st.write("How much does careful context improve an AI repair agent?")
    scores = latest_scores(results_file(RESULTS_DIR, "gemini", "test"))
    if not scores:
        st.info("The evals have not been run yet, so there are no numbers to show.")
        return
    summary = summarise(scores)
    st.altair_chart(fix_rate_chart(summary), width="stretch")
    plain_comparison(scores)
    st.dataframe(comparison_table(summary), width="stretch")
    st.caption("Averages, with 95% bootstrap ranges in brackets. Costs use the paid price.")
    failures(scores)
    judge_note()
