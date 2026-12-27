"""7 · Promotions & customer value: promo performance, ARPU / ARPPU, CLV, lifetime, payment size."""
import streamlit as st

from lib import catalog, charts, page, theme

ctx = page.start("Promotions & value", "sell", "Do promo codes bring subscribers who pay and stay, and what is a "
                 "customer worth?", ["subscription_events_daily", "kpi_revenue_monthly"])
DS = "subscription_events_daily"

theme.section("Promotions", "Do promo codes bring paying subscribers who stay?")
df = ctx.agg(DS, "promo_code, SUM(acquisitions_attempted) AS attempted, SUM(billable_acquisitions) AS billable",
             group="1", order="2 DESC", extra_where="event_type = 'subscribe'")
if not df.empty:
    df["billable_rate"] = df["billable"] / df["attempted"].where(df["attempted"] > 0)
    k = ctx.q('SELECT promo_code, churned_share AS churned_share_all_time FROM "kpi_promo_performance"')
    df = df.merge(k, on="promo_code", how="left")
c1, c2 = st.columns(2)
with c1:
    fig = charts.bars(df, "promo_code", "billable_rate", kind="percent", horizontal=True, select_dim="promo_code",
                      title="Billable rate by promo code", height=300)
    charts.render(fig, df, "promo_rate", select_dim="promo_code", disc=ctx.disc)
    theme.source_line("NONE = no code; N/A = before promo codes existed. Later churn comes from kpi_promo_performance "
                      "(all time, filters do not apply).")
with c2:
    catalog.draw(ctx, "promo_trend")

theme.section("Customer value", "What a customer is worth")
catalog.draw(ctx, "value_arpu")

cv = ctx.q('SELECT * FROM "kpi_customer_value"')
if cv.empty:
    charts.empty()
else:
    r = cv.iloc[0]
    cols = st.columns(4)
    for i, (label, v, kind) in enumerate([
            ("CLV estimate", r["clv_estimate"], "currency"), ("Lifetime (days, avg)", r["lifetime_days_avg"], "float"),
            ("ARPU per month", r["arpu_month"], "currency"), ("Churn rate per month", r["churn_rate_month"], "percent"),
            ("Paying users", r["paying_users"], "int"), ("Payments per paying user", r["payments_per_paying_user"], "float"),
            ("Average / median payment", None, "text"), ("Users with 2+ failed payments", r["users_with_2plus_failures"], "int")]):
        if label.startswith("Average"):
            cols[i % 4].metric(label, f"{theme.fmt_value(r['avg_payment'], 'currency', ctx.cur)} / "
                                      f"{theme.fmt_value(r['median_payment'], 'currency', ctx.cur)}")
        else:
            cols[i % 4].metric(label, theme.fmt_value(v, kind, ctx.cur))
    theme.source_line("CLV = monthly ARPU ÷ monthly churn rate (an estimate: read it as a range). "
                      "From kpi_customer_value, all data: filters do not apply.")
