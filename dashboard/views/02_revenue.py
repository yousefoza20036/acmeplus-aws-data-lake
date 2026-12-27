"""2 · Revenue: MRR trend, breakdown by any dimension, revenue mix, money waterfall, margin heatmap, check."""
import pandas as pd
import streamlit as st

from lib import catalog, charts, kpis, page, segments, theme, whatif

ctx = page.start("Revenue", "payments", "Where does the money come from, and how much does the platform keep?",
                 ["payments_daily", "active_base_daily"])
DS = "payments_daily"
MEASURES = {"ttv": "Revenue (TTV)", "platform_keeps": "Net revenue (platform keeps)", "gross_revenue": "Gross revenue",
            "platform_revenue": "Platform revenue", "revenue_at_risk": "Revenue at risk (failed charges)"}

tot = ctx.agg(DS, "SUM(end_user_price) eup, SUM(refunds) refunds, SUM(ttv) ttv, SUM(vat_amount) vat, "
                  "SUM(partner_payout) partner, SUM(merchant_payout) merchant, SUM(platform_keeps) keeps, "
                  "SUM(processing_fees) fees, SUM(revenue_at_risk) risk, SUM(successful_transactions) ok")
t = tot.iloc[0].fillna(0) if not tot.empty else pd.Series(dtype=float)
cols = st.columns(6)
for c, (label, v, kind) in zip(cols, [
        ("Revenue (TTV)", t.get("ttv"), "currency"), ("Net revenue", t.get("keeps"), "currency"),
        ("Keep share", (t.get("keeps") / t.get("ttv")) if t.get("ttv") else None, "percent"),
        ("Refunds", abs(t.get("refunds", 0)), "currency"), ("Revenue at risk", t.get("risk"), "currency"),
        ("ARPT", (t.get("ttv") / t.get("ok")) if t.get("ok") else None, "currency")]):
    c.metric(label, theme.fmt_value(v, kind, ctx.cur))
segments.block(ctx, "revenue")

tab_trend, tab_break, tab_chain, tab_check, tab_whatif = st.tabs(["Trend", "Breakdown", "Money chain", "Check",
                                                                  "What-if"])

with tab_trend:
    c1, c2 = st.columns(2)
    with c1:
        catalog.draw(ctx, "mrr")
    with c2:
        catalog.draw(ctx, "rev_mrr_plan")
    theme.source_line("MRR = active subscriptions × monthly price (yearly price ÷ 12), same formula as kpi_mrr_month_end.")
    w, p, _ = ctx.where(DS)
    daily = ctx.q(f'SELECT CAST(date AS DATE) d, SUM(ttv) y FROM "{DS}"{w} GROUP BY 1 ORDER BY 1', p)
    fig = charts.calendar(daily, "d", "y", kind="currency", currency=ctx.cur, title="Revenue (TTV) per day: calendar")
    charts.render(fig, daily.rename(columns={"d": "date", "y": "revenue_ttv"}), "rev_calendar")
    theme.source_line("Each cell is one day (weekdays down, weeks across); darker = more revenue.")

with tab_break:
    dims = [c for c in ("business_line", "plan_name", "billing_cycle", "country", "device", "method", "partner_type",
                        "status", "currency") if c in ctx.disc["dims"]]
    b1, b2 = st.columns(2)
    dim = b1.selectbox("Break down by", dims, format_func=ctx.label, key="rev_dim")
    measure = b2.selectbox("Measure", list(MEASURES), format_func=MEASURES.get, key="rev_measure")
    df = kpis.trend(ctx, DS, f'SUM("{measure}")', by=dim)
    df, order = charts.fold_other(df, dim, "y")
    fig = charts.bars(df, "b", "y", dim, kind="currency", currency=ctx.cur, order=order, select_dim=dim,
                      title=f"{MEASURES[measure]} by {ctx.label(dim).lower()}")
    charts.render(fig, df.rename(columns={"b": ctx.gran, "y": measure}), "rev_breakdown", select_dim=dim, disc=ctx.disc)
    theme.source_line("Click a bar segment to cross-filter every page on that value. Top 4 shown, the rest is 'Other'.")
    mix = ctx.agg(DS, "business_line, plan_name, SUM(ttv) AS ttv", group="1, 2")
    fig = charts.treemap(mix, ["business_line", "plan_name"], "ttv", currency=ctx.cur,
                         title="Revenue mix: business line → plan")
    charts.render(fig, mix, "rev_treemap")

