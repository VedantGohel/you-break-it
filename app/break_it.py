"""Page 1: break the shop and watch the repair."""

import time
from html import escape

import streamlit as st

from app.code_change import change_html, changes_from
from app.desk import repair_desk
from app.saved import has_ended, load_saved, steps_so_far
from app.shop_window import Front, show_shop
from app.stand_in import source_label
from app.story import Line, output_of, seconds_offline, tell
from app.visit import (
    HARD_BUG,
    break_visit,
    failing_checks,
    presets,
    show_the_spot,
    source_code,
    start_visit,
)
from bugs.load import Bug
from checks.health import HEALTH_CHECKS
from repair.settings import APP

SECONDS_BETWEEN_UPDATES = 0.7
CHECKS_PASS = f"All {len(HEALTH_CHECKS)} customer checks pass"


def set_up() -> None:
    if "visit" not in st.session_state:
        st.session_state.visit = start_visit()
        st.session_state.repairs_used = 0
        clear_repair()


def clear_repair() -> None:
    st.session_state.run_id = None
    st.session_state.job = None
    st.session_state.saved = None
    st.session_state.broken_code = {}
    # The live checks that fail after the repair, or None before it has ended.
    st.session_state.still_failing = None


def begin(bug: Bug) -> None:
    """Start a live repair, or a saved one when the limit is reached."""
    state = st.session_state
    clear_repair()
    desk = repair_desk()
    if state.repairs_used < APP.repairs_per_visitor and desk.can_repair_live():
        break_visit(state.visit, bug)
        state.broken_code = source_code(state.visit)
        state.run_id, state.job = desk.start(state.visit)
        state.repairs_used += 1
        return
    state.saved = next((saved for saved in load_saved() if saved.bug_id == bug.id), None)
    if state.saved:
        state.broken_code = state.saved.broken_code
        state.visit.page = dict(state.saved.broken_page)
        state.saved_from = time.monotonic()
    else:
        st.toast("Today's live repairs are used up and there is no saved run for that one.")


def decide(approved: bool) -> None:
    state = st.session_state
    # The browser can send one click twice. Only the first answer counts.
    if progress()[0] == "waiting":
        state.job = repair_desk().answer(state.run_id, state.visit.bug, approved)


def start_again() -> None:
    clear_repair()
    st.session_state.visit = start_visit()


def progress() -> tuple[str, list[dict]]:
    """Where the current repair stands: ready, repairing, waiting, finished or crashed."""
    state = st.session_state
    if state.saved:
        elapsed = time.monotonic() - state.saved_from
        ended = has_ended(state.saved, elapsed)
        return "finished" if ended else "repairing", steps_so_far(state.saved, elapsed)
    if state.run_id is None:
        return "ready", []
    recorder = repair_desk().recorder
    steps = recorder.steps(state.run_id)
    if not state.job.done():
        return "repairing", steps
    if state.job.exception():
        return "crashed", steps
    return recorder.run(state.run_id)["status"], steps


def final_run() -> dict:
    state = st.session_state
    return state.saved.run if state.saved else repair_desk().recorder.run(state.run_id)


def check_the_shop() -> None:
    """When a repair ends, check the live shop once and swap in its page."""
    state = st.session_state
    if state.still_failing is not None:
        return
    if state.saved:
        # Its checks ran when it was recorded, so only its page is swapped in.
        state.visit.page = dict(state.saved.final_page)
        state.still_failing = []
    else:
        show_the_spot(state.visit)
        state.still_failing = failing_checks(state.visit)


def story_html(lines: list[Line]) -> str:
    items = []
    for line in lines:
        detail = f"<small>{escape(line.detail)}</small>" if line.detail else ""
        clock = f"<time>{line.seconds:.1f} s</time>" if line.seconds is not None else ""
        items.append(f"<li><span>{escape(line.text)}{detail}</span>{clock}</li>")
    return f'<ol class="story">{"".join(items)}</ol>'


def painted(steps: list[dict]) -> list[dict]:
    return [
        {"text": line.text, "detail": line.detail, "now": line.mood == "doing"}
        for line in tell(steps)
    ]


def code_html(steps: list[dict]) -> str:
    changes = changes_from(output_of(steps, "fix"), st.session_state.broken_code)
    return "".join(change_html(change) for change in changes)


def approval_notice(steps: list[dict]) -> str:
    return (
        "<h2>Sign to put this live</h2><p>This fix touches login or checkout, so the agent needs"
        f" your say. {CHECKS_PASS} on a test copy.</p>{code_html(steps)}"
        '<div class="answers"><button class="approve" value="approve">Approve</button>'
        '<button class="reject" value="reject">Reject</button></div>'
    )


def help_notice(steps: list[dict]) -> str:
    cause = output_of(steps, "diagnosis").get("cause", "The agent could not find the cause.")
    needed = output_of(steps, "report").get("what_was_done", "The agent changed nothing.")
    return (
        f"<h2>Needs a person</h2><p><b>What's wrong.</b> {escape(cause)}</p>"
        f"<p><b>Where it stands.</b> {escape(needed)}</p>"
    )


