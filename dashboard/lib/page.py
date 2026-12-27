"""Every page starts with page.start(): header (icon + title + what the page answers) + the filter bar.

The bar is drawn by the page itself (not by app.py), so it sits at the top of the page content and the
widgets keep their state across pages (same keys everywhere)."""
from __future__ import annotations

import html

import streamlit as st

from lib import filterbar
from lib import filters as F
from lib.context import Ctx
from lib.data import columns


def start(title: str, icon: str, answers: str, datasets: tuple | list = ()) -> Ctx:
    app = st.session_state.get("_app")
    if app is None:
        st.error("Open the dashboard with:  py -m streamlit run dashboard/app.py")
        st.stop()
    settings, src, disc, bounds, common = app["settings"], app["src"], app["disc"], app["bounds"], app["common"]
    F.init_from_url(disc)
    st.title(f":material/{icon}: {title}")
    st.markdown(f'<div class="page-answers">{html.escape(answers)}</div>', unsafe_allow_html=True)
    page_cols: set = set()
    for ds in datasets:
        page_cols |= set(columns(ds))
    state = filterbar.render(settings, disc, bounds, page_cols, src.mode)
    ctx = Ctx(settings=settings, src=src, state=state, disc=disc, page_cols=page_cols, common=common)
    st.session_state["_ctx"] = ctx
    return ctx
