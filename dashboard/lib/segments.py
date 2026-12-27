"""Segment A vs B (Overview, Revenue, Subscribers, Payments).

Two filter sets, A and B, each a COPY of the global dimension filters when first switched on. They live in
st.session_state["seg"] (never in the store "fs", never in the URL). Dates, granularity, comparison and the
data-quality toggles come from the global filters, so A and B always cover the same period: only the dimensions
differ. Each side is drawn with its own Ctx (dataclasses.replace) and its own widget-key prefix "seg:A:" / "seg:B:".
"""
from __future__ import annotations

import copy
import dataclasses

import pandas as pd
import streamlit as st

from lib import catalog, kpis, theme
from lib import filters as F
from lib import state_store as S
from lib.context import Ctx

KEY = "seg"
SIDES = ("A", "B")
NAME_MAX = 30
PAGE_CHARTS = {"overview": ["revenue_ttv", "active_subscriptions"], "revenue": ["mrr"], "subscribers": ["net_adds"],
               "payments": ["success_rate"]}
CARD = {k: (label, fmt) for k, label, fmt, _good, _help in kpis.CARDS}
PAGE_KPIS = {"overview": [k for k, *_ in kpis.CARDS], "revenue": ["revenue", "net_revenue", "mrr", "arpu"],
             "subscribers": ["active", "new", "churned", "net_adds", "churn_rate"]}
PAYMENT_KPIS = {"transactions": ("Transactions", "int"), "success_rate": ("Success rate", "percent"),
                "failed": ("Failed", "int"), "refunds": ("Refunds", "int"),
                "risk": ("Revenue at risk", "currency"), "fees": ("Processing fees", "currency")}


# ---------------------------------------------------------------- state
def _side_from_global() -> dict:
    fs = F.store()
    return {"dims": copy.deepcopy(F.active_dims(fs)), "cross": copy.deepcopy(fs["cross"])}


def seg_state() -> dict:
    ss = st.session_state
    if KEY not in ss:
        ss[KEY] = {"on": False, "A": None, "B": None, "names": {"A": "A", "B": "B"}}
    return ss[KEY]


def copy_global(side: str) -> None:
    seg_state()[side] = _side_from_global()


def _toggled() -> None:
    s = seg_state()
    s["on"] = bool(st.session_state.get("seg:on"))
    for side in SIDES:
        if s["on"] and s[side] is None:
            s[side] = _side_from_global()


def _dim_changed(side: str, col: str) -> None:
    dims = seg_state()[side]["dims"]
    vals = st.session_state.get(f"seg:{side}:dim:{col}") or []
    mode = dims.get(col, {}).get("mode", "include")
    if vals:
        dims[col] = {"values": list(vals), "mode": mode}
    else:
        dims.pop(col, None)


def _mode_changed(side: str, col: str) -> None:
    dims = seg_state()[side]["dims"]
    if col in dims:
        dims[col]["mode"] = "exclude" if st.session_state.get(f"seg:{side}:mode:{col}") == "Exclude" else "include"


def _named(side: str) -> None:
    seg_state()["names"][side] = (str(st.session_state.get(f"seg:{side}:name") or "").strip()[:NAME_MAX]) or side


def side_ctx(ctx: Ctx, side: dict) -> Ctx:
    """The page Ctx with this segment's dimensions (same dates / granularity / DQ toggles as the global filters)."""
    state = copy.deepcopy(ctx.state)
    state["dims"] = copy.deepcopy({c: s for c, s in side["dims"].items() if s.get("values")})
    state["cross"] = copy.deepcopy(side["cross"])
    return dataclasses.replace(ctx, state=state)


# ---------------------------------------------------------------- numbers
def page_values(ctx: Ctx, page: str) -> dict[str, float | None]:
    if page == "payments":
        t = ctx.agg("payments_daily", "SUM(transactions) transactions, SUM(successful_transactions) ok, "
                                      "SUM(failed_transactions) failed, SUM(refund_transactions) refunds, "
                                      "SUM(revenue_at_risk) risk, SUM(processing_fees) fees")
        r = t.iloc[0] if not t.empty else pd.Series(dtype=float)
        out = {k: S.clean_float(r.get(k)) for k in ("transactions", "failed", "refunds", "risk", "fees")}
        ok, fail = S.clean_float(r.get("ok")), out["failed"]
        out["success_rate"] = kpis._safe_div(ok, (ok or 0) + (fail or 0))
        return out
    s = kpis.summary(ctx, ctx.range)
    return {k: s.get(k) for k in PAGE_KPIS[page]}


def kpi_meta(page: str) -> dict[str, tuple[str, str]]:
    return PAYMENT_KPIS if page == "payments" else {k: CARD[k] for k in PAGE_KPIS[page]}


