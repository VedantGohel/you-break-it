"""Shows a shop page in a sandboxed frame and passes the visitor's clicks back to Python."""

import secrets

import streamlit as st

from app.visit import Visit, browse, read_click

HTML = """
<div class="window">
  <div class="bar"><span class="address"></span><span class="state"></span></div>
  <iframe title="The shop" sandbox="allow-scripts allow-forms"></iframe>
</div>
"""

CSS = """
.window { border: var(--frame-border); border-radius: var(--radius); overflow: hidden;
  box-shadow: var(--frame-shadow); background: #fff; transition: box-shadow .6s; }
.bar { display: flex; justify-content: space-between; gap: 1rem; padding: .5rem .9rem;
  background: var(--bar); color: var(--bar-ink); font: 13px/1.4 system-ui, sans-serif; }
.address { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.state { font-weight: 700; white-space: nowrap; }
.broken .state { color: var(--bar-bad); }
iframe { display: block; width: 100%; height: 600px; border: 0; transition: opacity .2s; }
.loading iframe { opacity: .5; }
@media (max-width: 640px) { iframe { height: 440px; } }
@media (prefers-reduced-motion: reduce) { .window, iframe { transition: none; } }
"""

JS = """
export default function ({ data, parentElement, setTriggerValue }) {
  const box = parentElement.querySelector(".window");
  const frame = parentElement.querySelector("iframe");
  parentElement.querySelector(".address").textContent = "lantern-lane.example" + data.path;
  parentElement.querySelector(".state").textContent = data.label;
  box.className = "window" + (data.broken ? " broken" : "");
  if (frame.srcdoc !== data.html) frame.srcdoc = data.html;
  const listen = (event) => {
    if (event.source !== frame.contentWindow || !event.data?.method) return;
    box.classList.add("loading");
    setTriggerValue("click", event.data);
  };
  window.addEventListener("message", listen);
  return () => window.removeEventListener("message", listen);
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

shop_frame = st.components.v2.component("shop_window", html=HTML, css=CSS, js=JS)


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


def show_shop(visit: Visit, label: str, broken: bool) -> None:
    if visit.page.get("framed") is None:
        visit.page["framed"] = framed_page(visit.page["html"])

    def follow_click() -> None:
        step = read_click(st.session_state.shop_frame.get("click"))
        if step:
            browse(visit, [step])

    shop_frame(
        key="shop_frame",
        data={
            "html": visit.page["framed"],
            "path": visit.page["path"],
            "label": label,
            "broken": broken,
        },
        on_click_change=follow_click,
    )
