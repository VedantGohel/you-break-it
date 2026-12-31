"""Page 4: how the context strategies compare. Every number comes from the results files."""

import json

import altair as alt
import pandas as pd
import streamlit as st

from evals import metrics as test_metrics
from evals.metrics import acted_rightly, repairable
from evals.run import RESULTS_DIR, failed_calls_file, latest_scores, read_scores
from evals.scoring import BASELINE, JUDGE_AGREEMENT, results_file
from evals.time_limit import under_first_limit
from repair.context import STRATEGIES

TEST_RESULTS = results_file(RESULTS_DIR, "gemini", "test")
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

COMPARISONS = [("focused", "everything"), ("focused_memory", "focused")]

# Resampling takes seconds, and the results only change with a new release of the site.
summarise = st.cache_data(test_metrics.summarise, show_spinner="Working out the ranges")
difference = st.cache_data(test_metrics.difference, show_spinner=False)


def points(share: float) -> str:
    return f"{share * 100:+.0f} points"


COMPARED = {
    "true_fix_rate": ("True fix rate", points),
    "right_cause_rate": ("Right cause", points),
    "cost": ("Cost per repair", lambda dollars: f"{dollars:+.4f} dollars"),
    "ai_calls": ("AI calls per repair", lambda calls: f"{calls:+.1f}"),
    "seconds": ("Time per repair", lambda seconds: f"{seconds:+.0f} s"),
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


def main_finding(scores: list[dict], summary: dict) -> None:
    """Shown only while the results support it: a clear saving and no clear change in fixes."""
    cost = difference(scores, "focused", "everything", "cost")
    fixes = difference(scores, "focused", "everything", "true_fix_rate")
    if cost is None or fixes is None or cost["high"] >= 0 or not could_be_chance(fixes):
        return
    saved = -cost["value"] / summary["everything"]["cost"]["value"]
    st.write(
        f"**Showing the AI only what matters cut the cost by {saved:.0%}, with no clear "
        "difference in fixes.**"
    )


def plain_comparison(scores: list[dict]) -> None:
    gap = difference(scores, "focused", "everything", "true_fix_rate")
    if gap is None:
        return
    size = f"{abs(gap['value']) * 100:.0f} percentage points"
    direction = "more" if gap["value"] > 0 else "fewer"
    ending = " The range includes zero, so this could be chance." if could_be_chance(gap) else ""
    st.write(
        f"On the same {gap['count']} bugs, focused context fixed {size} {direction} than showing "
        f"everything (95% range {gap['low'] * 100:+.0f} to {gap['high'] * 100:+.0f}).{ending}"
    )


def old_limit_note(scores: list[dict]) -> None:
    if not STRATEGIES.keys() <= {score["strategy"] for score in scores}:
        return
    failed_calls = read_scores(failed_calls_file(TEST_RESULTS))
    strict = repairable(under_first_limit(scores, failed_calls))
    fixed = [sum(s["true_fix"] for s in strict if s["strategy"] == name) for name in STRATEGIES]
    bugs = len({score["bug_id"] for score in strict})
    st.write(
        "The time limit for one AI answer was raised from 40 to 90 seconds during the test. Under "
        f"the old limit, A would have fixed {fixed[0]}, B {fixed[1]} and C {fixed[2]} of "
        f"{bugs} bugs."
    )


def could_be_chance(gap: dict) -> bool:
    return gap["low"] <= 0 <= gap["high"]


def differences_table(scores: list[dict]) -> pd.DataFrame:
    """The planned comparisons from docs/design.md, bug by bug."""
    rows = []
    for better, worse in COMPARISONS:
        for metric, (name, style) in COMPARED.items():
            gap = difference(scores, better, worse, metric)
            if gap is None:
                continue
            rows.append(
                {
                    "Comparison": f"{NAMES[better]} compared with {NAMES[worse]}",
                    "Measure": name,
                    "Difference": style(gap["value"]),
                    "95% range": f"{style(gap['low'])} to {style(gap['high'])}",
                    "Could be chance": "Yes" if could_be_chance(gap) else "No",
                }
            )
    return pd.DataFrame(rows)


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
    if not JUDGE_AGREEMENT.exists():
        return
    agreement = json.loads(JUDGE_AGREEMENT.read_text(encoding="utf-8"))
    if agreement["checked"]:
        st.caption(
            f"An AI judge and a person scored the clarity of the same {agreement['checked']} "
            f"incident reports. They gave the same score {agreement['same_score']} times and were "
            f"within one point {agreement['within_one']} times. That is too little agreement for "
            "the judge to stand in for a person, so its scores are not used as a result."
        )


def page() -> None:
    st.title("Results")
    st.write("How much does careful context improve an AI repair agent?")
    scores = latest_scores(TEST_RESULTS)
    if not scores:
        st.info("The evals have not been run yet, so there are no numbers to show.")
        return
    summary = summarise(scores)
    main_finding(scores, summary)
    st.altair_chart(fix_rate_chart(summary), width="stretch")
    plain_comparison(scores)
    old_limit_note(scores)
    st.dataframe(comparison_table(summary), width="stretch")
    st.caption("Averages, with 95% bootstrap ranges in brackets. Costs use the paid price.")
    st.subheader("Differences on the same bugs")
    st.dataframe(differences_table(scores), hide_index=True, width="stretch")
    failures(scores)
    judge_note()
