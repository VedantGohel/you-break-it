"""Page 1: break the shop and watch the repair."""

import time
from html import escape

import streamlit as st

from app.code_change import change_html, changes_from
from app.desk import repair_desk
from app.saved import SavedRun, has_ended, load_saved, steps_so_far
from app.shop_window import show_shop
from app.stand_in import stand_in_label
from app.story import Line, output_of, seconds_offline, tell
from app.visit import HARD_BUG, Visit, break_visit, presets, show_the_spot, start_visit
from bugs.load import Bug
from checks.health import HEALTH_CHECKS
from repair.safety import source_files
from repair.settings import APP

SECONDS_BETWEEN_UPDATES = 0.7
CHECKS_PASS = f"All {len(HEALTH_CHECKS)} customer checks pass again."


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
    st.session_state.shown_result = False


def begin(bug: Bug) -> None:
    """Start a live repair, or a saved one when the limit is reached."""
    state = st.session_state
    clear_repair()
    desk = repair_desk()
    if state.repairs_used < APP.repairs_per_visitor and desk.can_repair_live():
        break_visit(state.visit, bug)
        shop_dir = state.visit.copy.shop_dir
        state.broken_code = {
            file: (shop_dir / file).read_text(encoding="utf-8") for file in source_files(shop_dir)
        }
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


def show_result_page(saved: SavedRun | None, visit: Visit) -> None:
    """Swap the broken page for the repaired one, once."""
    if st.session_state.shown_result:
        return
    st.session_state.shown_result = True
    if saved:
        visit.page = dict(saved.final_page)
    else:
        show_the_spot(visit)


def story_html(lines: list[Line]) -> str:
    items = []
    for line in lines:
        detail = f"<small>{escape(line.detail)}</small>" if line.detail else ""
        clock = f"<time>{line.seconds:.1f} s</time>" if line.seconds is not None else ""
        items.append(
            f'<li class="{line.mood}"><span>{escape(line.text)}{detail}</span>{clock}</li>'
        )
    return f'<ol class="story" aria-live="polite">{"".join(items)}</ol>'


def ai_label() -> None:
    if st.session_state.saved:
        st.html(
            '<p class="label">Saved run. This repair happened earlier and is being replayed.</p>'
        )
    else:
        stand_in_label()


def ready_panel() -> None:
    st.html(
        "<h1>Go on, break this shop.</h1><p class='lead'>Pick what goes wrong. An AI agent finds"
        " the fault, fixes the code and reopens the shop while you watch.</p>"
    )
    choices = presets()
    chosen = st.pills(
        "What should go wrong?", list(choices), default=next(iter(choices)), required=True
    )
    st.button(
        "Break it",
        type="primary",
        width="stretch",
        key="break_it",
        on_click=begin,
        args=[choices[chosen]],
    )
    st.button("Watch a hard one", type="tertiary", on_click=begin, args=[HARD_BUG])
    ai_label()


@st.fragment(run_every=SECONDS_BETWEEN_UPDATES)
def follow_repair() -> None:
    status, steps = progress()
    if status != "repairing":
        st.rerun()
    offline = seconds_offline(steps)
    st.html(
        f'<h2 class="bad">The shop is broken</h2><p class="lead">Offline for {offline:.0f} s</p>'
    )
    st.html(story_html(tell(steps)))


def show_changes(steps: list[dict]) -> None:
    for change in changes_from(output_of(steps, "fix"), st.session_state.broken_code):
        st.html(change_html(change))


def approval_panel(steps: list[dict]) -> None:
    fix = output_of(steps, "fix")
    st.html(
        '<h2>Your call: put this fix live?</h2><p class="lead">You are the on-call engineer. This'
        " change touches login or checkout, so the agent can't release it alone.</p>"
        f"<p>{escape(fix['explanation'])} Every customer check passes on a test copy.</p>"
    )
    show_changes(steps)
    with st.container(horizontal=True, key="approval"):
        st.button("Approve", type="primary", on_click=decide, args=[True])
        st.button("Reject", on_click=decide, args=[False])
    with st.expander("What the agent did so far"):
        st.html(story_html(tell(steps)))


def headline(run: dict, steps: list[dict]) -> tuple[str, str, str]:
    """The class, title and explanation for how the repair ended."""
    seconds = f"{seconds_offline(steps):.0f} seconds"
    if run["outcome"] == "asked_human":
        return "bad", "This one needs a person", "The agent changed nothing and asked for help."
    if run["outcome"] == "restored":
        why = "The repair didn't work out, so the last working version is back."
        return "good", f"Back online in {seconds}", why
    if run["outcome"] == "rolled_back":
        return (
            "good",
            f"Back online in {seconds}",
            f"The agent undid the release that broke it. {CHECKS_PASS}",
        )
    return "good", f"Back online in {seconds}", f"The agent fixed the code. {CHECKS_PASS}"


def result_panel(steps: list[dict]) -> None:
    run = final_run()
    mood, title, explanation = headline(run, steps)
    st.html(f'<h2 class="{mood} finish">{title}</h2><p class="lead">{explanation}</p>')
    if run["outcome"] == "fixed":
        show_changes(steps)
    report = output_of(steps, "report")
    if report:
        st.html(
            f"<p><b>Cause.</b> {escape(report['cause'])}</p>"
            f"<p><b>What was done.</b> {escape(report['what_was_done'])}</p>"
        )
    st.button("Break something else", type="primary", on_click=start_again)
    with st.expander("Every step the agent took"):
        st.html(story_html(tell(steps)))
    ai_label()


def crashed_panel() -> None:
    st.html(
        '<h2 class="bad">The repair stopped unexpectedly</h2>'
        '<p class="lead">That is a fault in this demo, not in the shop.</p>'
    )
    st.button("Start again", type="primary", on_click=start_again)


def shop_label(status: str) -> tuple[str, bool]:
    if status == "ready":
        return "Open", False
    if status == "finished" and final_run()["outcome"] != "asked_human":
        return "Back online", False
    return "Broken", True


def page() -> None:
    set_up()
    status, steps = progress()
    visit = st.session_state.visit
    if status == "finished":
        show_result_page(st.session_state.saved, visit)
    label, broken = shop_label(status)
    st.html(f'<div class="shop-{"broken" if broken else "open"}"></div>')
    with st.container(key="stage"):
        shop, panel = st.columns([1.15, 1], gap="large")
        with shop:
            show_shop(visit, label, broken)
        with panel, st.container(key="panel"):
            if status == "ready":
                ready_panel()
            elif status == "repairing":
                follow_repair()
                ai_label()
            elif status == "waiting":
                approval_panel(steps)
            elif status == "finished":
                result_panel(steps)
            else:
                crashed_panel()
