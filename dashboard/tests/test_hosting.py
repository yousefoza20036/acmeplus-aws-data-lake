"""Hosting part 1: credentials (default chain ONLY when hosted), the container start script, the banner, Refresh.
No AWS: boto3 / PyAthena are replaced by fakes, the sync is replaced by tiny commands."""
import json
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import sync
from lib import hosting
from lib.config import load_settings

DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
sys.path.insert(0, str(DASH / "hosting"))
import entrypoint  # noqa: E402


@pytest.fixture()
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_SYNC_STATUS", str(tmp_path / "sync_status.json"))
    return tmp_path / "sync_status.json"


class _Creds:
    pass


def _fake_aws(monkeypatch, creds=True):
    import boto3
    import pyathena
    sessions = []

    class Session:
        def __init__(self, **kw):
            sessions.append(kw)
            self.available_profiles = ["acmeplus-test-profile"]

        def get_credentials(self):
            return _Creds() if creds else None
    monkeypatch.setattr(boto3, "Session", Session)
    monkeypatch.setattr(pyathena, "connect", lambda **kw: ("connection", kw))
    return sessions


# ---------------------------------------------------------------- credentials
def test_hosted_sync_uses_the_default_chain_never_a_profile(monkeypatch, hosted):
    monkeypatch.setenv("ACMEPLUS_AWS_PROFILE", "should-be-ignored")
    sessions = _fake_aws(monkeypatch)
    conn = sync._connect(load_settings())
    assert sessions == [{"region_name": "eu-north-1"}] and conn[0] == "connection"
    assert sync.credentials_label(load_settings()) == "default chain (ECS task role)"


def test_hosted_without_credentials_is_a_clear_error(monkeypatch, hosted):
    _fake_aws(monkeypatch, creds=False)
    with pytest.raises(sync.SyncError, match="no AWS credentials in the container"):
        sync._connect(load_settings())
    assert sync.profile_available(load_settings()) is False


def test_local_still_uses_the_named_profile(monkeypatch):
    monkeypatch.setenv("ACMEPLUS_AWS_PROFILE", "acmeplus-test-profile")
    sessions = _fake_aws(monkeypatch)
    sync._connect(load_settings())
    assert sessions[-1] == {"profile_name": "acmeplus-test-profile", "region_name": "eu-north-1"}
    monkeypatch.delenv("ACMEPLUS_AWS_PROFILE")
    assert load_settings().profile == "acmeplus-readonly"          # no variable -> the named default, as before


# ---------------------------------------------------------------- the start script
def test_sync_ok_failed_and_too_slow(hosted, monkeypatch):
    monkeypatch.setattr(entrypoint, "failed_tables", lambda: {})
    ok = entrypoint.run_sync(30, [sys.executable, "-c", "print('table 1 ok')"])
    assert ok["ok"] is True and ok["reason"] == "" and ok["seconds"] >= 0
    bad = entrypoint.run_sync(30, [sys.executable, "-c", "import sys; sys.exit(3)"])
    assert bad["ok"] is False and "code 3" in bad["reason"]
    slow = entrypoint.run_sync(1, [sys.executable, "-c", "import time; time.sleep(30)"])
    assert slow["ok"] is False and "longer than 1 s" in slow["reason"]
    monkeypatch.setattr(entrypoint, "failed_tables", lambda: {"payments_daily": "PERMISSION_DENIED: no"})
    part = entrypoint.run_sync(30, [sys.executable, "-c", "import sys; sys.exit(1)"])
    assert part["failed"] == ["payments_daily"] and part["errors"] == {"payments_daily": "PERMISSION_DENIED: no"}


def test_main_hosted_writes_status_then_always_starts_streamlit(hosted, monkeypatch):
    started = []
    monkeypatch.setattr(entrypoint, "run_sync", lambda timeout: {"ok": False, "reason": f"limit {timeout}",
                                                                 "seconds": 1.0, "failed": []})
    monkeypatch.setattr(entrypoint.os, "execv", lambda path, args: started.append(args))
    monkeypatch.setattr(entrypoint.os, "chdir", lambda p: None)
    monkeypatch.setenv("DASHBOARD_SYNC_TIMEOUT", "900")
    entrypoint.main()
    assert json.loads(hosted.read_text(encoding="utf-8"))["reason"] == "limit 900"
    assert started == [[sys.executable, "-m", "streamlit", "run", str(DASH / "app.py")]]


