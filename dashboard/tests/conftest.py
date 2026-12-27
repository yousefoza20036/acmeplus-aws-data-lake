"""Tests run in DEMO mode only: no AWS, no network. Tool state (board, targets, ...) goes to a temp folder."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

DASH = Path(__file__).resolve().parent.parent
if str(DASH) not in sys.path:
    sys.path.insert(0, str(DASH))
os.environ["DASHBOARD_DEMO"] = "1"
os.environ.setdefault("ACMEPLUS_AWS_PROFILE", "dashboard-tests-no-such-profile")
os.environ["DASHBOARD_STATE_DIR"] = tempfile.mkdtemp(prefix="dashboard-state-tests-")   # never dashboard/state/
os.environ["DASHBOARD_SAVED_VIEWS"] = os.path.join(os.environ["DASHBOARD_STATE_DIR"], "saved_views.json")
os.environ["DASHBOARD_SYNC_STATUS"] = os.path.join(os.environ["DASHBOARD_STATE_DIR"], "sync_status.json")
for _var in ("DASHBOARD_HOSTED", "DASHBOARD_STATE_S3", "DASHBOARD_ALLOW_REFRESH"):   # hosted mode only where a test sets it
    os.environ.pop(_var, None)


@pytest.fixture()
def state_dir(tmp_path, monkeypatch):
    """A fresh, empty state folder for one test."""
    monkeypatch.setenv("DASHBOARD_STATE_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def demo():
    """Every dataset of the contract, built once (about 3 s)."""
    import demo_data
    return demo_data.build()


# ---------------------------------------------------------------- v1.3.2: every tool in use at once
POPULATED = {
    "board": [
        {"id": "pin1", "chart": "revenue_ttv", "title": "Revenue", "page": "overview", "filters": "follow",
         "settings": {"split": "country", "view": "Stacked"}},
        {"id": "pin2", "chart": "success_rate", "title": "Success, frozen", "page": "payments",
         "filters": {"p": "90d", "g": "week", "c": "none", "d.method": "card"}, "settings": {}},
    ],
    "targets": [
        {"id": "t1", "name": "Revenue November", "kpi": "revenue", "value": 50000, "from": "2026-11-01",
         "to": "2026-11-30", "direction": "higher"},
        {"id": "t2", "name": "Revenue <b>Q4</b>", "kpi": "revenue", "value": 150000, "from": "2026-10-01",
         "to": "2026-12-31", "direction": "higher"},                                   # same KPI, open range
        {"kpi": "churn_rate", "value": 0.05, "kind": "level", "direction": "lower"},   # old v1.3 shape -> converted
    ],
    "watch_rules": [
        {"id": "r1", "name": "Churn too high", "kpi": "churn_rate", "op": ">", "threshold": 0.01, "on": "latest",
         "enabled": True},
        {"id": "r2", "name": "MRR low", "kpi": "mrr", "op": "<", "threshold": 1e7, "on": "range", "enabled": True},
    ],
}
SAVED_VIEWS = {"Last 90 days by week": {"p": "90d", "g": "week", "c": "none"},
               "Egypt monthly": {"p": "all", "g": "month", "c": "previous", "d.country": "EG"}}


@pytest.fixture()
def populated_state(tmp_path, monkeypatch):
    """Non-empty state for every tool: 2 pins, 3 targets (2 on the same KPI + 1 old-shape one), 2 watch rules and
    2 saved views, all in a temp folder (never dashboard/state/ or dashboard/saved_views.json)."""
    import json

    from lib import filters as F
    from lib import state_store as S
    monkeypatch.setenv("DASHBOARD_STATE_DIR", str(tmp_path))
    for name, items in POPULATED.items():
        S.save(name, json.loads(json.dumps(items)))
    views = tmp_path / "saved_views.json"
    views.write_text(json.dumps(SAVED_VIEWS), encoding="utf-8")
    monkeypatch.setattr(F, "SAVED_VIEWS", views)
    return tmp_path


# ---------------------------------------------------------------- v1.3.5: the "anything new?" check never reaches AWS
@pytest.fixture(autouse=True)
def no_lake_check(monkeypatch):
    """sync.check_lake (Glue + S3) fails in every test unless the test replaces it: a refresh then falls back to the
    full refresh, which the tests replace with a fake. tests/test_smart_refresh.py tests the real function with a fake
    boto3 session."""
    import sync

    def offline(settings, session=None):
        raise sync.CheckError("no AWS in tests")
    monkeypatch.setattr(sync, "check_lake", offline)
