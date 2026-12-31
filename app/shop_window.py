"""The shop's opening: the live page in a sandboxed frame, with a shutter that covers it."""

import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import streamlit as st

from app.visit import Visit, browse, read_click

CRACK = """
<svg class="crack" viewBox="0 0 700 600" preserveAspectRatio="none" aria-hidden="true">
  <path d="M330 430 270 380 210 372 120 310M330 430 300 500 240 540 225 600M330 430 400 480
    470 482 560 560M330 430 390 370 470 352 600 300M330 430 345 510 330 600M330 430 230 450
    120 440 0 480M330 430 460 420 580 440 700 425M330 430 345 360 325 300"/>
  <path d="M270 380 255 446 300 500 345 510 400 480 425 424 390 370 343 366ZM210 372 180 446
    240 540M470 482 520 430 470 352"/>
  <circle cx="330" cy="430" r="11"/>
</svg>
"""

HTML = f"""
<div class="opening" data-shutter="up">
  <iframe title="The shop" sandbox="allow-scripts allow-forms"></iframe>
  {CRACK}
  <div class="shutter"><ol class="steps" aria-live="polite" tabindex="0"></ol></div>
  <div class="notice" tabindex="-1" hidden></div>
  <div class="roller"></div>
</div>
"""

JS = """
const paint = (list, steps) => {
  while (list.children.length > steps.length) list.lastChild.remove();
  steps.forEach((step, place) => {
    const words = JSON.stringify(step);
    if (list.children[place]?.dataset.words === words) return;
    const item = document.createElement("li");
    item.dataset.words = words;
    item.className = step.now ? "now" : "";
    item.append(step.text);
    if (step.detail) {
      const detail = document.createElement("small");
      detail.append(step.detail);
      item.append(detail);
    }
    if (list.children[place]) list.children[place].replaceWith(item);
    else list.append(item);
    list.scrollTop = list.scrollHeight;
  });
};

export default function ({ data, parentElement, setTriggerValue }) {
  const opening = parentElement.querySelector(".opening");
  const frame = opening.querySelector("iframe");
  const notice = opening.querySelector(".notice");
  const wasWorking = opening.classList.contains("working");

  if (frame.srcdoc !== data.html) frame.srcdoc = data.html;
  frame.inert = data.shutter === "down";
  opening.dataset.shutter = data.shutter;
  opening.classList.toggle("cracked", data.cracked);
  opening.classList.toggle("working", data.working);
  opening.classList.remove("loading");
  paint(opening.querySelector(".steps"), data.steps);

  if (notice.dataset.shown !== data.notice) {
    notice.dataset.shown = data.notice;
    notice.innerHTML = data.notice;
    notice.hidden = !data.notice;
    if (data.notice) notice.focus({ preventScroll: true });
  }
  if (data.working !== wasWorking && matchMedia("(max-width: 640px)").matches) {
    document.querySelector('[data-testid="stMain"]').scrollTo(0, 0);
  }

  const decide = (event) => {
    const answer = event.target.closest("button")?.value;
    if (!answer) return;
    notice.querySelectorAll("button").forEach((button) => (button.disabled = true));
    setTriggerValue("decision", answer);
  };
  const listen = (event) => {
    if (event.source !== frame.contentWindow || !event.data?.method) return;
    opening.classList.add("loading");
    setTriggerValue("click", event.data);
  };
  notice.addEventListener("click", decide);
  window.addEventListener("message", listen);
  return () => {
    notice.removeEventListener("click", decide);
    window.removeEventListener("message", listen);
  };
}
"""

# Runs inside the frame. It turns links and forms into messages instead of real page loads.
FRAME_SCRIPT = """
const send = (method, path, form) => parent.postMessage({ method, path, form }, "*");
addEventListener("click", (event) => {
  const link = event.target.closest("a[href]");
  if (!link) return;
  event.preventDefault();
  send("GET", link.getAttribute("href"), {});
});
addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const method = (form.getAttribute("method") || "get").toUpperCase();
  send(method, form.getAttribute("action") || "/", Object.fromEntries(new FormData(form)));
});
"""

# The page's own stylesheet covers this too, so it shares the colours and fonts.
opening = st.components.v2.component("shop_opening", html=HTML, js=JS, isolate_styles=False)


@dataclass(frozen=True)
class Front:
    """What covers the shop."""

    # "up", "half" or "down"
    shutter: str = "up"
    cracked: bool = False
    # On a phone, the shutter takes the whole screen while the agent works.
    working: bool = False
    steps: list[dict] = field(default_factory=list)
    # HTML for the paper notice. Any text from the AI must already be escaped.
    notice: str = ""


def framed_page(html: str) -> str:
    """Allow only our own script. Anything else in the page can't run or reach the network."""
    code = secrets.token_urlsafe(12)
    policy = (
        f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{code}';"
        " form-action 'none'; base-uri 'none'"
    )
    return (
        f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{policy}">'
        f'<script nonce="{code}">{FRAME_SCRIPT}</script>{html}'
    )


def show_shop(visit: Visit, front: Front, decide: Callable[[bool], None]) -> None:
    if visit.page.get("framed") is None:
        visit.page["framed"] = framed_page(visit.page["html"])

    def follow_click() -> None:
        step = read_click(st.session_state.shop_opening.get("click"))
        if step:
            browse(visit, [step])

    def follow_decision() -> None:
        answer = st.session_state.shop_opening.get("decision")
        if answer in ("approve", "reject"):
            decide(answer == "approve")

    opening(
        key="shop_opening",
        data={"html": visit.page["framed"], **asdict(front)},
        on_click_change=follow_click,
        on_decision_change=follow_decision,
    )
