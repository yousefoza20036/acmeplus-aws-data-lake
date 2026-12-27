"""10 · KPI catalog: every KPI from kpi_dictionary, with a link to the page that charts it."""

import streamlit as st

from lib import page, theme

ctx = page.start("KPI catalog", "menu_book", "What does each KPI mean, how is it computed, and where is it charted?")

# which page shows the KPIs of each view
VIEW_PAGE = {
    "kpi_revenue_monthly": ("views/02_revenue.py", "Revenue"),
    "kpi_revenue_breakdown_monthly": ("views/02_revenue.py", "Revenue"),
    "kpi_margin_by_plan_method": ("views/02_revenue.py", "Revenue"),
    "kpi_mrr_month_end": ("views/02_revenue.py", "Revenue"),
    "kpi_subscriptions_daily": ("views/03_subscribers.py", "Subscribers"),
    "kpi_subscriptions_monthly": ("views/03_subscribers.py", "Subscribers"),
    "kpi_plan_changes_monthly": ("views/03_subscribers.py", "Subscribers"),
    "kpi_cohort_retention": ("views/04_retention.py", "Retention"),
    "kpi_dormant_subscribers": ("views/05_engagement.py", "Engagement"),
    "kpi_engagement_daily": ("views/05_engagement.py", "Engagement"),
    "kpi_engagement_monthly": ("views/05_engagement.py", "Engagement"),
    "kpi_payments_time": ("views/06_payments.py", "Payments"),
    "kpi_customer_value": ("views/07_promotions_value.py", "Promotions & value"),
    "kpi_promo_performance": ("views/07_promotions_value.py", "Promotions & value"),
    "kpi_app_version_daily": ("views/08_app_versions.py", "App versions"),
    "kpi_data_quality": ("views/09_data_quality.py", "Data quality"),
}


def page_for(views: str):
    for v in [x.strip() for x in str(views).split(",")]:
        if v in VIEW_PAGE:
            return VIEW_PAGE[v]
    return ("views/11_explorer.py", "Explorer")


d = ctx.q('SELECT * FROM "kpi_dictionary"')
if d.empty:
    st.info("kpi_dictionary is empty.")
    st.stop()
d["page"] = d["view_name"].map(lambda v: page_for(v)[1])

c1, c2, c3 = st.columns([2, 1, 1])
text = c1.text_input("Search", placeholder="e.g. churn, ARPU, MRR", key="cat_search")
groups = c2.multiselect("Group", sorted(d["kpi_group"].unique()), key="cat_group", placeholder="All")
types = c3.multiselect("Type", sorted(d["kpi_type"].unique()), key="cat_type", placeholder="All")
view = d
if text:
    t = text.lower()
    view = view[view.apply(lambda r: t in " ".join(str(x).lower() for x in r.values), axis=1)]
if groups:
    view = view[view["kpi_group"].isin(groups)]
if types:
    view = view[view["kpi_type"].isin(types)]
theme.section("Dictionary", f"{len(view)} of {len(d)} KPIs")
st.dataframe(view[["kpi_group", "kpi_name", "definition", "formula", "kpi_type", "view_name", "page"]],
             hide_index=True, height=min(640, 38 + 35 * len(view)))
theme.source_line("Types: flow = sum it · snapshot = value at the end · ratio = rebuild from parts · "
                  "distinct = recount. Source: kpi_dictionary view.")

theme.section("Open the chart", "Jump to the page that shows a KPI")
pick = st.selectbox("KPI", view["kpi_name"].tolist() or d["kpi_name"].tolist(), key="cat_pick")
row = d[d["kpi_name"] == pick].iloc[0]
st.markdown(f"**{row['kpi_name']}** · {row['definition']}  \nFormula: `{row['formula']}` · type **{row['kpi_type']}** · "
            f"view `{row['view_name']}`")
path, title = page_for(row["view_name"])
st.page_link(path, label=f"Open {title}", icon=":material/arrow_forward:")
