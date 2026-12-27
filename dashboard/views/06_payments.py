"""6 · Payments: volume, success / failure by method / currency / status, refunds, time of day."""
import pandas as pd
import streamlit as st

from lib import catalog, charts, page, segments, theme
from lib.catalog import SR

ctx = page.start("Payments", "credit_card", "How many charges go through, where do they fail, and when?",
                 ["payments_daily", "payments_hourly"])
DS = "payments_daily"

tot = ctx.agg(DS, "SUM(transactions) n, SUM(successful_transactions) ok, SUM(failed_transactions) fail, "
                  "SUM(refund_transactions) ref, SUM(refunds) ref_amt, SUM(revenue_at_risk) risk, SUM(processing_fees) fees")
t = tot.iloc[0].fillna(0) if not tot.empty else pd.Series(dtype=float)
rate = t.get("ok") / (t.get("ok") + t.get("fail")) if (t.get("ok", 0) + t.get("fail", 0)) else None
cols = st.columns(6)
for c, (label, v, kind) in zip(cols, [
        ("Transactions", t.get("n"), "int"), ("Success rate", rate, "percent"), ("Failed", t.get("fail"), "int"),
        ("Refunds", t.get("ref"), "int"), ("Revenue at risk", t.get("risk"), "currency"),
        ("Processing fees", t.get("fees"), "currency")]):
    c.metric(label, theme.fmt_value(v, kind, ctx.cur))
segments.block(ctx, "payments")

tab_vol, tab_fail, tab_time = st.tabs(["Volume", "Success & failure", "Timing"])

with tab_vol:
    c1, c2 = st.columns(2)
    with c1:
        catalog.draw(ctx, "pay_volume")
    with c2:
        catalog.draw(ctx, "pay_refunds")
        if t.get("ok"):
            theme.source_line(f"Refund rate {theme.fmt_value(t.get('ref') / t.get('ok'), 'percent')} of successful "
                              f"charges, {theme.fmt_value(abs(t.get('ref_amt', 0)), 'currency', ctx.cur)} returned.")
    w, p, _ = ctx.where(DS)
    daily = ctx.q(f'SELECT CAST(date AS DATE) d, SUM(transactions) y FROM "{DS}"{w} GROUP BY 1 ORDER BY 1', p)
    fig = charts.calendar(daily, "d", "y", kind="int", title="Transactions per day: calendar")
    charts.render(fig, daily.rename(columns={"d": "date", "y": "transactions"}), "pay_calendar")

with tab_fail:
    catalog.draw(ctx, "success_rate")
    dims = [c for c in ("method", "country", "currency", "plan_name", "device", "partner_type", "business_line")
            if c in ctx.disc["dims"]]
    dim = st.selectbox("Compare success rate by", dims, format_func=ctx.label, key="pay_dim")
    c3, c4 = st.columns(2)
    with c3:
        df = ctx.agg(DS, f'CAST("{dim}" AS VARCHAR) AS "{dim}", SUM(successful_transactions) ok, '
                         f'SUM(failed_transactions) fail, {SR} AS success_rate', group="1", order="success_rate")
        fig = charts.bars(df, dim, "success_rate", kind="percent", horizontal=True, select_dim=dim,
                          title=f"Success rate by {ctx.label(dim).lower()}", height=320, labels=True)
        charts.render(fig, df, "pay_rate_dim", select_dim=dim, disc=ctx.disc)
    with c4:
        catalog.draw(ctx, "pay_rate_method")

with tab_time:
    metric = st.radio("Heatmap shows", ["Transactions", "Success rate"], horizontal=True, key="pay_heat")
    z = "transactions" if metric == "Transactions" else "success_rate"
    df = ctx.agg("payments_hourly", "day_of_week, hour_utc, SUM(transactions) transactions, "
                 f"{SR} success_rate", group="1, 2")
    fig = charts.heatmap(df, "hour_utc", "day_of_week", z, kind="int" if z == "transactions" else "percent",
                         title="Time of day (UTC): weekday × hour", y_order=charts.WEEKDAYS,
                         x_order=list(range(24)), text=False, height=360)
    charts.render(fig, df, "pay_time")
    ctx.na_icon("payments_hourly")
