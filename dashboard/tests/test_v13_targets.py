"""v1.3.1 Targets: named targets with their own dates, sum / level / rate actuals, progress text, status, the page."""
import datetime as dt
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import state_store as S
from lib import kpi_units, targets, theme

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGE = "views/14_targets.py"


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


def _t(kpi="revenue", value=1000, name=None, d0="2026-07-01", d1="2026-07-31", direction=None, tid=None):
    return targets.validate({"id": tid or S.new_id(), "name": name or f"{kpi} target", "kpi": kpi, "value": value,
                             "from": d0, "to": d1, "direction": direction})


def _target_lines(at) -> list[str]:
    return [m.value for m in at.markdown if '<div class="target-line"' in m.value]


def _texts(at) -> str:
    return " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                    + [str(e.value) for e in at.error] + [str(e.value) for e in at.success])


# ---------------------------------------------------------------- how Actual is computed, per KPI
def test_method_per_kpi_and_its_grey_line():
    assert {k for k in targets.CARD if targets.method(k) == "sum"} == {"revenue", "net_revenue", "new", "churned",
                                                                      "net_adds"}
    assert {k for k in targets.CARD if targets.method(k) == "level"} == {"active", "mrr"}
    for k in ("churn_rate", "success_rate", "arpu", "dau", "stickiness"):
        assert targets.method(k) == "rate"
    assert "total of Revenue (TTV)" in targets.method_text("revenue")
    assert "last day with data" in targets.method_text("active")
    assert "whole From – To range" in targets.method_text("churn_rate")


def test_direction_defaults_lower_only_for_churn():
    assert {k for k in targets.CARD if targets.default_direction(k) == "lower"} == {"churned", "churn_rate"}
    assert _t("churn_rate", 0.05)["direction"] == "lower" and _t("revenue")["direction"] == "higher"
    assert _t("revenue", direction="lower")["direction"] == "lower"                       # editable


def test_percent_is_typed_as_percent():
    assert kpi_units.to_stored("churn_rate", 5) == pytest.approx(0.05)
    assert kpi_units.to_typed("churn_rate", 0.05) == pytest.approx(5)
    assert kpi_units.to_stored("revenue", 5) == 5 and kpi_units.to_stored("revenue", None) is None
    assert kpi_units.unit_label("churn_rate") == "%" and kpi_units.unit_label("revenue", "USD") == "$"


def test_validation():
    assert _t(value=0) is None and _t(value=-5) is None and _t("no_such_kpi") is None
    assert _t(value="abc") is None and _t(value=float("inf")) is None
    assert _t(d0="2026-08-01", d1="2026-07-01") is None and _t(d0="not a date") is None
    assert targets.validate({"id": "a1", "name": "  ", "kpi": "revenue", "value": 1, "from": "2026-07-01",
                             "to": "2026-07-01"}) is None                                 # name required
    assert len(_t(name="x" * 80)["name"]) == 60
    assert set(_t()) == {"id", "name", "kpi", "value", "from", "to", "direction"}         # no "kind" any more


def test_current_month_default():
    assert targets.current_month(dt.date(2026, 2, 10)) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert targets.current_month(dt.date(2026, 12, 31)) == (dt.date(2026, 12, 1), dt.date(2026, 12, 31))


# ---------------------------------------------------------------- several targets, names
def test_two_targets_on_the_same_kpi_coexist(state_dir):
    assert targets.save_target({"name": "Revenue July", "kpi": "revenue", "value": 100, "from": "2026-07-01",
                                "to": "2026-07-31"}) is None
    assert targets.save_target({"name": "Revenue Q3", "kpi": "revenue", "value": 300, "from": "2026-07-01",
                                "to": "2026-09-30"}) is None
    items = targets.load()
    assert [t["name"] for t in items] == ["Revenue July", "Revenue Q3"] and {t["kpi"] for t in items} == {"revenue"}