def closed_notice(failing: list[str]) -> str:
    return (
        "<h2>Not safe to open</h2><p>The repair has ended, but the live shop still fails these"
        f" customer checks: {escape(', '.join(failing))}.</p>"
    )


def front(status: str, steps: list[dict]) -> Front:
    """What covers the shop. It only opens when the live shop passes every check."""
    if status == "ready":
        return Front()
    if status == "repairing":
        return Front("down", cracked=True, working=True, steps=painted(steps))
    if status == "waiting":
        return Front("down", cracked=True, working=True, notice=approval_notice(steps))
    if status != "finished":
        return Front("down", cracked=True, steps=painted(steps))
    if final_run()["outcome"] == "asked_human":
        return Front("half", cracked=True, notice=help_notice(steps))
    failing = st.session_state.still_failing
    if failing:
        return Front("down", cracked=True, notice=closed_notice(failing))
    return Front()


def heading(board: str, title: str, text: str) -> None:
    st.html(f'<p class="board">{board}</p><h1>{title}</h1><p>{text}</p>')


def ready_panel() -> None:
    st.html(
        "<h1>Go on, break this shop.</h1><p>Pick what goes wrong. An AI agent finds the fault,"
        " fixes the code and reopens the shop while you watch.</p>"
    )
    choices = presets()
    chosen = st.pills(
        "What should go wrong?",
        list(choices),
        default=next(iter(choices)),
        required=True,
        label_visibility="collapsed",
    )
    st.button("Break it", type="primary", key="break_it", on_click=begin, args=[choices[chosen]])
    st.button("Watch a hard one", type="tertiary", on_click=begin, args=[HARD_BUG])


def in_seconds(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole} second" if whole == 1 else f"{whole} seconds"


def closed_for(steps: list[dict]) -> str:
    return f"Closed for {in_seconds(seconds_offline(steps))}"


def result_heading(run: dict, steps: list[dict]) -> None:
    seconds = in_seconds(seconds_offline(steps))
    if run["outcome"] == "asked_human":
        text = "The agent changed nothing and asked for help. The notice says why."
        heading("Closed", "This one needs a person.", text)
    elif st.session_state.still_failing:
        text = "The live checks still fail, so the shutter stays down."
        heading("Closed", "The shop is still broken.", text)
    elif run["outcome"] == "restored":
        text = (
            f"The agent's repair didn't go live, because {escape(run['stopped_because'])}."
            f" {CHECKS_PASS} on the restored version."
        )
        heading("Open", "Last good version restored.", text)
    elif run["outcome"] == "rolled_back":
        text = f"The agent undid the release that broke the shop. {CHECKS_PASS} again."
        heading("Open", f"Back in business in {seconds}.", text)
    else:
        text = f"The agent fixed the code. {CHECKS_PASS} again."
        heading("Open", f"Back in business in {seconds}.", text)


def result_panel(steps: list[dict]) -> None:
    run = final_run()
    result_heading(run, steps)
    report = output_of(steps, "report")
    if report and run["outcome"] != "asked_human":
        st.html(f'<p class="why">{escape(report["cause"])}</p>')
    st.button("Break something else", type="primary", on_click=start_again)
    if run["outcome"] == "fixed":
        with st.expander("The code change"):
            st.html(code_html(steps))
    with st.expander("Every step the agent took"):
        st.html(story_html(tell(steps)))


def panel(status: str, steps: list[dict]) -> None:
    if status == "ready":
        ready_panel()
    elif status == "repairing" and len(tell(steps)) < 2:
        heading("Closed", "You broke it.", "The shutter's coming down.")
    elif status == "repairing":
        text = "The AI agent paints each step on the shutter as it works."
        heading(closed_for(steps), "Repairs under way.", text)
    elif status == "waiting":
        text = "You're the on-call engineer. Nothing goes live until you sign."
        heading(closed_for(steps), "Your call.", text)
    elif status == "finished":
        result_panel(steps)
    else:
        text = "The repair stopped unexpectedly. That's a fault in this demo, not in the shop."
        heading("Closed", "Something went wrong.", text)
        st.button("Start again", type="primary", on_click=start_again)


def stage(drawn_as: str) -> None:
    """The shop and the panel beside it. During a repair, this part redraws itself."""
    status, steps = progress()
    if status != drawn_as:
        st.rerun()
    shop, side = st.columns([1.32, 1], gap="large")
    with shop:
        show_shop(st.session_state.visit, front(status, steps), decide)
    with side, st.container(key="side"):
        panel(status, steps)


def page() -> None:
    set_up()
    status, _ = progress()
    if status == "finished":
        check_the_shop()
    if st.session_state.saved and APP.live_model != "saved":
        st.html('<p class="label">Saved run of an earlier repair, played back</p>')
    else:
        source_label()
    redraw = SECONDS_BETWEEN_UPDATES if status == "repairing" else None
    st.fragment(stage, run_every=redraw)(status)
