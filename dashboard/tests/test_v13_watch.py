"""Watch rules (v1.3 + v1.3.1 fixes): operators, latest vs range, the evaluated period, units, the page."""
from pathlib import Path

import datetime as dt
from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from lib import state_store as S
from lib import watch

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGE = "views/15_watch_rules.py"


def _run(page=None, params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _rule(kpi="churn_rate", op=">", threshold=0.05, on="latest", enabled=True, name=None):
    return watch.validate({"id": S.new_id(), "name": name, "kpi": kpi, "op": op, "threshold": threshold, "on": on,
                           "enabled": enabled})


@pytest.mark.parametrize("op, below, equal, above", [
    ("<", True, False, False), ("<=", True, True, False), (">", False, False, True), (">=", False, True, True)])
def test_each_operator(op, below, equal, above):
    r = _rule(op=op, threshold=10)
    got = [watch.evaluate(r, None, v)["status"] == watch.TRIGGERED for v in (9, 10, 11)]
    assert got == [below, equal, above]


def test_latest_vs_range():
    latest_rule, range_rule = _rule(on="latest", threshold=0.05), _rule(on="range", threshold=0.05)
    assert watch.evaluate(latest_rule, range_value=0.02, latest=0.07) == {"value": 0.07, "status": watch.TRIGGERED}
    assert watch.evaluate(range_rule, range_value=0.02, latest=0.07) == {"value": 0.02, "status": watch.OK}


def test_disabled_rule_never_triggers():
    assert watch.evaluate(_rule(threshold=0, enabled=False), 5, 5)["status"] == watch.OFF


def test_kpi_unavailable_is_na_not_triggered():
    for v in (None, float("nan"), float("inf")):
        assert watch.evaluate(_rule(op="<", threshold=1), v, v) == {"value": None, "status": watch.NA}


def test_validation_and_defaults():
    assert _rule(op="==") is None and _rule(kpi="nope") is None and _rule(threshold="x") is None
    r = _rule(on="weird", name="  ")
    assert r["on"] == "latest" and r["name"] == "Churn rate" and r["enabled"] is True



def _ctx(gran="week", rng=(dt.date(2026, 6, 28), dt.date(2027, 1, 11))):
    return SimpleNamespace(gran=gran, range=rng)


def _table(at) -> str:
    return " ".join(m.value for m in at.markdown)


# ---------------------------------------------------------------- the evaluated period, units, help
def test_evaluate_all_uses_series_for_latest_and_names_the_period():
    ser = pd.DataFrame({"b": pd.to_datetime(["2026-12-29", "2027-01-05"]), "churn_rate": [0.03, 0.08]})
    res = watch.evaluate_all(_ctx(), {"churn_rate": 0.04}, ser, [_rule(on="latest"), _rule(on="range")])
    assert [x["status"] for _r, x in res] == [watch.TRIGGERED, watch.OK]
    assert res[0][1]["period"] == "Latest week (5–11 Jan 2027)"
    assert res[1][1]["period"] == "Whole selected range (28 Jun 2026 – 11 Jan 2027)"


def test_period_label_follows_the_granularity():
    month = pd.DataFrame({"b": pd.to_datetime(["2026-11-01", "2026-12-01"]), "active": [10.0, 12.0]})
    assert watch.latest_period(month, "active", "month") == (12.0, "Latest month (1–31 Dec 2026)")
    day = pd.DataFrame({"b": pd.to_datetime(["2026-12-01"]), "active": [3.0]})
    assert watch.latest_period(day, "active", "day") == (3.0, "Latest day (1 Dec 2026)")
    q = pd.DataFrame({"b": pd.to_datetime(["2026-10-01"]), "active": [3.0]})
    assert watch.latest_period(q, "active", "quarter")[1] == "Latest quarter (1 Oct – 31 Dec 2026)"
    gap = pd.DataFrame({"b": pd.to_datetime(["2026-11-01", "2026-12-01"]), "arpu": [2.0, float("nan")]})
    assert watch.latest_period(gap, "arpu", "month") == (2.0, "Latest month (1–30 Nov 2026)")   # last value
    assert watch.latest_period(pd.DataFrame(), "arpu", "week") == (None, "Latest week")
    assert [watch.on_label(o, "month") for o in watch.ON] == ["Latest month", "Whole selected range"]


def test_condition_is_formatted_by_unit_never_scientific():
    assert watch.condition(_rule(kpi="revenue", op="<", threshold=1e7)) == "Revenue (TTV) < $10.0M"
    assert watch.condition(_rule(kpi="churn_rate", threshold=0.05)) == "Churn rate > 5.0%"
    assert watch.condition(_rule(kpi="active", op=">=", threshold=264_000)) == "Active subscriptions >= 264k"
    assert watch.describe(_rule(kpi="revenue", threshold=1e7), "month") == "Revenue (TTV) > $10.0M (latest month)"
    assert "e+" not in watch.describe(_rule(kpi="dau", threshold=1e15))


def test_default_operator_per_kpi_and_help_text():
    assert watch.default_op("revenue") == "<" and watch.default_op("churn_rate") == ">"
    assert watch.default_op("churned") == ">"
    assert "BELOW" in watch.OP_HELP and "ABOVE" in watch.OP_HELP


# ---------------------------------------------------------------- in the app
def test_overview_badge_and_list(state_dir):
    S.save("watch_rules", [_rule(kpi="revenue", op=">", threshold=0, on="range", name="Any revenue **bold**"),
                           _rule(kpi="revenue", op="<", threshold=0, on="range", name="Negative revenue"),
                           _rule(kpi="active", op=">", threshold=0, enabled=False, name="Off rule")])
    at = _run()
    assert any(e.label == "Watch: 1 triggered" for e in at.expander)
    badges = [c.value for c in at.caption if c.value.startswith("🔔 Watch:")]
    assert badges == [r"🔔 Watch: Any revenue \*\*bold\*\*"]                # markdown shown as typed
    assert r"Whole selected range \(" in _table(at)                         # which dates were checked


def test_no_rules_no_watch_list(state_dir):
    at = _run()
    assert not any(e.label.startswith("Watch:") for e in at.expander)


def test_na_rule_under_filters_no_crash(state_dir):
    S.save("watch_rules", [_rule(kpi="revenue", op="<", threshold=100, on="range", name="Low revenue")])
    countries = "|".join(_run().session_state["_ctx"].disc["dims"]["country"])
    at = _run(PAGE, {"p": "all", "g": "week", "c": "none", "d.country": countries, "x.country": "1"})
    assert f"{watch.NA}" in [m.value for m in at.markdown]


def test_period_on_page_changes_with_granularity(state_dir):
    S.save("watch_rules", [_rule(kpi="active", op=">", threshold=0, on="latest", name="Base")])
    week = _table(_run(PAGE, {"p": "all", "g": "week", "c": "none"}))
    month = _table(_run(PAGE, {"p": "all", "g": "month", "c": "none"}))
    assert r"Latest week \(" in week and r"Latest month \(" in month and "Latest week" not in month


def test_kpi_switch_resets_operator_and_unit(state_dir):
    at = _run(PAGE)
    at.selectbox(key="rule:kpi").set_value("churn_rate").run()
    assert at.selectbox(key="rule:new:churn_rate:op").value == ">"
    assert at.number_input(key="rule:new:churn_rate:threshold").label == "Threshold (%)"
    at.selectbox(key="rule:kpi").set_value("revenue").run()
    assert at.selectbox(key="rule:new:revenue:op").value == "<"
    assert at.number_input(key="rule:new:revenue:threshold").label == "Threshold ($)"
    assert at.number_input(key="rule:new:revenue:threshold").value is None
    assert any("BELOW" in c.value for c in at.caption)
    assert [o for o in at.radio(key="rule:new:on").options] == ["Latest week", "Whole selected range"]


def test_add_edit_disable_delete_on_page(state_dir):
    at = _run(PAGE)
    at.selectbox(key="rule:kpi").set_value("churn_rate").run()
    at.text_input(key="rule:new:name").input("Churn alarm")
    at.number_input(key="rule:new:churn_rate:threshold").set_value(5.0)            # typed as 5 (%)
    at.button(key="rule:new:save").click().run()
    assert not at.exception, [e.value for e in at.exception]
    rules = watch.load()
    assert len(rules) == 1 and rules[0]["name"] == "Churn alarm" and rules[0]["op"] == ">"
    assert rules[0]["threshold"] == pytest.approx(0.05)
    assert r"Churn rate \> 5\.0%" in _table(at) and "e+" not in _table(at)
    assert at.text_input(key="rule:new:name").value == ""                            # empty form for the next one
    rid = rules[0]["id"]
    at.button(key=f"rule:{rid}:edit").click().run()
    assert at.number_input(key=f"rule:{rid}:churn_rate:threshold").value == pytest.approx(5)
    at.toggle(key=f"rule:{rid}:enabled").set_value(False)
    at.button(key=f"rule:{rid}:save").click().run()
    assert watch.load()[0]["enabled"] is False and watch.load()[0]["threshold"] == pytest.approx(0.05)
    assert watch.OFF in [m.value for m in at.markdown]
    at.button(key=f"rule:{rid}:delete").click().run()
    assert not at.exception and watch.load() == []
    assert any("No watch rules yet" in i.value for i in at.info)