def test_same_name_is_refused_never_overwritten(state_dir):
    targets.save_target({"name": "Main", "kpi": "revenue", "value": 100, "from": "2026-07-01", "to": "2026-07-31"})
    err = targets.save_target({"name": " main ", "kpi": "active", "value": 5, "from": "2026-07-01",
                               "to": "2026-07-31"})
    assert err and "already exists" in err and "another name" in err
    assert [(t["name"], t["kpi"], t["value"]) for t in targets.load()] == [("Main", "revenue", 100)]
    tid = targets.load()[0]["id"]                                       # editing a target may keep its own name
    assert targets.save_target({"id": tid, "name": "Main", "kpi": "revenue", "value": 200, "from": "2026-07-01",
                                "to": "2026-07-31"}) is None
    assert targets.load()[0]["value"] == 200


def test_save_errors_are_plain_words(state_dir):
    base = {"name": "A", "kpi": "revenue", "value": 1, "from": "2026-07-01", "to": "2026-07-31"}
    assert "name" in targets.save_target({**base, "name": ""})
    assert "above 0" in targets.save_target({**base, "value": 0})
    assert "on or before" in targets.save_target({**base, "from": "2026-08-01"})
    assert targets.load() == []


def test_old_targets_are_converted_once_with_a_warning(state_dir):
    S.save("targets", [{"kpi": "revenue", "value": 5000, "kind": "sum_per_month", "direction": "higher"},
                       {"kpi": "churn_rate", "value": 0.05, "kind": "level", "direction": "lower"}])
    items = targets.load()
    d0, d1 = targets.current_month()
    assert [(t["name"], t["kpi"], t["value"], t["from"], t["to"]) for t in items] == [
        ("Revenue (TTV)", "revenue", 5000, d0.isoformat(), d1.isoformat()),
        ("Churn rate", "churn_rate", 0.05, d0.isoformat(), d1.isoformat())]
    assert "converted" in S.last_warning("targets")
    raw = json.loads(S.path("targets").read_text(encoding="utf-8"))["items"]
    assert all("kind" not in x and x["id"] for x in raw)                            # saved in the new design


# ---------------------------------------------------------------- progress text, status, bar
@pytest.mark.parametrize("actual, value, direction, text", [
    (820, 1000, "higher", "82% of target"),
    (3, 1000, "higher", "<1% of target"),
    (0, 1000, "higher", "0% of target"),
    (1000, 1000, "higher", "100% of target"),
    (9990, 1000, "higher", "999% of target"),
    (12500, 1000, "higher", "×12.5 target"),
    (250_000, 1000, "higher", "×250 target"),
    (0.04, 0.05, "lower", "20% under target"),
    (0.0575, 0.05, "lower", "15% over target"),
    (None, 1000, "higher", theme.NA),
])
def test_progress_text(actual, value, direction, text):
    assert targets.progress_text(actual, value, direction) == text


def test_status_achieved_missed_in_progress_not_started():
    t = _t("revenue", 1000, d0="2026-07-01", d1="2026-07-31")
    after = dt.date(2026, 9, 1)
    assert targets.evaluate(t, 1200, after)["status"] == targets.ACHIEVED
    assert targets.evaluate(t, 800, after)["status"] == targets.MISSED
    assert targets.evaluate(t, None, after)["status"] == theme.NA
    r = targets.evaluate(t, 400, dt.date(2026, 7, 10))                    # To date after the latest data
    assert r["status"] == targets.IN_PROGRESS and (r["elapsed"], r["days"]) == (10, 31)
    assert targets.status_text(r) == "In progress · 10 of 31 days elapsed"
    r = targets.evaluate(t, 400, dt.date(2026, 6, 20))                    # starts after the latest data
    assert r["status"] == targets.NOT_STARTED and r["elapsed"] == 0 and r["actual"] is None
    low = _t("churn_rate", 0.05)
    assert targets.evaluate(low, 0.04, after)["status"] == targets.ACHIEVED
    assert targets.evaluate(low, 0.06, after)["status"] == targets.MISSED


def test_bar_is_capped_and_escaped():
    t = _t("revenue", 1000, name="<b>Big</b>")
    assert targets.evaluate(t, 3000, dt.date(2027, 1, 1))["fill"] == 100
    assert targets.evaluate(t, -50, dt.date(2027, 1, 1))["fill"] == 0
    html = targets.bar_html(t, targets.evaluate(t, 3000, dt.date(2027, 1, 1)), "USD")
    assert "width:100.0%" in html and "&lt;b&gt;Big&lt;/b&gt;" in html
    assert "n/a" in targets.bar_html(t, targets.evaluate(t, None, dt.date(2027, 1, 1)), "USD")


