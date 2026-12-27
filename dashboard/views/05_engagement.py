"""5 · Engagement: DAU / WAU / MAU, stickiness, engaged share, watch hours, usage distribution, weekday heatmap,
dormant subscribers."""
import pandas as pd
import streamlit as st

from lib import catalog, charts, kpis, page, theme

ctx = page.start("Engagement", "play_circle", "Do subscribers actually use the app, how much, and when?",
                 ["usage_daily", "usage_active_periods", "usage_buckets", "active_base_daily"])
WEEKDAYS = charts.WEEKDAYS

s = kpis.summary(ctx, ctx.range)
u = ctx.agg("usage_daily", "SUM(watch_hours) wh, SUM(dau) user_days, SUM(plays) plays, SUM(events) events")
t = u.iloc[0].fillna(0) if not u.empty else pd.Series(dtype=float)
cols = st.columns(5)
for c, (label, v, kind) in zip(cols, [
        ("DAU (avg)", s.get("dau"), "int"), ("DAU / MAU", s.get("stickiness"), "percent"),
        ("Watch hours", t.get("wh"), "float"),
        ("Hours per active user-day", t.get("wh") / t.get("user_days") if t.get("user_days") else None, "float"),
        ("Play share of events", t.get("plays") / t.get("events") if t.get("events") else None, "percent")]):
    c.metric(label, theme.fmt_value(v, kind, ctx.cur))

tab_users, tab_usage, tab_dormant = st.tabs(["Active users", "Usage", "Dormant"])

with tab_users:
    c1, c2 = st.columns(2)
    with c1:
        catalog.draw(ctx, "eng_dau_mau")
    with c2:
        catalog.draw(ctx, "eng_stickiness")
    c3, c4 = st.columns(2)
    with c3:
        catalog.draw(ctx, "eng_engaged")
    with c4:
        catalog.draw(ctx, "hours_per_user_day")
    catalog.draw(ctx, "dau_total")

with tab_usage:
    c5, c6 = st.columns(2)
    with c5:
        order = ["0-1 h", "1-5 h", "5-10 h", "10-20 h", "20-50 h", "50+ h"]
        df = ctx.agg("usage_buckets", "CAST(date AS DATE) b, watch_bucket, SUM(users) y", group="1, 2", order="1")
        fig = charts.bars(df, "b", "y", "watch_bucket", kind="int", title="Users per month by watch hours (100%)",
                          order=[o for o in order if o in set(df.get("watch_bucket", []))], percent=True,
                          select_dim="watch_bucket")
        charts.render(fig, df.rename(columns={"b": "month", "y": "users"}), "eng_buckets", select_dim="watch_bucket",
                      disc=ctx.disc)
    with c6:
        w, p, _ = ctx.where("usage_daily")
        daily = ctx.q(f'SELECT CAST(date AS DATE) d, SUM(dau) dau FROM "usage_daily"{w} GROUP BY 1 ORDER BY 1', p)
        fig = charts.calendar(daily, "d", "dau", kind="int", title="Active users: weekday × week")
        charts.render(fig, daily.rename(columns={"d": "date"}), "eng_weekday")
        theme.source_line("Hour of day is not available for usage in the KPI / gold layers (only in silver), so this "
                          "shows weekday × week. Payments have hours: see the Payments page.")

with tab_dormant:
    k = ctx.q('SELECT * FROM "kpi_dormant_subscribers" ORDER BY dormant_share DESC')
    fig = charts.bars(k, "plan_name", "dormant_share", kind="percent", horizontal=True,
                      title="Dormant share by plan (latest day)", height=300, labels=True)
    charts.render(fig, k, "eng_dormant")
    if not k.empty:
        theme.source_line(f"{int(pd.to_numeric(k['dormant_subscribers']).sum()):,} of "
                          f"{int(pd.to_numeric(k['active_subscribers']).sum()):,} active subscribers have not used the "
                          "app in 7 days. From kpi_dormant_subscribers: a current snapshot, filters do not apply.")
