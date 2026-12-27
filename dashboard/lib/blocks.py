"""Reusable page blocks: a main trend chart with a 'Split by' selector (stacked / lines / small multiples)."""
from __future__ import annotations

import streamlit as st

from lib import charts, kpis
from lib.context import Ctx

NONE = "(none)"


def trend_panel(ctx: Ctx, key: str, title: str, dataset: str, measure_sql: str, kind: str, *,
                snapshot: bool = False, additive: bool = True, split_dims: list[str] | None = None,
                target: bool = True, compare: bool = True, extra_where: str = "", height: int = 330,
                ns: str = "") -> None:
    """Trend of one measure. 'Split by' a dimension -> stacked areas (additive measures) or one line per value
    (ratios such as a success rate, which must never be stacked), or small multiples (one mini chart each).
    measure_sql / extra_where are fixed strings from page code. ns: widget-key prefix (see charts.render)."""
    cols = ctx.cols(dataset)
    dims = [d for d in (split_dims or []) if d in cols and d in ctx.disc.get("dims", {})]
    split, view = NONE, "Total"
    if dims:
        c1, c2 = st.columns([1.3, 2], vertical_alignment="bottom")
        if st.session_state.get(f"{ns}split_{key}") not in [NONE] + dims:   # e.g. a pin whose split column is gone
            st.session_state.pop(f"{ns}split_{key}", None)
        split = c1.selectbox("Split by", [NONE] + dims, key=f"{ns}split_{key}",
                             format_func=lambda d: "Nothing (total)" if d == NONE else ctx.label(d))
        if split != NONE:
            views = ["Stacked" if additive else "Lines", "Small multiples"]
            if st.session_state.get(f"{ns}view_{key}") not in views:
                st.session_state.pop(f"{ns}view_{key}", None)
            view = c2.radio("View", views, key=f"{ns}view_{key}", horizontal=True)
    if split == NONE:
        df = kpis.trend(ctx, dataset, measure_sql, snapshot=snapshot, extra_where=extra_where)
        cmp_df = kpis.compare_trend(ctx, dataset, measure_sql, snapshot=snapshot, extra_where=extra_where) \
            if compare else None
        fig = charts.line(df, "b", "y", kind=kind, currency=ctx.cur, title=title, compare=cmp_df,
                          anomalies=ctx.state["anomalies"], height=height)
        charts.render(fig, df.rename(columns={"b": ctx.gran, "y": key}), key, target=target, ns=ns)
    else:
        df = kpis.trend(ctx, dataset, measure_sql, snapshot=snapshot, by=split, extra_where=extra_where)
        if additive:
            df, order = charts.fold_other(df, split, "y")
        else:                                       # ratios: no 'Other' (cannot add ratios) -> top 5 by level
            order = list(df.groupby(split)["y"].mean().sort_values(ascending=False).index[:5]) if not df.empty else []
            df = df[df[split].isin(order)]
        t = f"{title} by {ctx.label(split).lower()}"
        if view == "Small multiples":
            fig = charts.small_multiples(df, "b", "y", split, order, kind=kind, currency=ctx.cur, title=t)
        else:
            fig = charts.line(df, "b", "y", split, kind=kind, currency=ctx.cur, title=t, area=additive,
                              stacked=additive, order=order, height=height)
        charts.render(fig, df.rename(columns={"b": ctx.gran, "y": key}), f"{key}_by_{split}", ns=ns)
    ctx.na_icon(dataset)
