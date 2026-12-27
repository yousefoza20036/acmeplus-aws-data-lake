"""Regressions found on live data (Dec 2026):
1. Overview crashed with granularity 'day' when the datasets do not start / end on the same day
   (TypeError: float() argument must be ... not 'NAType').
2. 'Reset all filters' did not reset the sidebar.
"""
import datetime as dt
import json
import shutil
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from lib.kpis import ratio

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
PAGES = sorted(p.relative_to(DASH).as_posix() for p in (DASH / "views").glob("*.py"))
CLIENT = "edgetest"


def test_ratio_never_crashes_on_missing_or_zero():
    num = pd.Series([1, pd.NA, 3, 4], dtype="object")
    den = pd.Series([2, 5, 0, pd.NA], dtype="object")
    r = ratio(num, den)
    assert str(r.dtype) == "float64"
    assert r.iloc[0] == 0.5 and r.iloc[1:].isna().all()
    assert ratio(pd.Series([1], dtype="Int64"), pd.Series([pd.NA], dtype="Int64")).isna().all()


@pytest.fixture(scope="module")
def uneven_live_data(demo):
    """The demo data written as LIVE data, with uneven edges like the real lake:
    usage starts 3 days before everything else, subscription events end 1 day after."""
    d = DASH / "data" / CLIENT
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    data = {k: v.copy() for k, v in demo.items()}
    first = pd.Timestamp(data["payments_daily"]["date"].min())
    last = pd.Timestamp(data["payments_daily"]["date"].max())
    early = data["usage_daily"][data["usage_daily"]["date"] == first].copy()
    data["usage_daily"] = pd.concat(
        [early.assign(date=first - pd.Timedelta(days=i)) for i in (1, 2, 3)] + [data["usage_daily"]], ignore_index=True)
    late = data["subscription_events_daily"][data["subscription_events_daily"]["date"] == last].copy()
    data["subscription_events_daily"] = pd.concat(
        [data["subscription_events_daily"], late.assign(date=last + pd.Timedelta(days=1))], ignore_index=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    manifest = {"client": CLIENT, "mode": "live", "refreshed_at": now, "last_bytes_scanned": 0, "datasets": {}}
    for name, df in data.items():
        for c in df.columns:
            if str(df[c].dtype).startswith("datetime64"):
                df[c] = df[c].astype("datetime64[ms]")
        df.to_parquet(d / f"{name}.parquet", index=False)
        manifest["datasets"][name] = {"status": "ok", "rows": len(df), "refreshed_at": now}
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture()
def live_env(uneven_live_data, monkeypatch):
    monkeypatch.delenv("DASHBOARD_DEMO", raising=False)
    monkeypatch.setenv("DASHBOARD_CLIENT", CLIENT)


@pytest.mark.parametrize("gran", ["day", "week", "month", "quarter"])
@pytest.mark.parametrize("page", PAGES)
def test_every_page_every_granularity_on_uneven_live_data(live_env, page, gran):
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["p"], at.query_params["g"], at.query_params["c"] = "all", gran, "previous"
    at.run()
    if page != "views/01_overview.py":
        at.switch_page(page)
        at.run()
    assert not at.exception, [e.value for e in at.exception]


def test_overview_is_live_on_that_data(live_env):
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert any("badge-live" in m.value for m in at.markdown)


# "Reset all" is tested by clicking the real button in tests/test_v11.py::test_reset_all_clears_store_url_and_widgets
