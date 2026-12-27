"""9 · Data quality: latest run, trend per check / dimension, flagged rows, data-health counts. Read this first."""
import pandas as pd
import streamlit as st

from lib import charts, localtime, page, theme

ctx = page.start("Data quality", "verified", "Can the numbers be trusted? Read this before acting on any other page.",
                 ["dq_results"])
DS = "dq_results"
ICON = {"PASS": "✅ PASS", "ACCEPTED": "☑️ ACCEPTED", "FAIL": "❌ FAIL", "ERROR": "⚠️ ERROR"}

w, p, _ = ctx.where(DS)
res = ctx.q(f'SELECT * FROM "{DS}"{w}', p)
st.caption(":material/info: Only the date range applies on this page",
           help="DQ tables have no country, plan, … so the other filters are greyed out here.")
if res.empty:
    charts.empty("No DQ results in the selected date range. Try Date range → All.")
    st.stop()

last_run = res.sort_values("executed_at").iloc[-1]["pipeline_run_id"]
latest = res[res["pipeline_run_id"] == last_run].copy()
fails = latest[latest["status"].isin(["FAIL", "ERROR"])]
crit = fails[fails["severity"] == "CRITICAL"]
cols = st.columns(4)
cols[0].metric("Checks in the latest run", f"{len(latest)}")
cols[1].metric("Passed", f"{int(latest['status'].isin(['PASS', 'ACCEPTED']).sum())}")
cols[2].metric("Failed (all)", f"{len(fails)}")
cols[3].metric("Failed CRITICAL", f"{len(crit)}")
run_at = localtime.fmt(pd.Timestamp(latest["executed_at"].max()), date=True)
theme.source_line(f"Latest run {last_run} at {run_at}. Expected on this data: refund_of_failed_payment "
                  "(a known generator bug) and payment_unknown_plan.")

tab_latest, tab_trend, tab_flagged, tab_health = st.tabs(["Latest run", "Trend", "Flagged rows", "Data health"])

with tab_latest:
    order = {"FAIL": 0, "ERROR": 0, "ACCEPTED": 1, "PASS": 2}
    latest["rank"] = (latest["status"].map(order).fillna(3) * 10
                      + latest["severity"].map({"CRITICAL": 0, "WARNING": 1}).fillna(2))
    view = latest.sort_values(["rank", "check_id"])[["status", "severity", "dimension", "check_id", "check_name",
                                                      "result_value", "threshold", "table_name", "sample"]]
    view["status"] = view["status"].map(lambda s: ICON.get(s, s))
    st.markdown("**Every check, worst first**")
    st.dataframe(view, hide_index=True, height=min(560, 38 + 35 * len(view)))

with tab_trend:
    c1, c2 = st.columns(2)
    with c1:
        t = res.assign(failed=res["status"].isin(["FAIL", "ERROR"]).astype(int)) \
            .groupby(["date", "dimension"], as_index=False)["failed"].sum()
        t, ordr = charts.fold_other(t, "dimension", "failed")
        fig = charts.bars(t, "date", "failed", "dimension", kind="int", order=ordr,
                          title="Failed checks per day by dimension")
        charts.render(fig, t, "dq_trend")
    with c2:
        ids = sorted(res["check_id"].unique())
        pick = st.selectbox("Check", ids, key="dq_check",
                            index=ids.index("refund_of_failed_payment") if "refund_of_failed_payment" in ids else 0)
        one = res[res["check_id"] == pick].sort_values("executed_at")
        fig = charts.line(one.assign(b=one["date"]), "b", "result_value", kind="int",
                          title=f"Rows found by {pick} per run", anomalies=ctx.state["anomalies"])
        charts.render(fig, one[["date", "pipeline_run_id", "status", "result_value"]], "dq_check_trend", target=True)
    grid = res.assign(failed=res["status"].isin(["FAIL", "ERROR"]).astype(int),
                      day=pd.to_datetime(res["date"]).dt.strftime("%m-%d"))
    grid = grid.groupby(["check_id", "day"], as_index=False)["failed"].max()
    pal = theme.palette()
    fig = charts.heatmap(grid, "day", "check_id", "failed", kind="int", text=False,
                         title="Check × day (red = failed, light = passed)", y_order=sorted(grid["check_id"].unique()),
                         height=520, scale=[[0, pal["band"]], [1, pal["down"]]])
    charts.render(fig, grid, "dq_grid")

with tab_flagged:
    f1, f2 = st.columns(2)
    with f1:
        fp = ctx.q('SELECT * FROM "dq_flagged_payments" ORDER BY last_seen_at DESC')
        st.markdown(f"**Payments** · {len(fp):,} rows")
        if not fp.empty:
            st.dataframe(fp.groupby("dq_flag_reason", as_index=False).size().rename(columns={"size": "rows"}),
                         hide_index=True)
            with st.expander("Rows"):
                st.dataframe(fp, hide_index=True)
                st.download_button("Download CSV", fp.to_csv(index=False).encode(), "dq_flagged_payments.csv",
                                   on_click="ignore", key="dl_fp")
    with f2:
        fe = ctx.q('SELECT * FROM "dq_flagged_subscription_events" ORDER BY last_seen_at DESC')
        st.markdown(f"**Subscription events** · {len(fe):,} rows")
        if not fe.empty:
            st.dataframe(fe.groupby("dq_flag_reason", as_index=False).size().rename(columns={"size": "rows"}),
                         hide_index=True)
            with st.expander("Rows"):
                st.dataframe(fe, hide_index=True)
                st.download_button("Download CSV", fe.to_csv(index=False).encode(),
                                   "dq_flagged_subscription_events.csv", on_click="ignore", key="dl_fe")
    theme.source_line("To see every page without these rows: filter bar → Data quality → "
                      "'Exclude rows flagged by DQ checks'.")

with tab_health:
    st.markdown("**How much data sits behind the KPIs (kpi_data_quality)**")
    dq = ctx.q('SELECT check_name, value FROM "kpi_data_quality"')
    st.dataframe(dq, hide_index=True)