def test_formats_by_unit_never_scientific():
    for v, kind, want in [(3_000_000, "currency", "$3.0M"), (264_000, "int", "264k"), (0.05, "percent", "5.0%"),
                          (1e7, "currency", "$10.0M"), (1e12, "int", None)]:
        out = theme.fmt_value(v, kind, "USD")
        assert "e+" not in out and (want is None or out == want), out
    assert "e+" not in targets.progress_text(1e9, 1, "higher")


# ---------------------------------------------------------------- actuals on the demo data
def _ctx(params=None):
    return _run(params=params or {"p": "all", "g": "week", "c": "none"}).session_state["_ctx"]


def _one(ctx, sql, ds, rng):
    w, p, _ = ctx.where(ds, date_range=rng)
    return float(ctx.q(sql.format(w=w), list(p) * sql.count("{w}")).iloc[0, 0])


def test_sum_level_rate_actuals_on_demo_data(state_dir):
    ctx = _ctx()
    rng = (dt.date(2026, 7, 1), dt.date(2026, 7, 31))
    items = [_t("revenue", 1, "Sum"), _t("active", 1, "Level"), _t("churn_rate", 0.05, "Rate")]
    got = {t["name"]: r["actual"] for t, r in targets.evaluate_all(ctx, items)}
    revenue = _one(ctx, 'SELECT SUM(ttv) FROM "payments_daily"{w}', "payments_daily", rng)
    last_day = _one(ctx, 'SELECT SUM(active_subscriptions) FROM "active_base_daily"{w} AND CAST(date AS DATE) = '
                         '(SELECT MAX(CAST(date AS DATE)) FROM "active_base_daily"{w})', "active_base_daily", rng)
    first_day = _one(ctx, 'SELECT SUM(active_subscriptions) FROM "active_base_daily"{w} AND CAST(date AS DATE) = '
                          '(SELECT MIN(CAST(date AS DATE)) FROM "active_base_daily"{w})', "active_base_daily", rng)
    churned = _one(ctx, 'SELECT SUM(churn) FROM "subscription_events_daily"{w}', "subscription_events_daily", rng)
    new = _one(ctx, 'SELECT SUM(billable_acquisitions) FROM "subscription_events_daily"{w}',
               "subscription_events_daily", rng)
    assert got["Sum"] == pytest.approx(revenue) and revenue > 0                        # the TOTAL in the range
    assert got["Level"] == pytest.approx(last_day) and last_day > 0                    # the LAST day with data
    assert got["Rate"] == pytest.approx(churned / (first_day + new))                    # over the WHOLE range


def test_target_uses_its_own_dates_not_the_global_range(state_dir):
    items = [_t("revenue", 1, "July", d0="2026-07-01", d1="2026-07-31"),
             _t("revenue", 1, "August", d0="2026-08-01", d1="2026-08-31")]
    a = {t["name"]: r["actual"] for t, r in targets.evaluate_all(_ctx({"p": "all", "g": "week", "c": "none"}), items)}
    b = {t["name"]: r["actual"] for t, r in targets.evaluate_all(
        _ctx({"p": "custom", "from": "2026-10-01", "to": "2026-10-15", "g": "month", "c": "none"}), items)}
    assert a == b and a["July"] != a["August"] and a["July"] > 0


def test_dimension_filters_still_apply(state_dir):
    items = [_t("revenue", 1, "July")]
    ctx = _ctx()
    country = ctx.disc["dims"]["country"][0]
    one = targets.evaluate_all(_ctx({"p": "all", "g": "week", "c": "none", "d.country": country}), items)[0][1]
    every = targets.evaluate_all(ctx, items)[0][1]
    assert 0 < one["actual"] < every["actual"]


def test_in_progress_on_demo_data(state_dir):
    ctx = _ctx()
    latest = targets.latest_data_day(ctx)
    t = _t("revenue", 1, "Open", d0=(latest - dt.timedelta(days=4)).isoformat(),
           d1=(latest + dt.timedelta(days=25)).isoformat())
    r = targets.evaluate_all(ctx, [t])[0][1]
    assert r["status"] == targets.IN_PROGRESS and targets.status_text(r) == "In progress · 5 of 30 days elapsed"


