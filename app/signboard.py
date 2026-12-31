"""The painted sign at the top of every page: the project's name and the links."""

from html import escape

import streamlit as st
from streamlit.navigation.page import StreamlitPage

NAME = "You Break It"
SUBTITLE = "Self-Repairing Website AI Agent"
TAGLINE = "You break it, AI fixes it."


def show_sign(pages: list[StreamlitPage], current: StreamlitPage) -> None:
    with st.container(key="sign", horizontal=True):
        st.html(f'<p class="name">{escape(NAME)}</p><p class="tagline">{escape(TAGLINE)}</p>')
        with st.container(key="links", horizontal=True):
            for page in pages:
                key = "current_link" if page.url_path == current.url_path else None
                with st.container(key=key):
                    st.page_link(page)
