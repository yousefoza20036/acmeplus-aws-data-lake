"""v1.3.4 + v1.3.6: "Refresh data from Athena" in the AWS copy is shared by everyone (one container, one data copy):
one refresh at a time, at most every 30 minutes (counted from the last live load), and since v1.3.6 it runs in ONE
background worker (lib/refresher) that no browser session owns. On a PC: no waiting time. No AWS: fakes only."""
import datetime as dt
import threading
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import sync
from lib import hosting, refresher

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
NOW = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.timezone.utc)
LABEL = "Refresh data from Athena"


@pytest.fixture(autouse=True)
def fresh_job():
    refresher.reset()
    yield
    refresher.reset()


@pytest.fixture()
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_SYNC_STATUS", str(tmp_path / "sync_status.json"))
    monkeypatch.setattr(sync, "profile_available", lambda settings: True)       # the task role, without AWS
    return tmp_path


def _manifest(minutes_ago):
    return {"refreshed_at": (NOW - dt.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")}


def _button(at):
    return next(b for b in at.button if b.label == LABEL)


def _captions(at):
    return " ".join(c.value for c in at.caption)


# ---------------------------------------------------------------- the waiting time
def test_cooldown_counts_from_the_last_live_load(hosted):
    assert hosting.refresh_cooldown() == 1800
    assert hosting.refresh_wait(_manifest(10), NOW) == 20 * 60          # loaded 10 min ago -> 20 min to wait
    assert hosting.refresh_wait(_manifest(30), NOW) == 0
    assert hosting.refresh_wait(_manifest(45), NOW) == 0
    assert hosting.refresh_wait({}, NOW) == 0                           # no live load yet (start-up failed)
    assert hosting.refresh_wait(None, NOW) == 0
    assert hosting.refresh_wait({"refreshed_at": "not a date"}, NOW) == 0
    naive = {"refreshed_at": (NOW - dt.timedelta(minutes=5)).replace(tzinfo=None).isoformat()}
    assert hosting.refresh_wait(naive, NOW) == 25 * 60                  # read as UTC


def test_cooldown_setting_and_pc_default(hosted, monkeypatch):
    monkeypatch.setenv("DASHBOARD_REFRESH_COOLDOWN", "600")
    assert hosting.refresh_wait(_manifest(1), NOW) == 9 * 60
    monkeypatch.setenv("DASHBOARD_REFRESH_COOLDOWN", "oops")
    assert hosting.refresh_cooldown() == 1800
    monkeypatch.delenv("DASHBOARD_HOSTED")
    monkeypatch.delenv("DASHBOARD_REFRESH_COOLDOWN")
    assert hosting.refresh_cooldown() == 0 and hosting.refresh_wait(_manifest(1), NOW) == 0   # PC: never waits


# ---------------------------------------------------------------- the button in the app
def test_public_copy_shows_the_button(hosted, state_dir, monkeypatch):
    monkeypatch.setenv("DASHBOARD_ALLOW_REFRESH", "1")
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert not at.exception and not _button(at).disabled


def test_button_waits_during_the_cooldown(hosted, state_dir, monkeypatch):
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 900)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert _button(at).disabled and "Possible again at" in (_button(at).help or "")
    assert "Next refresh possible at" in _captions(at) and "for everyone" in _captions(at)


def test_refresh_runs_once_and_the_page_shows_the_result(hosted, state_dir, monkeypatch):
    """Also the old bug: with live data on disk the "Show demo data instead" switch is drawn before the button, and
    a SUCCESSFUL refresh said "Refresh failed: st.session_state['force_demo'] cannot be modified…"."""
    from lib import data
    monkeypatch.setattr(data, "live_available", lambda settings: True)   # the switch is drawn (pages stay on demo)
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)
    calls = []

    def fake(settings, progress=None, commit=None, **kw):
        calls.append(threading.current_thread().name)
        progress(1, 1, "payments_daily", {"status": "ok"})
        assert commit()
        return {"action": "partial", "changed": ["payments_daily"], "total": 30, "reason": None,
                "check_seconds": 0.4, "lake_changed_at": None,
                "manifest": {"datasets": {"payments_daily": {"status": "ok"}}, "last_bytes_scanned": 1024}}
    monkeypatch.setattr(sync, "smart_refresh", fake)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _button(at).click().run()
    assert refresher.wait()["state"] == "done"
    at.run()
    assert not at.exception and len(calls) == 1 and calls[0].startswith("dashboard-refresh-")   # NOT the script
    msg = _captions(at)
    assert "Refreshed 1 of 30 datasets ·" in msg and "1 KB scanned in Athena; the other 29 were already up to date" in msg
    assert "Refresh failed" not in msg
    assert at.session_state["force_demo"] is False and "_after_refresh" not in at.session_state


def test_failed_refresh_keeps_the_old_data_and_says_why(hosted, state_dir, monkeypatch):
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)

    def broken(settings, progress=None, commit=None, **kw):
        raise RuntimeError("Athena is down")
    monkeypatch.setattr(sync, "smart_refresh", broken)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _button(at).click().run()
    assert refresher.wait()["state"] == "failed"
    at.run()
    assert not at.exception and not _button(at).disabled                # usable again
    assert "Refresh failed: RuntimeError: Athena is down ·" in _captions(at)
    assert "the old data is kept" in _captions(at)


def test_pc_button_never_waits(state_dir, monkeypatch):
    monkeypatch.setattr(sync, "profile_available", lambda settings: True)
    monkeypatch.setattr(sync, "read_manifest", lambda data_dir: {"refreshed_at": dt.datetime.now(dt.timezone.utc).isoformat()})
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert not _button(at).disabled                                     # just refreshed, but a PC has no cooldown
