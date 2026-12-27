"""v1.3 F2 Segment A vs B: deltas, empty segment, unique keys (G2), global filters untouched (G3)."""
import copy
import dataclasses
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import kpis, segments, theme

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = {"overview": "views/01_overview.py", "revenue": "views/02_revenue.py",
         "subscribers": "views/03_subscribers.py", "payments": "views/06_payments.py"}


def _run(page=None, params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    _ok(at)
    return at


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]


def _url(at) -> dict:
    return {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in dict(at.query_params).items()}


def _seg_on(at):
    at.toggle(key="seg:on").set_value(True).run()
    _ok(at)


def _table(at):
    return next(d.value for d in at.dataframe if "KPI" in d.value.columns)


# ---------------------------------------------------------------- pure delta maths (G6)
def test_delta_rows_maths_and_safety():
    meta = {"revenue": ("Revenue", "currency"), "churn_rate": ("Churn rate", "percent"), "new": ("New", "int"),
            "dau": ("DAU", "int")}
    a = {"revenue": 150.0, "churn_rate": 0.05, "new": 10, "dau": None}
    b = {"revenue": 100.0, "churn_rate": 0.04, "new": 0, "dau": 5}
    t = segments.delta_rows(a, b, meta).set_index("KPI")
    assert t.loc["Revenue", "A − B"] == "+$50.00" and t.loc["Revenue", "% vs B"] == "+50.0%"
    assert t.loc["Churn rate", "A − B"] == "+1.0 pp" and t.loc["Churn rate", "% vs B"] == theme.NA
    assert t.loc["New", "% vs B"] == theme.NA                              # B = 0: no division
    assert t.loc["DAU", "A"] == theme.fmt_value(None) and t.loc["DAU", "A − B"] == theme.fmt_value(None)
    assert not t.astype(str).apply(lambda c: c.str.contains("nan|inf", case=False)).any().any()


# ---------------------------------------------------------------- in the app
@pytest.mark.parametrize("page", list(PAGES))
def test_toggle_on_every_segment_page(page):
    at = _run(PAGES[page])
    _seg_on(at)
    assert len(at.dataframe) >= 1 and "KPI" in _table(at).columns
    assert at.text_input(key="seg:A:name").value == "A" and at.text_input(key="seg:B:name").value == "B"


def test_deltas_match_independent_computation():
    at = _run(PAGES["revenue"])
    _seg_on(at)
    at.multiselect(key="seg:A:dim:country").select("EG").run()
    at.multiselect(key="seg:B:dim:country").select("SA").run()
    _ok(at)
    s = at.session_state["seg"]
    assert s["A"]["dims"]["country"]["values"] == ["EG"] and s["B"]["dims"]["country"]["values"] == ["SA"]
    ctx = at.session_state["_ctx"]

    def summary_for(country):                                  # computed here, not through lib/segments
        state = copy.deepcopy(ctx.state)
        state["dims"] = {"country": {"values": [country], "mode": "include"}}
        return kpis.summary(dataclasses.replace(ctx, state=state), ctx.range)
    a, b = summary_for("EG"), summary_for("SA")
    t = _table(at).set_index("KPI")
    assert t.loc["Revenue (TTV)", "A"] == theme.fmt_value(a["revenue"], "currency", ctx.cur)
    assert t.loc["Revenue (TTV)", "B"] == theme.fmt_value(b["revenue"], "currency", ctx.cur)
    assert a["revenue"] != b["revenue"]
    assert t.loc["Revenue (TTV)", "% vs B"] == f"{(a['revenue'] - b['revenue']) / abs(b['revenue']):+.1%}"


def test_renamed_segments_show_in_table():
    at = _run(PAGES["subscribers"])
    _seg_on(at)
    at.text_input(key="seg:A:name").input("Egypt").run()
    at.text_input(key="seg:B:name").input("Saudi").run()
    _ok(at)
    assert {"Egypt", "Saudi", "Egypt − Saudi", "% vs Saudi"} <= set(_table(at).columns)


def test_empty_segment_shows_message_no_crash():
    at = _run(PAGES["payments"])
    _seg_on(at)
    everything = list(at.session_state["_ctx"].disc["dims"]["country"])
    s = at.session_state["seg"]
    s["B"]["dims"] = {"country": {"values": everything, "mode": "exclude"}}     # excludes every country -> no rows
    at.session_state["seg"] = s
    at.run()
    _ok(at)
    assert any("No data for segment B" in i.value for i in at.info)
    t = _table(at).set_index("KPI")
    assert t.loc["Transactions", "B"] in (theme.fmt_value(None), "0")


def test_segment_filters_never_touch_global_filters_or_url():
    params = {"p": "90d", "g": "week", "c": "previous", "d.method": "card"}
    at = _run(PAGES["overview"], params)
    fs, url = json.dumps(at.session_state["fs"], default=str), _url(at)
    _seg_on(at)
    assert at.session_state["seg"]["A"]["dims"] == {"method": {"values": ["card"], "mode": "include"}}  # a copy
    at.multiselect(key="seg:A:dim:country").select("EG").run()
    at.button(key="seg:B:copy").click().run()
    at.text_input(key="seg:A:name").input("x").run()
    _ok(at)
    assert json.dumps(at.session_state["fs"], default=str) == fs and _url(at) == url    # nothing added to the URL


def test_segment_keys_are_unique_with_the_page_charts():
    at = _run(PAGES["overview"])
    n_page = len(at.get("plotly_chart"))
    _seg_on(at)                    # A, B and the page all draw revenue_ttv in one run: a duplicate key would raise
    assert len(at.get("plotly_chart")) == n_page + 4          # 2 charts x 2 segments, all drawn
    split_keys = {s.key for s in at.selectbox if str(s.key).endswith("split_revenue_ttv")}
    assert split_keys == {"split_revenue_ttv", "seg:A:split_revenue_ttv", "seg:B:split_revenue_ttv"}