def delta_rows(a: dict, b: dict, meta: dict, cur: str = "USD") -> pd.DataFrame:
    """KPI · A · B · A − B · % vs B. Percent KPIs: A − B in percentage points, '% vs B' n/a.
    Missing value -> the theme's dash; B = 0 -> 'n/a' (never NaN / inf)."""
    rows = []
    for k, (label, fmt) in meta.items():
        va, vb = S.clean_float(a.get(k)), S.clean_float(b.get(k))
        diff = pct = theme.fmt_value(None)
        if va is not None and vb is not None:
            d = va - vb
            if fmt == "percent":
                diff, pct = f"{d * 100:+.1f} pp", theme.NA
            else:
                diff = ("+" if d > 0 else "") + theme.fmt_value(d, fmt, cur)
                pct = theme.NA if vb == 0 else f"{d / abs(vb):+.1%}"
        rows.append({"KPI": label, "A": theme.fmt_value(va, fmt, cur), "B": theme.fmt_value(vb, fmt, cur),
                     "A − B": diff, "% vs B": pct})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- UI
def _filters_popover(ctx: Ctx, side: str, data: dict, label: str) -> None:
    ss = st.session_state
    cols = [c for c in ctx.disc.get("dims", {}) if c in ctx.page_cols]
    for col in cols:                                   # seed the widgets from the segment (one source of truth)
        spec = data["dims"].get(col, {})
        ss[f"seg:{side}:dim:{col}"] = list(spec.get("values", []))
        ss[f"seg:{side}:mode:{col}"] = "Exclude" if spec.get("mode") == "exclude" else "Include only"
    n = sum(1 for c in data["dims"] if data["dims"][c].get("values")) + len(data["cross"])
    with st.popover(f"{label} filters ({n})" if n else f"{label} filters", key=f"seg:{side}:pop", width="stretch"):
        st.button("Copy the global filters", key=f"seg:{side}:copy", on_click=copy_global, args=(side,),
                  icon=":material/content_copy:")
        if data["cross"]:
            st.caption("Cross-filters: " + ", ".join(f"{ctx.label(c['col'])} = {c['value']}" for c in data["cross"]))
        for col in cols:
            st.multiselect(ctx.label(col), ctx.disc["dims"][col], key=f"seg:{side}:dim:{col}", placeholder="All",
                           on_change=_dim_changed, args=(side, col))
            if data["dims"].get(col, {}).get("values"):
                st.radio(f"{ctx.label(col)} mode", ["Include only", "Exclude"], key=f"seg:{side}:mode:{col}",
                         horizontal=True, label_visibility="collapsed", on_change=_mode_changed, args=(side, col))


def block(ctx: Ctx, page: str) -> None:
    """The 'Compare segments' toggle and, when on, the A vs B table + charts."""
    s = seg_state()
    st.session_state["seg:on"] = s["on"]
    st.toggle("Compare segments", key="seg:on", on_change=_toggled,
              help="Compare two filter sets (A and B) side by side: same dates and granularity as the filter bar, "
                   "only the dimension filters differ. Does not change the global filters.")
    if not s["on"]:
        return
    for side in SIDES:
        if s[side] is None:
            s[side] = _side_from_global()
    names = {}
    head = st.columns(2)
    for col, side in zip(head, SIDES):
        with col:
            st.session_state[f"seg:{side}:name"] = s["names"][side]
            st.text_input(f"Segment {side} name", key=f"seg:{side}:name", max_chars=NAME_MAX, on_change=_named,
                          args=(side,))
            names[side] = s["names"][side]
            _filters_popover(ctx, side, s[side], names[side])
    ctxs = {side: side_ctx(ctx, s[side]) for side in SIDES}
    vals = {side: page_values(ctxs[side], page) for side in SIDES}
    empty = [names[side] for side in SIDES if all(v is None for v in vals[side].values())]
    if empty:
        st.info(f"No data for segment {' and '.join(empty)} with these filters: change its filters or press "
                "'Copy the global filters'.", icon=":material/filter_alt_off:")
    table = delta_rows(vals["A"], vals["B"], kpi_meta(page), ctx.cur)
    table = table.rename(columns={"A": names["A"], "B": names["B"], "A − B": f"{names['A']} − {names['B']}",
                                  "% vs B": f"% vs {names['B']}"})
    st.dataframe(table, hide_index=True, key="seg:table")
    for cid in PAGE_CHARTS[page]:
        left, right = st.columns(2)
        for col, side in zip((left, right), SIDES):
            with col:
                st.markdown(f"**{names[side]}**")
                catalog.draw(ctxs[side], cid, ns=f"seg:{side}:")
    theme.source_line("Segments: same date range and granularity as the filter bar; only the dimension filters differ. "
                      "Segment filters are not saved in the link.")