with tab_chain:
    w1, w2 = st.columns(2)
    with w1:
        steps = [("End user price", t.get("eup", 0), "absolute"), ("Refunds", t.get("refunds", 0), "relative"),
                 ("TTV", 0, "total"), ("VAT", -t.get("vat", 0), "relative"),
                 ("Partner share", -t.get("partner", 0), "relative"), ("Merchant share", -t.get("merchant", 0), "relative"),
                 ("Net revenue", 0, "total")]
        fig = charts.waterfall(steps, currency=ctx.cur, title="End user price → net revenue")
        wf = pd.DataFrame([(s[0], s[1]) for s in steps if s[2] != "total"] +
                          [("TTV", t.get("ttv", 0)), ("Net revenue", t.get("keeps", 0))], columns=["step", "amount"])
        charts.render(fig, wf if t.get("eup") else pd.DataFrame(), "rev_waterfall")
        theme.source_line("VAT is divided out by country, then the payment partner's and the merchant's shares are "
                          "taken.")
    with w2:
        df = ctx.agg(DS, "plan_name, method, SUM(platform_keeps) / NULLIF(SUM(ttv), 0) AS keep_share, SUM(ttv) AS ttv",
                     group="1, 2", extra_where="plan_name <> 'Unknown plan'")
        fig = charts.heatmap(df, "method", "plan_name", "keep_share", kind="percent",
                             title="Keep share: plan × payment method")
        charts.render(fig, df, "rev_margin")
        theme.source_line("Keep share = net revenue ÷ TTV. Carrier billing (40% partner share) and partner-services "
                          "plans (70% merchant share) keep the least.")

with tab_check:
    st.markdown("**Dashboard vs the official KPI view (kpi_revenue_monthly)**")
    a = ctx.q('SELECT year(date) AS year, month(date) AS month, SUM(ttv) AS dashboard_ttv FROM "payments_daily" GROUP BY 1, 2')
    b = ctx.q('SELECT year, month, ttv_reported AS kpi_view_ttv FROM "kpi_revenue_monthly"')
    if a.empty or b.empty:
        charts.empty("Not enough data to compare.")
    else:
        m = a.merge(b, on=["year", "month"], how="outer").sort_values(["year", "month"])
        m["difference"] = (m["dashboard_ttv"] - m["kpi_view_ttv"]).round(2)
        st.dataframe(m, hide_index=True)
        st.caption("Ignores the filters on purpose: without filters both must match (difference 0). The dashboard's "
                   "own queries keep the extra dimensions so the filters can work.")

with tab_whatif:
    st.markdown("**Scenario — not real data.** Move the sliders to see how MRR and subscribers could develop.")
    s1, s2, s3, s4 = st.columns(4)
    price = s1.slider("Price change (%)", *whatif.PRICE, 0, key="whatif:price")
    churn_pp = s2.slider("Churn change (pp / month)", *whatif.CHURN_PP, 0.0, step=0.1, key="whatif:churn")
    new_pct = s3.slider("New subscribers change (%)", *whatif.NEW, 0, key="whatif:new")
    horizon = s4.slider("Horizon (months)", *whatif.HORIZON, 6, key="whatif:horizon")
    inp = whatif.inputs(ctx)
    if inp is None:
        charts.empty("The what-if needs one complete month with subscribers, MRR, churn and new subscribers: "
                     "widen the date range (Date range → All) or remove a filter.")
    else:
        st.info(f"Starts from {inp.month:%B %Y}, the last complete month of the range: "
                f"{theme.fmt_value(inp.subs, 'int')} subscribers, churn {theme.fmt_value(inp.churn, 'percent')} per "
                f"month, {theme.fmt_value(inp.new, 'int')} new per month, ARPU "
                f"{theme.fmt_value(inp.arpu, 'currency', ctx.cur)} per month.\n\n{whatif.FORMULA}",
                icon=":material/function:")
        base = whatif.project(inp, horizon)
        scen = whatif.project(inp, horizon, price, churn_pp, new_pct)
        both = pd.concat([base.assign(series="Baseline"), scen.assign(series="Scenario")], ignore_index=True)
        w1, w2 = st.columns(2)
        for col, (y, kind, title) in zip((w1, w2), (("mrr", "currency", "MRR: baseline vs scenario (not real data)"),
                                                    ("subscribers", "int", "Subscribers: baseline vs scenario "
                                                                           "(not real data)"))):
            with col:
                fig = charts.line(both, "month", y, "series", kind=kind, currency=ctx.cur, title=title,
                                  order=["Baseline", "Scenario"])
                charts.render(fig, both, f"whatif_{y}")
        table = pd.DataFrame({
            "Month": base["month"].dt.strftime("%b %Y"),
            "Subscribers (baseline)": base["subscribers"].map(lambda v: theme.fmt_value(v, "int")),
            "Subscribers (scenario)": scen["subscribers"].map(lambda v: theme.fmt_value(v, "int")),
            "MRR (baseline)": base["mrr"].map(lambda v: theme.fmt_value(v, "currency", ctx.cur)),
            "MRR (scenario)": scen["mrr"].map(lambda v: theme.fmt_value(v, "currency", ctx.cur)),
            "MRR difference": (scen["mrr"] - base["mrr"]).map(lambda v: theme.fmt_value(v, "currency", ctx.cur))})
        st.dataframe(table, hide_index=True, key="whatif:table")
        theme.source_line("Scenario — not real data. Month 0 is the real starting month; nothing here is saved and "
                          "the other pages are not affected.")
