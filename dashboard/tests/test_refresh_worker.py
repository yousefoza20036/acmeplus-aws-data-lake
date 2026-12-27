"""v1.3.6: the shared refresh runs in ONE background worker (lib/refresher) that no browser session owns.

The v1.3.5 bug on the live dashboard: a reload during a refresh ended the session, Streamlit stopped its script and
the refresh died half-way (no new data, no cooldown, no message). No AWS here: fake lake, fake Athena, fake runners.
"""
import json
import threading
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import sync
from lib import hosting, refresher
from lib.config import Settings, load_settings
from lib.schema import DATASETS
from test_smart_refresh import FakeAthena, fake_lake

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
LABEL = "Refresh data from Athena"


@pytest.fixture(autouse=True)
def fresh_job():
    refresher.reset()
    yield
    refresher.reset()


@pytest.fixture()
def hosted(monkeypatch, tmp_path, state_dir):
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_SYNC_STATUS", str(tmp_path / "sync_status.json"))
    monkeypatch.setattr(sync, "profile_available", lambda settings: True)


@pytest.fixture()
def lake(monkeypatch, tmp_path):
    """The real smart_refresh / run_sync on a temp data folder with a fake lake and a fake Athena."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(Settings, "data_dir", property(lambda self: data_dir))
    monkeypatch.setattr(sync, "conform", lambda df, name: df)
    state = {"lake": fake_lake(), "athena": FakeAthena(), "dir": data_dir}
    monkeypatch.setattr(sync, "check_lake", lambda settings, session=None: json.loads(json.dumps(state["lake"])))
    monkeypatch.setattr(sync, "_connect", lambda settings: state["athena"])
    return state


def _button(at):
    return next(b for b in at.button if b.label == LABEL)


def _text(at):
    return " ".join([c.value for c in at.caption] + [p.proto.text for p in at.get("progress")])


def _blocking_runner(gate: threading.Event, done=12, total=30):
    def run(settings, progress=None, commit=None, **kw):
        progress(done, total, "usage_daily", {"status": "ok"})
        gate.wait(10)
        return {"action": "partial", "changed": ["usage_daily"], "total": total, "reason": None, "check_seconds": 0.1,
                "lake_changed_at": None, "manifest": {"datasets": {"usage_daily": {"status": "ok"}},
                                                      "last_bytes_scanned": 10}}
    return run


# ---------------------------------------------------------------- not tied to any session
def test_refresh_finishes_after_the_session_that_started_it_is_gone(hosted, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)
    monkeypatch.setattr(sync, "smart_refresh", _blocking_runner(gate))
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _button(at).click().run()
    del at                                                     # the tab is reloaded / closed: that session is gone
    assert refresher.current()["state"] == "refreshing"
    gate.set()
    job = refresher.wait()
    assert job["state"] == "done" and job["result"]["refreshed"] == 1


def test_another_viewer_sees_live_progress_and_a_waiting_button(hosted, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)
    assert refresher.start(load_settings(), runner=_blocking_runner(gate))
    deadline = time.time() + 5
    while refresher.current()["state"] != "refreshing" and time.time() < deadline:
        time.sleep(0.02)
    try:
        at = AppTest.from_file(APP, default_timeout=180)       # a new session (another viewer, or after a reload)
        at.run()
        assert not at.exception
        assert "Refreshing… 12 of 30 (40%)" in _text(at)
        assert "you can reload, change page or close the tab" in _text(at)
        assert _button(at).disabled and "already running" in (_button(at).help or "")
        assert not refresher.start(load_settings(), runner=_blocking_runner(gate))   # one at a time
    finally:
        gate.set()
        refresher.wait()


# ---------------------------------------------------------------- with the real smart refresh
def test_success_swaps_the_data_and_starts_the_cooldown(lake, hosted):
    assert refresher.start(load_settings())
    job = refresher.wait()
    assert job["state"] == "done" and job["result"]["refreshed"] == len(DATASETS)
    m = json.loads((lake["dir"] / "manifest.json").read_text(encoding="utf-8"))
    assert all((lake["dir"] / f"{n}.parquet").exists() for n in DATASETS)
    assert hosting.refresh_wait(m) > 0                                         # hosted: the 30 min start now
    assert not list(lake["dir"].glob(".*.tmp"))


def test_failure_keeps_the_old_data(lake, hosted, monkeypatch):
    refresher.start(load_settings())
    refresher.wait()
    before = {p.name: p.read_bytes() for p in lake["dir"].glob("*.parquet")}

    def boom(settings, session=None):
        raise sync.SyncError("no AWS credentials in the container")
    monkeypatch.setattr(sync, "_connect", boom)
    monkeypatch.setattr(sync, "check_lake", lambda settings, session=None: fake_lake(gold__dim_user="new"))
    refresher.start(load_settings())
    job = refresher.wait()
    assert job["state"] == "failed" and "no AWS credentials" in job["error"]
    assert {p.name: p.read_bytes() for p in lake["dir"].glob("*.parquet")} == before


def test_a_stalled_refresh_is_marked_failed_and_can_never_swap_later(lake, hosted, monkeypatch):
    monkeypatch.setenv("DASHBOARD_REFRESH_STALL", "1")
    refresher.start(load_settings())
    refresher.wait()
    before = {p.name: p.read_bytes() for p in lake["dir"].glob("*.parquet")}
    gate = threading.Event()
    lake["athena"] = FakeAthena(during=lambda name: gate.wait(10))              # Athena hangs on the first query
    lake["lake"] = fake_lake(gold__fact_payment="changed")
    assert refresher.start(load_settings())
    stuck = refresher.current()["id"]
    time.sleep(1.3)
    job = refresher.current()
    assert job["id"] == stuck and job["state"] == "failed" and "no progress for" in job["error"]
    assert not refresher.is_running()                                           # the button works again
    gate.set()                                                                  # the stuck job ends after all…
    for t in threading.enumerate():
        if t.name == f"dashboard-refresh-{stuck}":
            t.join(20)
    assert {p.name: p.read_bytes() for p in lake["dir"].glob("*.parquet")} == before   # …and threw its files away
    assert not list(lake["dir"].glob(".*.tmp"))
    assert refresher.current()["state"] == "failed"


def test_up_to_date_has_no_cooldown_and_says_so(lake, hosted):
    refresher.start(load_settings())
    refresher.wait()
    first = json.loads((lake["dir"] / "manifest.json").read_text(encoding="utf-8"))["refreshed_at"]
    refresher.start(load_settings())
    job = refresher.wait()
    assert job["state"] == "done" and job["result"]["action"] == "up_to_date"
    assert json.loads((lake["dir"] / "manifest.json").read_text(encoding="utf-8"))["refreshed_at"] == first
