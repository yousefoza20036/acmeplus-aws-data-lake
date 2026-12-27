"""1 · Overview: every headline KPI with delta + sparkline, an insight, trends, what changed, rankings."""
import html

import pandas as pd
import streamlit as st

from lib import catalog, charts, kpis, page, segments, targets, theme, watch
from lib.filters import COMPARES, set_compare

ctx = page.start("Overview", "dashboard", "How is the business doing in the selected period, and what changed?",
                 ["payments_daily", "subscription_events_daily", "active_base_daily", "usage_daily",
                  "usage_active_periods"])

with st.spinner("Adding up the headline KPIs…"):
    cur = kpis.summary(ctx, ctx.range)
    cmp_rng = ctx.cmp_range
    prev = kpis.summary(ctx, cmp_rng) if cmp_rng else None
    ser = kpis.series(ctx)
    helps = kpis.card_help(ctx)
    sentence = kpis.insight(ctx)
if sentence:
    st.markdown(f'<div class="insight">💡 {html.escape(sentence)}</div>', unsafe_allow_html=True)

target_results = targets.evaluate_all(ctx)
watched = watch.evaluate_all(ctx, cur, ser)
fired = [(r, res) for r, res in watched if res["status"] == watch.TRIGGERED]
if watched:
    with st.expander(f"Watch: {len(fired)} triggered", expanded=bool(fired), icon=":material/notifications:"):
        for r, res in watched:
            st.markdown(f"{'🔔' if res['status'] == watch.TRIGGERED else '·'} **{theme.md_escape(r['name'])}** — "
                        f"{theme.md_escape(watch.condition(r, ctx.cur))} — now "
                        f"{theme.md_escape(theme.fmt_value(res['value'], watch.CARD[r['kpi']][1], ctx.cur))} · "
                        f"{theme.md_escape(res['period'])} · {res['status']}")
        st.page_link("views/15_watch_rules.py", label="Edit watch rules", icon=":material/edit:")
grid = st.columns(4)
for i, (key, label, fmt, good, _help) in enumerate(kpis.CARDS):
    v = cur.get(key)
    delta = None
    if prev is not None and v is not None and prev.get(key) not in (None, 0):
        pv = prev[key]
        delta = f"{(v - pv) * 100:+.1f} pp" if fmt == "percent" else f"{(v - pv) / abs(pv):+.1%}"
    spark = (pd.to_numeric(ser[key], errors="coerce").astype("float64").dropna().round(4).tolist()
             if (not ser.empty and key in ser) else None)
    grid[i % 4].metric(label, theme.fmt_value(v, fmt, ctx.cur), delta, delta_color="normal" if good else "inverse",
                       help=helps.get(key), chart_data=spark if spark and len(spark) > 1 else None,
                       chart_type="bar" if key in ("new", "churned", "net_adds") else "area")
    for t, res in target_results:
        if t["kpi"] == key:
            grid[i % 4].markdown(targets.bar_html(t, res, ctx.cur), unsafe_allow_html=True)
    for r, _res in fired:
        if r["kpi"] == key:
            grid[i % 4].caption(f"🔔 Watch: {theme.md_escape(r['name'])}",
                                help=theme.md_escape(watch.describe(r, ctx.gran, ctx.cur)))
cmp_txt = (f"Arrows: vs {COMPARES[ctx.state['compare']].lower()} ({cmp_rng[0]:%d %b} – {cmp_rng[1]:%d %b %Y}); "
           "green = better, red = worse." if cmp_rng else "Pick a comparison in the filter bar to see the arrows.")
theme.source_line(f"{cmp_txt} Sparklines: one point per {ctx.gran}, complete periods only. "
                  "The ? on each card shows the KPI catalog definition."
                  + (" Target bars use each target's own dates (Tools → Targets)." if target_results else ""))
na = ctx.not_applicable("active_base_daily")
if na:
    st.caption(":material/info: MRR and active subscriptions are not split by every filter",
               help="They come from the daily active base, which only knows the plan: not filtered by "
                    + ", ".join(ctx.label(c) for c in na) + ".")

segments.block(ctx, "overview")

t_trend, t_changed, t_rank = st.tabs(["Trends", "What changed", "Rankings"])
with t_trend:
    c1, c2 = st.columns(2)
    with c1:
        catalog.draw(ctx, "revenue_ttv")
    with c2:
        catalog.draw(ctx, "active_subscriptions")

with t_changed:
    if not cmp_rng:
        st.info("Nothing to compare yet: 'What changed' needs a comparison period.", icon=":material/compare_arrows:")
        st.button("Compare with the previous period", on_click=set_compare, args=("previous",), key="btn_cmp_prev",
                  icon=":material/compare_arrows:")
    else:
        m1, m2 = st.columns(2)
        for col, (title, measure, dims, ds, fmt) in zip((m1, m2), (
                ("Revenue (TTV)", "SUM(ttv)", ["country", "plan_name", "method", "business_line", "device"],
                 "payments_daily", "currency"),
                ("New subscribers", "SUM(billable_acquisitions)", ["country", "plan_name", "promo_code", "channel",
                                                                   "device"], "subscription_events_daily", "int"))):
            with col:
                mv = kpis.movers(ctx, measure, dims, ds, ctx.range, cmp_rng)
                if mv.empty or (mv["change"] == 0).all():
                    charts.empty("No change between the two periods for these filters.")
                    continue
                charts.render(charts.movers_chart(mv, kind=fmt, currency=ctx.cur, title=f"{title}: biggest changes"),
                              mv, f"ov_movers_{ds}")
                top = mv.iloc[0]
                theme.source_line(f"Biggest mover: {top['dimension']} {top['value']} "
                                  f"{'up' if top['change'] > 0 else 'down'} "
                                  f"{theme.fmt_value(abs(top['change']), fmt, ctx.cur)}. Green = up, red = down.")

with t_rank:
    r1, r2, r3 = st.columns(3)
    with r1:
        last = ctx.agg("active_base_daily", "plan_name, SUM(active_subscriptions) AS v", group="1",
                       extra_where="CAST(date AS DATE) = (SELECT MAX(CAST(date AS DATE)) FROM \"active_base_daily\")")
        charts.ranked_list(last, "plan_name", "v", kind="int", title="Active subscriptions by plan (latest day)")
    with r2:
        d = ctx.agg("subscription_events_daily", "country, SUM(billable_acquisitions) AS v", group="1")
        charts.ranked_list(d, "country", "v", kind="int", title="New subscribers by country")
    with r3:
        d = ctx.agg("payments_daily", "method, SUM(ttv) AS v", group="1")
        charts.ranked_list(d, "method", "v", kind="currency", currency=ctx.cur, title="Revenue (TTV) by payment method")
    theme.source_line("Bars are relative to the largest value in each list; grey = zero.")
