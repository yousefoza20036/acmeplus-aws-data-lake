"""11 · Explorer: any measure × aggregation × up to 2 dimensions × chart type, top N, sort, CSV / Excel."""
import streamlit as st

from lib import board, catalog, charts, page, theme
from lib.schema import DATASETS
from lib.sql import AGGS, SQLSafetyError

ctx = page.start("Explorer", "query_stats", "Build your own chart: any measure, any split, any chart type.",
                 [n for n, s in DATASETS.items() if s["kind"] == "fact"])
CHARTS = catalog.EXPLORER_CHARTS
SORTS = {"value_desc": "Value, high → low", "value_asc": "Value, low → high", "dim_asc": "Dimension A → Z",
         "dim_desc": "Dimension Z → A"}

names = [n for n in DATASETS if any(ctx.settings.role(c, t) == "measure" for c, t in ctx.cols(n).items())]
r1 = st.columns([2, 2, 1])
ds = r1[0].selectbox("Data", names, format_func=lambda n: f"{DATASETS[n]['label']} ({n})", key="ex_ds")
cols = ctx.cols(ds)
measures = [c for c, t in cols.items() if ctx.settings.role(c, t) == "measure" and t in ("int", "float")]
dims = [c for c, t in cols.items() if ctx.settings.role(c, t) == "dimension" and c not in ("year", "month", "date_key")]
measure = r1[1].selectbox("Measure", measures, format_func=ctx.label, key=f"ex_m_{ds}")
default_agg = ctx.settings.agg(measure)
agg_list = sorted(AGGS)
agg = r1[2].selectbox("Aggregation", agg_list, index=agg_list.index(default_agg) if default_agg in agg_list else 0,
                      key=f"ex_a_{ds}_{measure}")

r2 = st.columns([2, 2, 1, 1, 2])
date_col = DATASETS[ds].get("date_col")
default_d1 = [date_col] if date_col in dims else dims[:1]
d1 = r2[0].selectbox("Dimension 1", ["(none)"] + dims, index=1 + dims.index(default_d1[0]) if default_d1 else 0,
                     format_func=lambda c: c if c == "(none)" else ctx.label(c), key=f"ex_d1_{ds}")
d2 = r2[1].selectbox("Dimension 2 (colour / columns)", ["(none)"] + [d for d in dims if d != d1],
                     format_func=lambda c: c if c == "(none)" else ctx.label(c), key=f"ex_d2_{ds}")
chart = r2[2].selectbox("Chart", CHARTS, key="ex_chart")
top = r2[3].number_input("Top N (0 = all)", min_value=0, max_value=1000, value=0, step=1, key="ex_top")
order = r2[4].selectbox("Sort", list(SORTS), format_func=SORTS.get, key="ex_sort")

chosen = [d for d in (d1, d2) if d != "(none)"]
spec = {"ds": ds, "measure": measure, "agg": agg, "dims": chosen, "chart": chart, "top": int(top), "sort": order}
try:
    df, sql, params = catalog.explorer_query(ctx, spec)
except SQLSafetyError as e:
    st.error(f"Not allowed: {e}")
    st.stop()
ctx.na_icon(ds)
catalog.explorer_draw(ctx, spec, df)
if not df.empty:
    board.pin_button("explorer", "explorer", catalog.explorer_title(ctx, spec).capitalize(), spec=spec)

st.caption(f"{len(df):,} rows · granularity for dates: {ctx.gran} (filter bar). Ratios (rates, shares) are averaged "
           "here; the business pages rebuild them from their parts instead.")
d1c, d2c, _ = st.columns([1, 1, 4])
d1c.download_button("Download CSV", df.to_csv(index=False).encode("utf-8"), f"explorer_{ds}.csv", "text/csv",
                    key="ex_csv", on_click="ignore")
d2c.download_button("Download Excel", charts.to_excel(df), f"explorer_{ds}.xlsx",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="ex_xlsx", on_click="ignore")
with st.expander("SQL (DuckDB, values are bound parameters)"):
    st.code(sql, language="sql")
    st.caption(f"Parameters: {params}")
theme.source_line("Source: local Parquet copy of the Athena data (or demo data), queried with DuckDB.")
