"""v1.3 F5 What-if: zero sliders = baseline, monotonic effects, clamping, starting month, the Revenue tab."""
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from lib import whatif

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
INP = whatif.Inputs(pd.Timestamp("2026-10-01"), subs=1000.0, churn=0.03, new=50.0, arpu=8.0)


def test_zero_changes_equal_the_baseline_exactly():
    base = whatif.project(INP, 12)
    pd.testing.assert_frame_equal(whatif.project(INP, 12, 0, 0.0, 0), base)
    assert base.iloc[0]["subscribers"] == 1000 and base.iloc[0]["mrr"] == 8000          # month 0 = real data
    assert base.iloc[1]["subscribers"] == pytest.approx(1000 * 0.97 + 50)
    assert base.iloc[1]["mrr"] == pytest.approx((1000 * 0.97 + 50) * 8)
    assert list(base["month"].dt.strftime("%Y-%m"))[:3] == ["2026-10", "2026-11", "2026-12"] and len(base) == 13


@pytest.mark.parametrize("price", [-30, -5, 5, 30])
def test_higher_price_higher_mrr(price):
    base, scen = whatif.project(INP, 6), whatif.project(INP, 6, price_pct=price)
    later = scen["mrr"].iloc[1:] - base["mrr"].iloc[1:]
    assert ((later > 0) if price > 0 else (later < 0)).all()
    pd.testing.assert_series_equal(scen["subscribers"], base["subscribers"])          # price does not move subs


def test_higher_churn_fewer_subscribers_and_more_new_more():
    base = whatif.project(INP, 6)
    assert (whatif.project(INP, 6, churn_pp=2)["subscribers"].iloc[1:] < base["subscribers"].iloc[1:]).all()
    assert (whatif.project(INP, 6, churn_pp=-2)["subscribers"].iloc[1:] > base["subscribers"].iloc[1:]).all()
    assert (whatif.project(INP, 6, new_pct=50)["subscribers"].iloc[1:] > base["subscribers"].iloc[1:]).all()


def test_churn_is_clamped_to_0_and_100_percent():
    low = whatif.Inputs(INP.month, 1000.0, 0.03, 50.0, 8.0)
    assert whatif.project(low, 3, churn_pp=-5)["subscribers"].iloc[1] == pytest.approx(1000 + 50)   # 3% - 5pp -> 0%
    high = whatif.Inputs(INP.month, 1000.0, 0.98, 50.0, 8.0)
    assert whatif.project(high, 3, churn_pp=5)["subscribers"].iloc[1] == pytest.approx(50)          # 98% + 5pp -> 100%
    assert len(whatif.project(INP, 99)) == 13 and len(whatif.project(INP, 0)) == 2                  # horizon 1..12


def test_inputs_from_the_last_complete_month():
    monthly = pd.DataFrame({"b": pd.to_datetime(["2026-08-01", "2026-09-01", "2026-10-01"]),
                            "active": [900.0, 1000.0, 0.0], "mrr": [7200.0, 8000.0, 0.0],
                            "churn_rate": [0.04, 0.03, float("nan")], "new": [40.0, 50.0, 0.0]})
    inp = whatif.inputs_from_series(monthly)                     # October has no base / churn -> September
    assert inp == whatif.Inputs(pd.Timestamp("2026-09-01"), 1000.0, 0.03, 50.0, 8.0)
    assert whatif.inputs_from_series(pd.DataFrame()) is None
    assert whatif.inputs_from_series(monthly.assign(active=0.0)) is None


# ---------------------------------------------------------------- in the app
def _revenue(params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    at.switch_page("views/02_revenue.py")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _table(at):
    return next(d.value for d in at.dataframe if "MRR (scenario)" in d.value.columns)


def test_revenue_tab_defaults_equal_baseline_then_sliders_move_it():
    at = _revenue()
    t = _table(at)
    assert (t["MRR (scenario)"] == t["MRR (baseline)"]).all() and len(t) == 7
    assert any("not real data" in m.value for m in at.markdown)
    fs = json.dumps(at.session_state["fs"], default=str)
    at.slider(key="whatif:price").set_value(10).run()
    at.slider(key="whatif:churn").set_value(5.0).run()
    at.slider(key="whatif:horizon").set_value(12).run()
    assert not at.exception, [e.value for e in at.exception]
    t = _table(at)
    assert len(t) == 13 and (t["MRR (scenario)"].iloc[1:] != t["MRR (baseline)"].iloc[1:]).all()
    assert json.dumps(at.session_state["fs"], default=str) == fs                    # global filters untouched


def test_revenue_tab_without_a_complete_month():
    at = _revenue({"p": "7d", "g": "week", "c": "none"})                              # 7 days: no complete month
    assert any("needs one complete month" in i.value for i in at.info)
