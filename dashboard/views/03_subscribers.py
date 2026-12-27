"""3 · Subscribers: active base, new vs churned, net adds, churn reasons, funnel, channels, plan-change Sankey."""
import pandas as pd
import streamlit as st

from lib import catalog, charts, kpis, page, segments, theme

ctx = page.start("Subscribers", "group", "Is the subscriber base growing, who joins, who leaves and why?",
                 ["subscription_events_daily", "active_base_daily", "plan_changes_monthly"])
DS = "subscription_events_daily"

s = kpis.summary(ctx, ctx.range)
tot = ctx.agg(DS, "SUM(acquisitions_attempted) att, SUM(billable_acquisitions) new, SUM(never_activated) na, "
                  "SUM(churn) churn, SUM(voluntary_churn) vol, SUM(involuntary_churn) invol, SUM(upgrades) up, "
                  "SUM(downgrades) down, SUM(renewals_due) rdue, SUM(renewals_paid) rpaid")
t = tot.iloc[0].fillna(0) if not tot.empty else pd.Series(dtype=float)
cols = st.columns(6)
for c, (label, v, kind) in zip(cols, [
        ("Active (end)", s.get("active"), "int"), ("New", t.get("new"), "int"), ("Churned", t.get("churn"), "int"),
        ("Net adds", s.get("net_adds"), "int"), ("Churn rate", s.get("churn_rate"), "percent"),
        ("Renewal success", t.get("rpaid") / t.get("rdue") if t.get("rdue") else None, "percent")]):
    c.metric(label, theme.fmt_value(v, kind, ctx.cur))
segments.block(ctx, "subscribers")

tab_growth, tab_churn, tab_acq = st.tabs(["Growth", "Churn", "Acquisition & plan moves"])

with tab_growth:
    c1, c2 = st.columns(2)
    with c1:
        catalog.draw(ctx, "sub_base")
    with c2:
        catalog.draw(ctx, "sub_flows")
    catalog.draw(ctx, "net_adds")

with tab_churn:
    c3, c4 = st.columns(2)
    with c3:
        catalog.draw(ctx, "sub_reasons")
        theme.source_line(f"In this period {int(t.get('vol', 0)):,} cancels were voluntary and "
                          f"{int(t.get('invol', 0)):,} involuntary (renewal payment failed).")
    with c4:
        catalog.draw(ctx, "sub_instant")

with tab_acq:
    f1, f2 = st.columns(2)
    with f1:
        fun = pd.DataFrame({"step": ["Attempted", "Billable (first payment OK)", "Never activated"],
                            "subscriptions": [t.get("att", 0), t.get("new", 0), t.get("na", 0)]})
        fig = charts.bars(fun, "step", "subscriptions", kind="int", horizontal=True, title="Acquisition funnel",
                          height=260, labels=True)
        charts.render(fig, fun if t.get("att") else pd.DataFrame(), "sub_funnel")
        df = ctx.agg(DS, "channel, SUM(billable_acquisitions) AS new", group="1", order="2 DESC",
                     extra_where="event_type = 'subscribe'")
        fig = charts.bars(df, "channel", "new", kind="int", title="New subscribers by channel", select_dim="channel",
                          height=260, labels=True)
        charts.render(fig, df, "sub_channel", select_dim="channel", disc=ctx.disc)
    with f2:
        pc = ctx.agg("plan_changes_monthly", "from_plan, to_plan, event_type, SUM(changes) AS changes, "
                                             "SUM(mrr_delta) AS mrr_delta", group="1, 2, 3", order="4 DESC")
        fig = charts.sankey(pc, "from_plan", "to_plan", "changes", title="Plan changes (green = upgrade, red = downgrade)",
                            height=560)
        charts.render(fig, pc, "sub_sankey")
        ctx.na_icon("plan_changes_monthly")
        if not pc.empty:
            theme.source_line(f"{int(pd.to_numeric(pc['changes']).sum()):,} plan changes, net MRR change "
                              f"{theme.fmt_value(pd.to_numeric(pc['mrr_delta']).sum(), 'currency', ctx.cur)} per month "
                              "(by monthly value, not by label). Monthly data: the date filter works per whole month.")
