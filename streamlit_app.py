from pathlib import Path

import streamlit as st

from app import break_it, inside, monitoring, results
from app.signboard import NAME, SUBTITLE, show_sign

st.set_page_config(page_title=f"{NAME}: {SUBTITLE}", layout="wide")
st.html(Path(__file__).parent / "app" / "page.css")

pages = [
    st.Page(break_it.page, title="Break it", url_path="break-it", default=True),
    st.Page(inside.page, title="Inside the AI", url_path="inside-the-ai"),
    st.Page(monitoring.page, title="Monitoring", url_path="monitoring"),
    st.Page(results.page, title="Results", url_path="results"),
]
current = st.navigation(pages, position="hidden")
show_sign(pages, current)
with st.container(key="stage" if current is pages[0] else "paper"):
    current.run()
