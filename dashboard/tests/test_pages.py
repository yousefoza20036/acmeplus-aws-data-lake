"""Every page runs headless in demo mode without an exception; filters from the URL and widgets work."""
import datetime as dt
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib.filters import compare_range, preset_range, state_to_params

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py"))


def _run(page=None, params=None):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in (params or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    return at


def test_all_pages_exist():
    assert len(PAGES) == 14           # 11 business / trust pages + 3 tools (Notes removed in v1.3.1)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_exception(page):
    at = _run(page)
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def test_demo_badge_and_classification_shown():
    at = _run()                     # default page (AppTest drops app.py's header elements after switch_page)
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "DEMO DATA" in text and "Internal" in text


URL = {"p": "all", "g": "month", "c": "previous", "d.country": "EG|SA", "x.country": "1",
       "d.status": "SUCCESS|NOT_A_VALUE", "dq": "flagged,unknown_plan", "xf": "method:card", "an": "1",
       "d.evil": "x'; DROP TABLE t; --", "r.hour_utc": "6~18"}


def test_url_filters_are_read_and_checked():
    at = _run(params=URL)
    assert not at.exception, [e.value for e in at.exception]
    ss = at.session_state
    fs = ss["fs"]                                                   # the one filter store
    assert fs["dims"]["country"] == {"values": ["EG", "SA"], "mode": "exclude"}
    assert fs["dims"]["status"]["values"] == ["SUCCESS"]            # unknown value from the URL is dropped
    assert "evil" not in fs["dims"]                                 # unknown column from the URL is ignored
    assert fs["cross"] == [{"col": "method", "value": "card"}]
    assert fs["dq"]["flagged"] is True and fs["dq"]["test"] is False and fs["ranges"]["hour_utc"] == (6, 18)
    # the widgets show the store
    assert ss["w_dim_country"] == ["EG", "SA"] and ss["w_mode_country"] == "Exclude"
    assert ss["w_dq_flagged"] is True and ss["w_rng_hour_utc"] == (6, 18)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_with_url_filters_and_comparison(page):
    at = _run(page, URL)
    assert not at.exception, [e.value for e in at.exception]


def _metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


def test_filter_widgets_change_the_numbers():
    """Real widget interaction in the filter bar (it is drawn by the page, so AppTest sees it after reruns)."""
    at = _run()
    everything = _metric(at, "Revenue (TTV)")
    at.multiselect(key="w_dim_country").select("EG").run()
    assert not at.exception, [e.value for e in at.exception]
    only_eg = _metric(at, "Revenue (TTV)")
    assert at.session_state["fs"]["dims"]["country"]["values"] == ["EG"]
    at.radio(key="w_mode_country").set_value("Exclude").run()
    assert not at.exception, [e.value for e in at.exception]
    without_eg = _metric(at, "Revenue (TTV)")
    assert at.session_state["fs"]["dims"]["country"]["mode"] == "exclude"
    assert len({everything, only_eg, without_eg}) == 3


def test_presets_and_comparison_ranges():
    lo, hi = dt.date(2025, 1, 1), dt.date(2026, 5, 20)
    assert preset_range("7d", lo, hi) == (dt.date(2026, 5, 14), hi)
    assert preset_range("mtd", lo, hi) == (dt.date(2026, 5, 1), hi)
    assert preset_range("qtd", lo, hi) == (dt.date(2026, 4, 1), hi)
    assert preset_range("ytd", lo, hi) == (dt.date(2026, 1, 1), hi)
    assert preset_range("all", lo, hi) == (lo, hi)
    assert preset_range("custom", lo, hi, (dt.date(2024, 1, 1), dt.date(2026, 2, 1))) == (lo, dt.date(2026, 2, 1))
    assert compare_range(dt.date(2026, 5, 1), dt.date(2026, 5, 10), "previous") == (dt.date(2026, 4, 21), dt.date(2026, 4, 30))
    assert compare_range(dt.date(2024, 2, 29), dt.date(2024, 3, 5), "yoy") == (dt.date(2023, 2, 28), dt.date(2023, 3, 5))
    assert compare_range(dt.date(2026, 5, 1), dt.date(2026, 5, 10), "none") is None


def test_state_to_params_round_trip_keys():
    st = {"preset": "custom", "date_from": dt.date(2026, 1, 1), "date_to": dt.date(2026, 2, 1), "granularity": "month",
          "compare": "yoy", "dims": {"country": {"values": ["EG", "SA"], "mode": "exclude"}},
          "ranges": {"hour_utc": (6, 18)}, "dq": {"flagged": True, "unknown_plan": False, "inferred_plan": False,
                                                  "test": False}, "anomalies": True,
          "cross": [{"col": "method", "value": "card"}]}
    p = state_to_params(st)
    assert p == {"p": "custom", "g": "month", "c": "yoy", "from": "2026-01-01", "to": "2026-02-01",
                 "d.country": "EG|SA", "x.country": "1", "r.hour_utc": "6~18", "dq": "flagged", "an": "1",
                 "xf": "method:card"}
