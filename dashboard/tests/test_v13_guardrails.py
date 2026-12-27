"""v1.3 guardrails across all features:
G1 no AWS (every page renders with Athena / boto3 / sync made to fail), G4 old links still open the same view,
G5 every state file corrupted -> the app opens with a warning, plus one full scenario: every page (old + new) with
filters, Segment A vs B on, 3 pins, 2 targets and 2 watch rules -> zero exceptions (v1.3.1: no notes)."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lib import filters as F
from lib import state_store as S

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py"))
TOOL_PAGES = {"board": "views/12_my_board.py", "targets": "views/14_targets.py",
              "watch_rules": "views/15_watch_rules.py"}
FILTERS = {"p": "all", "g": "month", "c": "previous", "d.country": "EG|SA", "d.method": "card", "an": "1"}


def _ok(at, page=""):
    assert not at.exception, (page, [e.value for e in at.exception])


def _url(at) -> dict:
    return {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in dict(at.query_params).items()}


def _seed_state():
    """3 pins (follow, frozen, Explorer), 2 targets (same KPI, own dates), 2 rules."""
    S.save("board", [
        {"id": "pin1", "chart": "revenue_ttv", "title": "Revenue", "page": "overview", "filters": "follow",
         "settings": {"split": "country", "view": "Stacked"}},
        {"id": "pin2", "chart": "success_rate", "title": "Success, frozen", "page": "payments",
         "filters": {"p": "90d", "g": "week", "c": "none", "d.method": "card"}, "settings": {}},
        {"id": "pin3", "chart": "explorer", "title": "Explorer", "page": "explorer", "filters": "follow",
         "spec": {"ds": "payments_daily", "measure": "ttv", "agg": "sum", "dims": ["country"], "chart": "bar",
                  "top": 0, "sort": "value_desc"}}])
    S.save("targets", [{"id": "t1", "name": "Revenue <b>Q3</b>", "kpi": "revenue", "value": 50000,
                        "from": "2026-07-01", "to": "2026-09-30", "direction": "higher"},
                       {"id": "t2", "name": "Revenue Dec", "kpi": "revenue", "value": 20000,
                        "from": "2026-12-01", "to": "2026-12-31", "direction": "higher"},
                       {"id": "t3", "name": "Churn", "kpi": "churn_rate", "value": 0.05,
                        "from": "2026-06-01", "to": "2026-06-30", "direction": "lower"}])
    S.save("watch_rules", [{"id": "r1", "name": "Churn high", "kpi": "churn_rate", "op": ">", "threshold": 0.01,
                            "on": "latest", "enabled": True},
                           {"id": "r2", "name": "Revenue low", "kpi": "revenue", "op": "<", "threshold": 1,
                            "on": "range", "enabled": True}])


def _segments_on(at):
    at.session_state["seg"] = {"on": True, "names": {"A": "Egypt", "B": "Saudi"},
                               "A": {"dims": {"country": {"values": ["EG"], "mode": "include"}}, "cross": []},
                               "B": {"dims": {"country": {"values": ["SA"], "mode": "include"}}, "cross": []}}


# ---------------------------------------------------------------- G1 + full scenario
@pytest.fixture()
def no_aws(monkeypatch):
    """Every way to reach AWS raises and is recorded. The local profile check (boto3 reads ~/.aws only) is allowed
    to fail: the app then shows demo data, as on a PC without a profile."""
    import boto3
    import pyathena
    import sync
    calls = []

    def boom(name):
        def f(*a, **k):
            calls.append(name)
            raise RuntimeError(f"AWS access attempted: {name}")
        return f
    monkeypatch.setattr(boto3, "Session", boom("boto3.Session"))
    monkeypatch.setattr(boto3, "client", boom("boto3.client"))
    monkeypatch.setattr(pyathena, "connect", boom("pyathena.connect"))
    monkeypatch.setattr(sync, "_connect", boom("sync._connect"))
    monkeypatch.setattr(sync, "run_sync", boom("sync.run_sync"))
    return calls


def test_full_scenario_every_page_no_aws(state_dir, no_aws):
    _seed_state()
    at = AppTest.from_file(APP, default_timeout=180)
    for k, v in FILTERS.items():
        at.query_params[k] = v
    _segments_on(at)
    at.run()
    _ok(at, "start")
    fs = json.dumps(at.session_state["fs"], default=str)
    for page in PAGES:
        at.switch_page(page)
        at.run()
        _ok(at, page)
        assert not at.error, (page, [e.value for e in at.error])
        if page == "views/01_overview.py":                                   # segments drawn with their names
            assert any("Egypt" in d.value.columns for d in at.dataframe)
            assert any(e.label.startswith("Watch:") for e in at.expander)
        if page == TOOL_PAGES["board"]:                                      # 3 pins drawn, none unavailable
            assert sum(1 for t in at.text_input if str(t.key).endswith(":title") and str(t.key).startswith("board:")) == 3
            assert not any("no longer available" in c.value for c in at.caption)
    assert at.session_state["seg"]["on"] is True
    assert json.dumps(at.session_state["fs"], default=str) == fs              # nothing changed the global filters
    assert [c for c in no_aws if c != "boto3.Session"] == []                     # no Athena, no sync, no client
    assert len(PAGES) == 14


# ---------------------------------------------------------------- G4 old links
OLD_LINKS = [
    ("views/02_revenue.py", {"p": "90d", "g": "week", "c": "none"}),
    ("views/01_overview.py", {"p": "all", "g": "month", "c": "previous", "d.country": "EG|SA", "x.country": "1"}),
    ("views/06_payments.py", {"p": "30d", "g": "day", "c": "yoy", "d.method": "card", "dq": "flagged", "an": "1",
                              "hp": "1"}),
    ("views/05_engagement.py", {"p": "custom", "g": "week", "c": "none", "from": "2026-06-01", "to": "2026-08-31"}),
    ("views/06_payments.py", {"p": "all", "g": "quarter", "c": "none", "xf": "method:card", "r.hour_utc": "6~18"}),
]


@pytest.mark.parametrize("page, params", OLD_LINKS)
def test_old_links_open_the_same_view(page, params):
    at = AppTest.from_file(APP, default_timeout=120)
    for k, v in params.items():
        at.query_params[k] = v
    at.run()
    at.switch_page(page)
    at.run()
    _ok(at, page)
    disc = at.session_state["_app"]["disc"]
    assert at.session_state["fs"] == F.params_to_store(params, disc)           # same store as before v1.3
    assert _url(at) == params                                                   # URL unchanged, nothing added


def test_new_url_params_are_optional():
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    _ok(at)
    assert _url(at) == {"p": "all", "g": "week", "c": "none"}


# ---------------------------------------------------------------- G5 every state file corrupted
@pytest.mark.parametrize("name", list(TOOL_PAGES))
def test_corrupted_state_file_app_still_opens(state_dir, name):
    (state_dir / f"{name}.json").write_text('{"schema_version": 1, "items": [', encoding="utf-8")
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    _ok(at, "overview")
    at.switch_page(TOOL_PAGES[name])
    at.run()
    _ok(at, TOOL_PAGES[name])
    assert list(state_dir.glob(f"{name}.json.broken-*")), "the damaged file is kept aside, not deleted"
    assert "could not be read" in (S.last_warning(name) or "")


def test_all_state_files_corrupted_at_once(state_dir):
    for name in TOOL_PAGES:
        (state_dir / f"{name}.json").write_bytes(b"\xff\xfe garbage")
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    _ok(at)
    assert any("could not be read" in w.value for w in at.warning)            # shown to the viewer
    for page in TOOL_PAGES.values():
        at.switch_page(page)
        at.run()
        _ok(at, page)
    assert len(list(state_dir.glob("*.broken-*"))) == len(TOOL_PAGES) == 3


def test_state_dir_is_ignored_by_git():
    assert "dashboard/state/" in (DASH.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
