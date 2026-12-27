"""The chart catalog: every chart that can be pinned to My board or drawn for Segment A / B.

Each entry is a function that draws ONE chart for a Ctx (the page's, a frozen pin's or a segment's). The page and
the board call the same function, so they always show the same chart. A pin stores only the chart id: the SQL lives
here in code, never in a file. Every widget key goes through `ns` (see charts.render) so a chart can be drawn twice.

v1.3 scope: the trend charts (time on the x axis). One-off visuals (Sankey, waterfall, calendars, heatmaps, treemap,
ranked lists) are not in the catalog; rebuild them in the Explorer and pin that instead.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd
import streamlit as st

from lib import blocks, charts, kpis, theme
from lib.context import Ctx


@dataclass(frozen=True)
class ChartDef:
    id: str
    page: str                    # url path of the page that shows it ("revenue")
    title: str
    draw: Callable[[Ctx, str], None]
    split_key: str | None = None  # trend_panel key: its "Split by" / "View" choices are saved with a pin


CATALOG: dict[str, ChartDef] = {}
PAGE_FILES = {"overview": "views/01_overview.py", "revenue": "views/02_revenue.py",
              "subscribers": "views/03_subscribers.py", "engagement": "views/05_engagement.py",
              "payments": "views/06_payments.py", "promotions": "views/07_promotions_value.py",
              "app-versions": "views/08_app_versions.py", "explorer": "views/11_explorer.py"}
SR = "SUM(successful_transactions) / NULLIF(SUM(successful_transactions) + SUM(failed_transactions), 0)"


def chart(cid: str, page: str, title: str, split_key: str | None = None):
    def deco(fn):
        CATALOG[cid] = ChartDef(cid, page, title, fn, split_key)
        return fn
    return deco


def draw(ctx: Ctx, cid: str, ns: str = "", pin: bool = True) -> None:
    """Draw one catalog chart; on its own page (ns == "") a 📌 Pin popover follows it."""
    d = CATALOG[cid]
    d.draw(ctx, ns)
    if pin and not ns:
        from lib import board
        board.pin_button(d.page, cid, d.title, split_key=d.split_key)


def _trend(ctx, ns, key, title, ds, measure, kind, **kw):
    blocks.trend_panel(ctx, key, title, ds, measure, kind, ns=ns, **kw)


# ---------------------------------------------------------------- Overview
@chart("revenue_ttv", "overview", "Revenue (TTV)", split_key="revenue_ttv")
def _revenue_ttv(ctx, ns):
    _trend(ctx, ns, "revenue_ttv", "Revenue (TTV)", "payments_daily", "SUM(ttv)", "currency",
           split_dims=["country", "plan_name", "business_line", "method", "device"])


@chart("active_subscriptions", "overview", "Active subscriptions", split_key="active_subscriptions")
def _active_subscriptions(ctx, ns):
    _trend(ctx, ns, "active_subscriptions", "Active subscriptions (end of each period)", "active_base_daily",
           "SUM(active_subscriptions)", "int", snapshot=True, split_dims=["plan_name", "billing_cycle", "business_line"])


# ---------------------------------------------------------------- Revenue
@chart("mrr", "revenue", "MRR", split_key="mrr")
def _mrr(ctx, ns):
    _trend(ctx, ns, "mrr", "MRR", "active_base_daily", "SUM(mrr)", "currency", snapshot=True,
           split_dims=["plan_name", "billing_cycle", "business_line"])


@chart("rev_mrr_plan", "revenue", "MRR by plan")
def _rev_mrr_plan(ctx, ns):
    df = kpis.trend(ctx, "active_base_daily", "SUM(mrr)", snapshot=True, by="plan_name")
    df, order = charts.fold_other(df, "plan_name", "y")
    fig = charts.line(df, "b", "y", "plan_name", kind="currency", currency=ctx.cur, title="MRR by plan",
                      area=True, stacked=True, order=order)
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "mrr"}), "rev_mrr_plan", ns=ns)


# ---------------------------------------------------------------- Subscribers
@chart("sub_base", "subscribers", "Active subscriptions by billing cycle")
def _sub_base(ctx, ns):
    df = kpis.trend(ctx, "active_base_daily", "SUM(active_subscriptions)", snapshot=True, by="billing_cycle")
    df, order = charts.fold_other(df, "billing_cycle", "y")
    fig = charts.line(df, "b", "y", "billing_cycle", kind="int", title="Active subscriptions by billing cycle",
                      area=True, stacked=True, order=order)
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "active_subscriptions"}), "sub_base", ns=ns)
    ctx.na_icon("active_base_daily")


@chart("sub_flows", "subscribers", "New vs churned")
def _sub_flows(ctx, ns):
    ds = "subscription_events_daily"
    new = kpis.trend(ctx, ds, "SUM(billable_acquisitions)").assign(series="New")
    ch = kpis.trend(ctx, ds, "-SUM(churn)").assign(series="Churned")
    df = pd.concat([new, ch], ignore_index=True)
    fig = charts.bars(df, "b", "y", "series", kind="int", title="New vs churned (churn shown below zero)",
                      order=["New", "Churned"])
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "subscriptions"}), "sub_flows", ns=ns)


@chart("net_adds", "subscribers", "Net adds", split_key="net_adds")
def _net_adds(ctx, ns):
    _trend(ctx, ns, "net_adds", "Net adds", "subscription_events_daily", "SUM(billable_acquisitions) - SUM(churn)",
           "int", split_dims=["country", "plan_name", "billing_cycle", "channel", "device"])


@chart("sub_reasons", "subscribers", "Churn by cancel reason")
def _sub_reasons(ctx, ns):
    df = kpis.trend(ctx, "subscription_events_daily", "SUM(churn)", by="reason", extra_where="event_type = 'cancel'")
    df, order = charts.fold_other(df, "reason", "y")
    fig = charts.bars(df, "b", "y", "reason", kind="int", title="Churn by cancel reason", order=order,
                      select_dim="reason")
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "churned"}), "sub_reasons", select_dim="reason",
                  disc=ctx.disc, ns=ns)


@chart("sub_instant", "subscribers", "Instant churns, reconnections, instant paid")
def _sub_instant(ctx, ns):
    w, p, _ = ctx.where("kpi_subscriptions_daily")
    d = ctx.q(f'SELECT {ctx.bucket("date")} b, SUM(instant_churns) instant_churns, SUM(reconnections) reconnections, '
              f'SUM(instant_paid_acquisitions) instant_paid FROM "kpi_subscriptions_daily"{w} GROUP BY 1 ORDER BY 1', p)
    long = d.melt(id_vars="b", var_name="series", value_name="y")
    fig = charts.line(long, "b", "y", "series", kind="int", title="Instant churns, reconnections, instant paid",
                      order=["instant_churns", "reconnections", "instant_paid"])
    charts.render(fig, d, "sub_instant", ns=ns)
    st.caption(":material/info: From kpi_subscriptions_daily",
               help="This KPI view has no dimensions: only the date range applies to this chart.")


# ---------------------------------------------------------------- Engagement
@chart("eng_dau_mau", "engagement", "DAU, WAU, MAU")
def _eng_dau_mau(ctx, ns):
    w, p, _ = ctx.where("usage_daily")
    dau = ctx.q(f'SELECT CAST(date AS DATE) b, SUM(dau) y FROM "usage_daily"{w} GROUP BY 1', p)
    dau = kpis.mark_partial(dau, ctx, gran="day").assign(series="DAU")
    w, p, _ = ctx.where("usage_active_periods")
    per = ctx.q(f'SELECT CAST(date AS DATE) b, period_type, SUM(active_users) y FROM "usage_active_periods"{w} '
                'GROUP BY 1, 2', p)
    parts = [dau]
    for ptype, name in (("week", "WAU"), ("month", "MAU")):
        x = per[per["period_type"] == ptype].drop(columns="period_type")
        parts.append(kpis.mark_partial(x, ctx, gran=ptype).assign(series=name))
    df = pd.concat(parts, ignore_index=True)
    if ctx.state.get("hide_partial") and not df.empty:
        df = df[~df["partial"].astype(bool)]
    fig = charts.line(df, "b", "y", "series", kind="int", title="DAU, WAU (week start), MAU (month start)",
                      order=["DAU", "WAU", "MAU"])
    charts.render(fig, df.rename(columns={"b": "date", "y": "users"}), "eng_dau_mau", ns=ns)
    theme.source_line("WAU and MAU are recounted per week / month (distinct users), never summed from days.")


@chart("eng_stickiness", "engagement", "Stickiness (DAU ÷ MAU)")
def _eng_stickiness(ctx, ns):
    w, p, _ = ctx.where("usage_daily")
    d = ctx.q("SELECT CAST(date_trunc('month', CAST(date AS DATE)) AS DATE) b, AVG(x) dau FROM "
              f'(SELECT date, SUM(dau) x FROM "usage_daily"{w} GROUP BY 1) GROUP BY 1', p)
    w, p, _ = ctx.where("usage_active_periods")
    w = (w + " AND " if w else " WHERE ") + "period_type = 'month'"
    m = ctx.q(f'SELECT CAST(date AS DATE) b, SUM(active_users) mau FROM "usage_active_periods"{w} GROUP BY 1', p)
    st_df = d.merge(m, on="b")
    st_df["y"] = kpis.ratio(st_df["dau"], st_df["mau"]).values
    st_df = kpis.mark_partial(st_df, ctx, gran="month")
    if ctx.state.get("hide_partial") and not st_df.empty:
        st_df = st_df[~st_df["partial"].astype(bool)]
    fig = charts.line(st_df, "b", "y", kind="percent", title="Stickiness (average DAU ÷ MAU, per month)")
    charts.render(fig, st_df.rename(columns={"y": "stickiness"}), "eng_stickiness", target=True, ns=ns)


@chart("eng_engaged", "engagement", "Engaged share of the base")
def _eng_engaged(ctx, ns):
    w, p, _ = ctx.where("usage_daily")
    wa, pa, _ = ctx.where("active_base_daily")
    df = ctx.q(f'SELECT {ctx.bucket("date")} b, AVG(u.x / NULLIF(a.y, 0)) y FROM '
               f'(SELECT date, SUM(dau) x FROM "usage_daily"{w} GROUP BY 1) u JOIN '
               f'(SELECT date, SUM(active_subscriptions) y FROM "active_base_daily"{wa} GROUP BY 1) a USING (date) '
               'GROUP BY 1 ORDER BY 1', list(p) + list(pa))
    df = kpis.apply_partial(df, ctx)
    fig = charts.line(df, "b", "y", kind="percent", title="Engaged share of the base (DAU ÷ active subscriptions)",
                      anomalies=ctx.state["anomalies"])
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "engaged_share"}), "eng_engaged", ns=ns)


@chart("hours_per_user_day", "engagement", "Watch hours per active user-day", split_key="hours_per_user_day")
def _hours_per_user_day(ctx, ns):
    _trend(ctx, ns, "hours_per_user_day", "Watch hours per active user-day", "usage_daily",
           "SUM(watch_hours) / NULLIF(SUM(dau), 0)", "float", additive=False, split_dims=["country", "device"])


@chart("dau_total", "engagement", "Active user-days", split_key="dau_total")
def _dau_total(ctx, ns):
    _trend(ctx, ns, "dau_total", "Active user-days", "usage_daily", "SUM(dau)", "int", split_dims=["country", "device"])


# ---------------------------------------------------------------- Payments
@chart("pay_volume", "payments", "Transactions by status")
def _pay_volume(ctx, ns):
    df = kpis.trend(ctx, "payments_daily", "SUM(transactions)", by="status")
    order = [s for s in ("SUCCESS", "FAILED", "REFUNDED") if s in set(df.get("status", []))]
    fig = charts.bars(df, "b", "y", "status", kind="int", title="Transactions by status", order=order,
                      select_dim="status")
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "transactions"}), "pay_volume", select_dim="status",
                  disc=ctx.disc, ns=ns)


@chart("pay_refunds", "payments", "Refunds (count)")
def _pay_refunds(ctx, ns):
    df = kpis.trend(ctx, "payments_daily", "SUM(refund_transactions)")
    amt = kpis.trend(ctx, "payments_daily", "-SUM(refunds)")
    fig = charts.bars(df, "b", "y", kind="int", title="Refunds (count)")
    charts.render(fig, df.merge(amt.drop(columns="partial", errors="ignore"), on="b", how="left",
                                suffixes=("_count", "_amount")).rename(columns={"b": ctx.gran}), "pay_refunds", ns=ns)


@chart("success_rate", "payments", "Payment success rate", split_key="success_rate")
def _success_rate(ctx, ns):
    _trend(ctx, ns, "success_rate", "Payment success rate", "payments_daily", SR, "percent", additive=False,
           split_dims=["method", "country", "plan_name", "device", "currency"])


@chart("pay_rate_method", "payments", "Success rate by payment method")
def _pay_rate_method(ctx, ns):
    df = kpis.trend(ctx, "payments_daily", SR, by="method")
    order = sorted(df["method"].unique()) if not df.empty else []
    fig = charts.line(df, "b", "y", "method", kind="percent", title="Success rate by payment method", order=order)
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "success_rate"}), "pay_rate_method", ns=ns)


# ---------------------------------------------------------------- Promotions & value
@chart("promo_trend", "promotions", "New subscribers with / without promo")
def _promo_trend(ctx, ns):
    ds = "subscription_events_daily"
    tr = kpis.trend(ctx, ds, "SUM(acquisitions_with_promo)").assign(series="With promo")
    tr2 = kpis.trend(ctx, ds, "SUM(billable_acquisitions) - SUM(acquisitions_with_promo)").assign(series="Without promo")
    both = pd.concat([tr, tr2], ignore_index=True)
    fig = charts.bars(both, "b", "y", "series", kind="int", title="New subscribers with / without promo",
                      order=["With promo", "Without promo"])
    charts.render(fig, both.rename(columns={"b": ctx.gran, "y": "subscribers"}), "promo_trend", ns=ns)


@chart("value_arpu", "promotions", "ARPU, ARPPU, ARPT per month")
def _value_arpu(ctx, ns):
    w, p, _ = ctx.where("kpi_revenue_monthly")
    rv = ctx.q(f'SELECT date, arpu_ttv, arppu_ttv, arpt_ttv FROM "kpi_revenue_monthly"{w} ORDER BY date', p)
    long = rv.melt(id_vars="date", var_name="series", value_name="y")
    long["series"] = long["series"].map({"arpu_ttv": "ARPU", "arppu_ttv": "ARPPU", "arpt_ttv": "ARPT"})
    fig = charts.line(long, "date", "y", "series", kind="currency", currency=ctx.cur,
                      title="ARPU, ARPPU, ARPT per month (TTV)", order=["ARPU", "ARPPU", "ARPT"])
    charts.render(fig, rv, "value_arpu", ns=ns)
    theme.source_line("From kpi_revenue_monthly: only the date filter applies (ARPPU needs distinct paying users per month).")


# ---------------------------------------------------------------- App versions
def version_key(v: str):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


@chart("app_share", "app-versions", "Share of events by app version")
def _app_share(ctx, ns):
    df = kpis.trend(ctx, "app_version_daily", "SUM(events)", by="app_version", partial=True)
    shown, order = charts.fold_other(df, "app_version", "y")
    order = sorted([o for o in order if o != "Other"], key=version_key, reverse=True) + (["Other"] if "Other" in order else [])
    fig = charts.bars(shown, "b", "y", "app_version", kind="int", percent=True, order=order, select_dim="app_version",
                      title="Share of events by app version (100%)")
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": "events"}), "app_share", select_dim="app_version",
                  disc=ctx.disc, ns=ns)


# ---------------------------------------------------------------- Explorer (any chart the user builds)
EXPLORER_CHARTS = ["bar", "stacked", "line", "area", "heatmap", "scatter", "box", "treemap", "table", "pivot"]


def explorer_query(ctx: Ctx, spec: dict):
    """(df, sql, params) for an Explorer spec. Every name is checked against the dataset schema (also when the spec
    comes from board.json); anything unknown raises SQLSafetyError, which the board shows as 'unavailable'."""
    from lib.schema import DATASETS
    from lib.sql import SQLSafetyError, build_aggregate
    ds = spec.get("ds")
    if ds not in DATASETS or spec.get("chart") not in EXPLORER_CHARTS:
        raise SQLSafetyError(f"unknown dataset or chart: {ds!r}")
    cols = ctx.cols(ds)
    w, p, _na = ctx.where(ds)
    sql, params = build_aggregate(ds, DATASETS.keys(), cols, spec["measure"], spec["agg"], list(spec["dims"]), w, p,
                                  date_col=DATASETS[ds].get("date_col"), granularity=ctx.gran,
                                  top_n=int(spec.get("top") or 0) or None, order=spec["sort"])
    df = ctx.q(sql, params)
    chosen = list(spec["dims"])
    df = df.rename(columns={f"d{i}": c for i, c in enumerate(chosen)}).rename(columns={"value": spec["measure"]})
    return df, sql, params


def explorer_title(ctx: Ctx, spec: dict) -> str:
    dims = spec["dims"]
    return (f"{spec['agg'].replace('_', ' ')} of {ctx.label(spec['measure']).lower()}"
            + (f" by {', '.join(ctx.label(c).lower() for c in dims)}" if dims else ""))


def explorer_draw(ctx: Ctx, spec: dict, df: pd.DataFrame, ns: str = "") -> None:
    ds, measure, chart, chosen = spec["ds"], spec["measure"], spec["chart"], list(spec["dims"])
    kind = ctx.fmt(measure, ctx.cols(ds)[measure])
    if spec["agg"] in ("count", "count_distinct"):
        kind = "int"
    if df.empty:
        charts.empty()
    elif chart == "table" or not chosen:
        st.dataframe(df, hide_index=True, key=f"{ns}ex_table_{ds}" if ns else None)
    elif chart == "pivot":
        if len(chosen) < 2:
            st.info("A pivot needs 2 dimensions.")
            st.dataframe(df, hide_index=True)
        else:
            pv = df.pivot_table(index=chosen[0], columns=chosen[1], values=measure, aggfunc="sum", fill_value=0)
            st.dataframe(pv, height=min(600, 38 + 35 * len(pv)))
    else:
        x, color = chosen[0], (chosen[1] if len(chosen) > 1 else None)
        plot = df.copy()
        if color and chart not in ("heatmap", "box", "treemap", "scatter"):
            plot, _order = charts.fold_other(plot, color, measure)
        fig = charts.generic(plot, chart, x, measure, color, kind=kind, currency=ctx.cur, title=explorer_title(ctx, spec))
        sel = x if x in ctx.disc["dims"] and chart in ("bar", "stacked") else None
        charts.render(fig, df, f"ex_{ds}", select_dim=sel, disc=ctx.disc if sel else None, ns=ns)