def test_main_not_hosted_skips_the_sync(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(entrypoint, "run_sync", lambda timeout: pytest.fail("no sync outside the hosted copy"))
    monkeypatch.setattr(entrypoint.os, "execv", lambda path, args: started.append(args))
    monkeypatch.setattr(entrypoint.os, "chdir", lambda p: None)
    entrypoint.main()
    assert len(started) == 1


# ---------------------------------------------------------------- banner + Refresh in the app
def test_banner_rules(hosted):
    assert hosting.banner("demo", {"ok": False, "reason": "timeout"}) == (
        "error", "LIVE DATA NOT LOADED — showing demo data. Reason: timeout")
    assert hosting.banner("demo", None)[0] == "error"
    assert hosting.banner("live", {"ok": True, "failed": []}) is None
    assert hosting.banner("live", {"ok": False, "failed": ["a", "b"]})[0] == "warning"


ATHENA_ERROR = ("PERMISSION_DENIED: User: arn:aws:sts::<account>:assumed-role/TaskRole/x "
                "is not authorized to perform: "
                "s3:ListBucket on resource: \"arn:aws:s3:::lake\" because no identity-based policy allows the "
                "s3:ListBucket action (Service: S3, Status Code: 403, Request ID: ABC)")


def test_warning_names_the_table_and_the_reason(hosted):
    kind, text = hosting.banner("live", {"ok": False, "failed": ["kpi_data_quality"],
                                         "errors": {"kpi_data_quality": ATHENA_ERROR}})
    assert kind == "warning" and text.startswith("Live data loaded, but 1 table did not load: kpi_data_quality (")
    assert "PERMISSION_DENIED" in text and "s3:ListBucket" in text
    assert "Request ID" not in text and len(text) < 260                       # short, no request IDs
    assert hosting.short("x" * 500).endswith("…") and len(hosting.short("x" * 500)) == 160


def test_failed_tables_reads_the_errors_from_the_manifest(monkeypatch, tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"datasets": {
        "payments_daily": {"status": "ok"}, "kpi_data_quality": {"status": "failed", "error": ATHENA_ERROR}}}))
    monkeypatch.setattr(entrypoint, "load_settings", lambda: type("S", (), {"data_dir": tmp_path})())
    assert entrypoint.failed_tables() == {"kpi_data_quality": ATHENA_ERROR}


def test_no_banner_and_no_status_on_a_pc():
    assert hosting.banner("demo", {"ok": False}) is None and hosting.sync_status() is None
    assert hosting.refresh_allowed() is True


def _pages(at):
    for page in ("views/01_overview.py", "views/06_payments.py", "views/15_watch_rules.py"):
        at.switch_page(page)
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
        yield page


def test_orange_banner_with_the_reason_on_every_page(hosted, state_dir, monkeypatch):
    """Some tables failed (live data loaded): the warning names the table and why, on every page."""
    monkeypatch.setattr(hosting, "live_possible", lambda settings: True)   # pages still show demo data (no AWS)
    hosting.write_status({"ok": False, "reason": "1 table(s) failed", "seconds": 170, "failed": ["kpi_data_quality"],
                          "errors": {"kpi_data_quality": ATHENA_ERROR}})
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    for page in _pages(at):
        warnings = [w.value for w in at.warning]
        assert any("kpi_data_quality" in w and "s3:ListBucket" in w for w in warnings), page


def test_red_banner_on_every_page_when_live_data_not_loaded(hosted, state_dir):
    hosting.write_status({"ok": False, "reason": "the sync took longer than 900 s and was stopped", "seconds": 900,
                          "failed": []})
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    for page in _pages(at):
        errors = [e.value for e in at.error]
        assert any(e.startswith("LIVE DATA NOT LOADED — showing demo data") and "900 s" in e for e in errors), page


def test_refresh_hidden_in_public_mode(hosted, monkeypatch, state_dir):
    monkeypatch.setenv("DASHBOARD_ALLOW_REFRESH", "0")
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert not any(b.label == "Refresh data from Athena" for b in at.button)
    assert any("Refresh is switched off" in c.value for c in at.caption)
    monkeypatch.setenv("DASHBOARD_ALLOW_REFRESH", "1")
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert any(b.label == "Refresh data from Athena" for b in at.button)


def test_local_app_has_no_banner(state_dir):
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    assert not any("LIVE DATA NOT LOADED" in e.value for e in at.error)
    assert any(b.label == "Refresh data from Athena" for b in at.button)


def test_public_url_becomes_the_allowed_origin(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "https://d1234abcd.cloudfront.net/")
    assert entrypoint.streamlit_cmd()[-2:] == ["--server.corsAllowedOrigins", "https://d1234abcd.cloudfront.net"]
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "http://not-https.example")              # never a plain http origin
    assert "--server.corsAllowedOrigins" not in entrypoint.streamlit_cmd()
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL")
    assert entrypoint.streamlit_cmd() == [sys.executable, "-m", "streamlit", "run", str(DASH / "app.py")]
