"""8 · App versions: adoption over time, users per version, version × device."""
import pandas as pd
import streamlit as st

from lib import catalog, charts, kpis, page, theme

ctx = page.start("App versions", "system_update", "Which app versions are in use, and how fast do people update?",
                 ["app_version_daily"])
DS = "app_version_daily"


vkey = catalog.version_key
df = kpis.trend(ctx, DS, "SUM(events)", by="app_version", partial=True)
versions = sorted(df["app_version"].unique(), key=vkey, reverse=True) if not df.empty else []
theme.section("Adoption", "Which versions people use")
c1, c2 = st.columns([3, 2])
with c1:
    catalog.draw(ctx, "app_share")
with c2:
    last = ctx.agg(DS, "app_version, SUM(users) AS users, SUM(events) AS events, SUM(watch_hours) AS watch_hours",
                   group="1", extra_where=f"CAST(date AS DATE) = (SELECT MAX(CAST(date AS DATE)) FROM \"{DS}\")")
    if not last.empty:
        last["share_of_events"] = last["events"] / last["events"].sum()
        last = last.sort_values("app_version", key=lambda s: s.map(vkey), ascending=False)
    fig = charts.bars(last, "app_version", "users", kind="int", horizontal=True, title="Users per version (latest day)",
                      select_dim="app_version", height=300)
    charts.render(fig, last, "app_latest", select_dim="app_version", disc=ctx.disc)
    if not last.empty and versions:
        oldest = min(last["app_version"], key=vkey)
        share = float(last.loc[last["app_version"] == oldest, "share_of_events"].iloc[0])
        theme.source_line(f"Oldest version still in use: {oldest} with {share:.1%} of the latest day's events.")

theme.section("Devices", "Versions per device")
dv = ctx.agg(DS, "app_version, device, SUM(events) AS events", group="1, 2")
fig = charts.heatmap(dv, "device", "app_version", "events", kind="int", title="Events: app version × device",
                     y_order=versions, height=300)
charts.render(fig, dv, "app_device")
theme.source_line("Device here is the device of the usage event. From agg_usage_app_version_daily (gold).")
ctx.na_icon(DS)
