"""4 · Retention: cohort heatmap, retention curves (% or counts), 30/60-day view."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from lib import charts, page, theme

ctx = page.start("Retention", "grid_on", "Of the people who started paying in a month, how many are still subscribed?",
                 ["cohort_retention"])
DS = "cohort_retention"

mode = st.radio("Show", ["% retained", "Subscribers retained"], horizontal=True, key="ret_mode")
df = ctx.agg(DS, "cohort_month, months_since, SUM(cohort_size) AS cohort_size, SUM(eligible) AS eligible, "
                 "SUM(retained) AS retained", group="1, 2", order="1, 2")
ctx.na_icon(DS)
if df.empty:
    charts.empty()
    st.stop()
size = df[df["months_since"] == 0].set_index("cohort_month")["eligible"]
df["size"] = df["cohort_month"].map(size)
# a cell is shown once at least half of the cohort has had time to reach that period (else a few early
# sign-ups would show e.g. 100% and look like a jump)
df = df[(df["eligible"] > 0) & (df["eligible"] >= 0.5 * df["size"])].drop(columns="size").copy()
df["retention"] = pd.to_numeric(df["retained"]) / pd.to_numeric(df["eligible"])
df["cohort"] = pd.to_datetime(df["cohort_month"]).dt.strftime("%Y-%m")
y = "retention" if mode.startswith("%") else "retained"

tab_cohorts, tab_curves, tab_kpi = st.tabs(["Cohorts", "Curves", "30 / 60 days"])
with tab_cohorts:
    fig = charts.heatmap(df, "months_since", "cohort", y, kind="percent" if y == "retention" else "int",
                         title="Cohort retention (rows = first paid month, columns = 30-day periods)",
                         x_order=sorted(df["months_since"].unique()), height=420)
    charts.render(fig, df.drop(columns=["cohort"]), "ret_heatmap")
    theme.source_line("A cell is shown once at least half of the cohort has reached that period (retention is counted "
                      "only over subscribers old enough, as in kpi_cohort_retention). Country and plan (first plan) "
                      "filters apply; the date range selects cohort months.")

with tab_curves:
    cohorts = sorted(df["cohort"].unique())
    recent = [c for c in cohorts if df[(df["cohort"] == c)]["months_since"].max() >= 2][-4:]
    allc = df.groupby("months_since", as_index=False)[["eligible", "retained"]].sum()
    allc["retention"] = pd.to_numeric(allc["retained"]) / pd.to_numeric(allc["eligible"])
    allc["cohort"] = "All cohorts"
    curves = pd.concat([allc, df[df["cohort"].isin(recent)]], ignore_index=True)
    pal = theme.palette()
    colors = theme.series_colors(["All cohorts"] + recent)
    fig = go.Figure()
    for name in ["All cohorts"] + recent:
        part = curves[curves["cohort"] == name].sort_values("months_since")
        fig.add_trace(go.Scatter(x=part["months_since"], y=pd.to_numeric(part[y]).astype(float), name=name,
                                 mode="lines+markers",
                                 line=dict(color=colors[name], width=3 if name == "All cohorts" else 2),
                                 marker=dict(size=8, line=dict(color=pal["bg"], width=2))))
    fig.update_xaxes(title_text="30-day periods since first payment", dtick=1)
    fig.update_yaxes(**theme.axis_format("percent" if y == "retention" else "int"))
    charts.render(theme.style(fig.update_layout(title_text="Retention curves (4 most recent cohorts + all)")),
                  curves, "ret_curves")

with tab_kpi:
    k = ctx.agg("kpi_cohort_retention", "*", order="cohort_month")
    if not k.empty:
        k["retention_30d"] = pd.to_numeric(k["retained_30d"]) / pd.to_numeric(k["eligible_30d"]).where(k["eligible_30d"] > 0)
        k["retention_60d"] = pd.to_numeric(k["retained_60d"]) / pd.to_numeric(k["eligible_60d"]).where(k["eligible_60d"] > 0)
    st.dataframe(k, hide_index=True, column_config={
        "retention_30d": st.column_config.NumberColumn(format="percent"),
        "retention_60d": st.column_config.NumberColumn(format="percent")})
    st.caption(":material/info: From kpi_cohort_retention",
               help="This KPI view has no country / plan columns: only the date range applies.")
