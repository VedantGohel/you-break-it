import os
from pathlib import Path

import streamlit as st

from app import break_it, inside, monitoring, results

LOOKS = Path(__file__).parent / "app" / "looks"

st.set_page_config(page_title="Break My Website", layout="wide")
look = os.environ.get("APP_LOOK", "lights")
st.html(LOOKS / "page.css")
st.html(LOOKS / f"{look}.css")

page = st.navigation(
    [
        st.Page(break_it.page, title="Break it", url_path="break-it", default=True),
        st.Page(inside.page, title="Inside the AI", url_path="inside-the-ai"),
        st.Page(monitoring.page, title="Monitoring", url_path="monitoring"),
        st.Page(results.page, title="Results", url_path="results"),
    ],
    position="top",
)
page.run()
