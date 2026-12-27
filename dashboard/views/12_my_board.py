"""12 · My board: the charts you pinned with 📌 (saved in dashboard/state/board.json)."""
import streamlit as st

from lib import board, catalog, page
from lib.schema import DATASETS
from lib.sql import SQLSafetyError

ctx = page.start("My board", "push_pin", "Your pinned charts in one place. Pin a trend chart or an Explorer chart with 📌.",
                 [n for n, s in DATASETS.items() if s["kind"] == "fact"])
ss = st.session_state


def unavailable(why: str) -> None:
    st.caption(f":material/block: This chart is no longer available ({why}). Remove it, or pin it again.")


def draw_pin(pin: dict, ns: str) -> None:
    pctx, lost = board.pin_ctx(pin, ctx)
    st.caption(board.describe_filters(pin, ctx.settings)
               + (f" · {lost} frozen filter value{'s' if lost != 1 else ''} no longer exist{'s' if lost == 1 else ''}"
                  if lost else ""))
    if pin["chart"] == "explorer":
        try:
            df, _sql, _p = catalog.explorer_query(pctx, pin["spec"])
            catalog.explorer_draw(pctx, pin["spec"], df, ns=ns)
        except (SQLSafetyError, KeyError) as e:
            unavailable(f"Explorer: {e}")
        return
    d = catalog.CATALOG.get(pin["chart"])
    if d is None:
        unavailable(f"unknown chart '{pin['chart']}'")
        return
    if d.split_key:                                   # restore the pin's Split by / View the first time
        for k in ("split", "view"):
            wk = f"{ns}{k}_{d.split_key}"
            if wk not in ss and pin["settings"].get(k):
                ss[wk] = pin["settings"][k]
    catalog.draw(pctx, d.id, ns=ns)


pins = board.load()
if not pins:
    st.info("Nothing pinned yet: press **📌 Pin** under any trend chart (Overview, Revenue, Subscribers, Engagement, "
            "Payments, Promotions, App versions) or under an Explorer chart.", icon=":material/push_pin:")
else:
    st.caption(f"{len(pins)} pinned chart{'s' if len(pins) != 1 else ''} (max {board.MAX_PINS}). The global filters "
               "above apply to pins that follow them; frozen pins keep their own.")
    grid = st.columns(2)
    for i, pin in enumerate(pins):
        pid, ns = pin["id"], f"board:{pin['id']}:"
        with grid[i % 2].container(border=True, key=f"{ns}card"):
            st.text_input("Title", value=pin["title"], key=f"{ns}title", on_change=board.rename,
                          args=(pid, f"{ns}title"), max_chars=board.TITLE_MAX, label_visibility="collapsed")
            row = st.container(horizontal=True, gap="small", vertical_alignment="center")
            row.button("↑", key=f"{ns}up", on_click=board.move, args=(pid, -1), disabled=i == 0, help="Move up")
            row.button("↓", key=f"{ns}down", on_click=board.move, args=(pid, 1), disabled=i == len(pins) - 1,
                       help="Move down")
            row.button("Remove", key=f"{ns}remove", on_click=board.remove, args=(pid,), icon=":material/close:")
            target = catalog.PAGE_FILES.get(pin["page"])
            if target:
                row.page_link(target, label="Open on its page", icon=":material/open_in_new:")
            draw_pin(pin, ns)
