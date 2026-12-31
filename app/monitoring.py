"""Page 3: how the agent is doing across all live repairs."""

import json
from collections import Counter
from statistics import mean

import altair as alt
import pandas as pd
import streamlit as st

from app import desk
from app.stand_in import stand_in_label
from repair.alerts import active_alerts, fix_rate
from repair.settings import ALERT_RULES


def show_alerts() -> None:
    alerts = active_alerts(desk.repair_desk().recorder)
    st.subheader("Alerts")
    if not alerts:
        st.success("No active alerts.")
    for alert in alerts:
        st.warning(f"**{alert.name}.** {alert.message}")


def summary(runs: list[dict]) -> None:
    recent = runs[: ALERT_RULES.window]
    rate = fix_rate(recent)
    with st.container(horizontal=True):
        st.metric(f"Fix rate, last {len(recent)}", "None yet" if rate is None else f"{rate:.0%}")
        st.metric("Average repair time", f"{mean(run['seconds'] for run in recent):.1f} s")
        st.metric("Average cost", f"${mean(run['cost'] for run in recent):.4f}")
        st.metric("Repairs", len(runs))
    st.caption("The fix rate leaves out repairs where the agent asked a person.")


def rate_over_time(runs: list[dict]) -> pd.DataFrame:
    """The fix rate after each repair, over the window that ends there."""
    oldest_first = runs[::-1]
    rows = []
    for end in range(1, len(oldest_first) + 1):
        rate = fix_rate(oldest_first[max(0, end - ALERT_RULES.window) : end])
        if rate is not None:
            rows.append({"Repair": end, "Fix rate": rate})
    return pd.DataFrame(rows)


def charts(runs: list[dict]) -> None:
    left, right = st.columns(2)
    with left:
        st.subheader("Fix rate over time")
        rates = rate_over_time(runs)
        if not rates.empty:
            line = (
                alt.Chart(rates)
                .mark_line(point=True)
                .encode(
                    x=alt.X("Repair:Q", axis=alt.Axis(tickMinStep=1)),
                    y=alt.Y(
                        "Fix rate:Q", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%")
                    ),
                )
            )
            st.altair_chart(line, width="stretch")
    with right:
        st.subheader("Checks that fail most")
        counts = Counter(name for run in runs for name in json.loads(run["failed_checks"]))
        rows = [
            {"Check": name.replace("_", " "), "Incidents": count}
            for name, count in counts.most_common(8)
        ]
        bars = (
            alt.Chart(pd.DataFrame(rows))
            .mark_bar()
            .encode(
                x=alt.X("Incidents:Q", axis=alt.Axis(tickMinStep=1)),
                y=alt.Y("Check:N", sort="-x", title=None),
            )
        )
        st.altair_chart(bars, width="stretch")


def page() -> None:
    st.title("Monitoring")
    runs = [run for run in desk.repair_desk().recorder.runs() if run["status"] == "finished"]
    if not runs:
        st.info("No live repairs yet. Break the shop and the numbers will appear here.")
        return
    stand_in_label()
    summary(runs)
    show_alerts()
    charts(runs)