# ---------------------------------------------------------------- the page and the Overview card
def test_add_two_targets_same_kpi_on_page_then_cards_show_both(state_dir):
    at = _run(PAGE)
    assert at.selectbox(key="target:kpi").value == "mrr"
    at.selectbox(key="target:kpi").set_value("revenue").run()
    assert "total of Revenue (TTV)" in _texts(at)                       # the grey "how Actual is computed" line
    assert at.number_input(key="target:new:revenue:value").label == "Target ($)"
    for name, value in (("Rev A", 1000.0), ("Rev B", 2000.0)):
        at.text_input(key="target:new:name").input(name)
        at.number_input(key="target:new:revenue:value").set_value(value)
        at.date_input(key="target:new:from").set_value(dt.date(2026, 7, 1))
        at.date_input(key="target:new:to").set_value(dt.date(2026, 7, 31))
        at.button(key="target:new:save").click().run()
        _ok(at)
    assert [(t["name"], t["value"]) for t in targets.load()] == [("Rev A", 1000), ("Rev B", 2000)]
    assert "Rev A" in _texts(at) and "Rev B" in _texts(at) and "e+" not in _texts(at)
    at.text_input(key="target:new:name").input("rev a")                  # same name -> asked to rename
    at.number_input(key="target:new:revenue:value").set_value(5.0)
    at.button(key="target:new:save").click().run()
    assert any("already exists" in e.value for e in at.error) and len(targets.load()) == 2
    at.switch_page("views/01_overview.py")
    at.run()
    lines = _target_lines(at)
    assert len(lines) == 2 and "Rev A" in lines[0] and "Rev B" in lines[1]


def test_kpi_switch_sets_unit_and_direction(state_dir):
    at = _run(PAGE)
    at.selectbox(key="target:kpi").set_value("churn_rate").run()
    assert at.number_input(key="target:new:churn_rate:value").label == "Target (%)"
    assert at.radio(key="target:new:churn_rate:direction").value == "lower"
    at.text_input(key="target:new:name").input("Churn")
    at.number_input(key="target:new:churn_rate:value").set_value(5.0)      # typed as 5 (%)
    at.button(key="target:new:save").click().run()
    _ok(at)
    assert targets.load()[0]["value"] == pytest.approx(0.05)
    at.selectbox(key="target:kpi").set_value("revenue").run()
    assert at.radio(key="target:new:revenue:direction").value == "higher"


def test_edit_and_delete_each_row(state_dir):
    a, b = _t("revenue", 1000, "A"), _t("active", 10, "B")
    S.save("targets", [a, b])
    at = _run(PAGE)
    at.button(key=f"target:{b['id']}:edit").click().run()
    _ok(at)
    assert at.selectbox(key="target:kpi").value == "active"
    assert at.text_input(key=f"target:{b['id']}:name").value == "B"
    assert at.number_input(key=f"target:{b['id']}:active:value").value == 10
    at.text_input(key=f"target:{b['id']}:name").input("B renamed")
    at.button(key=f"target:{b['id']}:save").click().run()
    _ok(at)
    assert [t["name"] for t in targets.load()] == ["A", "B renamed"]
    at.button(key=f"target:{a['id']}:delete").click().run()
    _ok(at)
    assert [t["name"] for t in targets.load()] == ["B renamed"]


def test_card_shows_na_when_kpi_missing_under_filters(state_dir):
    S.save("targets", [_t("revenue", 1000, "Rev", d0="2026-07-01", d1="2026-07-31")])
    countries = "|".join(_ctx().disc["dims"]["country"])
    at = _run(params={"p": "all", "g": "week", "c": "none", "d.country": countries, "x.country": "1"})
    lines = _target_lines(at)
    assert len(lines) == 1 and theme.NA in lines[0]                     # no payments left -> n/a, no crash


def test_empty_state(state_dir):
    at = _run(PAGE)
    assert any("No targets yet" in i.value for i in at.info)
