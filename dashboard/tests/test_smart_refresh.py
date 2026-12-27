"""v1.3.5 smart refresh: a fast "anything new?" check (Glue + S3 list, no Athena) before every refresh, then Athena
only for the datasets whose tables, views or SQL changed. No AWS: the lake check, the boto3 session and Athena are fakes.
"""
import copy
import itertools
import datetime as dt
import json
import re
from pathlib import Path

import pandas as pd
import pytest
from botocore.exceptions import ClientError
from streamlit.testing.v1 import AppTest

import sync
from lib import hosting
from lib.config import Settings, load_settings
from lib.schema import DATASETS

REAL_CHECK_LAKE = sync.check_lake            # conftest replaces it in every test; kept here for the fake-boto3 tests
DASH = Path(__file__).resolve().parent.parent
APP = str(DASH / "app.py")
SOURCES = sync.lake_sources()
LABEL = "Refresh data from Athena"
SERIAL = itertools.count(1)                   # every fake query result is different


# ---------------------------------------------------------------- fakes
def fake_lake(**changes):
    """Markers for every table / view in lake_sources.json; keyword = table or view key -> new marker."""
    tables = {t: f"s3://lake/{t}/metadata/00001.metadata.json" for t in SOURCES["tables"]}
    views = {v: "2026-11-24T13:00:00+00:00" for d in SOURCES["datasets"].values() for v in d.get("views", [])}
    for k, v in changes.items():
        k = k.replace("__", ".")
        (tables if k in tables else views)[k] = v
    return {"tables": tables, "views": views, "lake_changed_at": "2026-11-30T14:47:42+00:00"}


class FakeAthena:
    """Records which datasets were queried; `fail` = dataset names whose query raises."""
    def __init__(self, fail=(), during=None):
        self.ran, self.fail, self.during = [], set(fail), during

    def cursor(self):
        athena = self

        class Cur:
            data_scanned_in_bytes = 1000

            def execute(self, sql):
                name = next(n for n in DATASETS if sync.dataset_sql(n, load_settings()) == sql)
                if athena.during:
                    athena.during(name)
                athena.ran.append(name)
                if name in athena.fail:
                    raise RuntimeError(f"{name} broke")
                self.name = name

            def as_pandas(self):
                return pd.DataFrame({"value": [next(SERIAL)]})
        return Cur()


@pytest.fixture()
def lake(monkeypatch, tmp_path):
    """Settings.data_dir -> a temp folder, no schema conversion, a controllable lake and Athena."""
    monkeypatch.setattr(Settings, "data_dir", property(lambda self: tmp_path))
    monkeypatch.setattr(sync, "conform", lambda df, name: df)
    state = {"lake": fake_lake(), "athena": FakeAthena()}
    monkeypatch.setattr(sync, "check_lake", lambda settings, session=None: copy.deepcopy(state["lake"]))
    monkeypatch.setattr(sync, "_connect", lambda settings: state["athena"])
    return state


def _manifest(tmp):
    return json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))


def _readers(*keys):
    """Datasets that read any of these tables / views (from lake_sources.json)."""
    return sorted(n for n, d in SOURCES["datasets"].items() if set(keys) & (set(d["tables"]) | set(d.get("views", []))))


# ---------------------------------------------------------------- unchanged / changed
def test_first_refresh_loads_everything_and_remembers_the_sources(lake, tmp_path):
    r = sync.smart_refresh(load_settings())
    assert r["action"] == "full" and sorted(r["changed"]) == sorted(DATASETS) and r["reason"] is None
    m = _manifest(tmp_path)
    assert all(m["datasets"][n]["sources"]["sql"] for n in DATASETS)
    assert all((tmp_path / f"{n}.parquet").exists() for n in DATASETS)


def test_unchanged_means_no_sync_and_no_cooldown(lake, tmp_path, monkeypatch):
    sync.smart_refresh(load_settings())
    before = _manifest(tmp_path)
    lake["athena"] = FakeAthena()
    monkeypatch.setattr(sync, "run_sync", lambda *a, **k: pytest.fail("nothing changed: no sync"))
    r = sync.smart_refresh(load_settings())
    after = _manifest(tmp_path)
    assert r["action"] == "up_to_date" and r["changed"] == [] and lake["athena"].ran == []
    assert after["refreshed_at"] == before["refreshed_at"]                     # the cooldown counts from here
    assert after["checked_at"] and after["lake_changed_at"] == "2026-11-30T14:47:42+00:00"
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    assert hosting.refresh_wait(after) == hosting.refresh_wait(before)        # no new cooldown


def test_one_changed_table_refreshes_only_its_datasets(lake, tmp_path):
    sync.smart_refresh(load_settings())
    old = {n: (tmp_path / f"{n}.parquet").read_bytes() for n in DATASETS}
    lake["lake"] = fake_lake(gold__fact_usage_daily="s3://lake/fact_usage_daily/metadata/00002.metadata.json")
    lake["athena"] = FakeAthena()
    r = sync.smart_refresh(load_settings())
    expected = _readers("gold.fact_usage_daily")
    assert r["action"] == "partial" and sorted(r["changed"]) == expected and sorted(lake["athena"].ran) == expected
    assert 0 < len(expected) < len(DATASETS)
    for n in DATASETS:
        same = (tmp_path / f"{n}.parquet").read_bytes() == old[n]
        assert same == (n not in expected), n                                  # the others keep their file
    r2 = sync.smart_refresh(load_settings())
    assert r2["action"] == "up_to_date"                                       # and the new marker is remembered


def test_a_changed_view_or_query_counts_as_changed(lake, tmp_path, monkeypatch):
    sync.smart_refresh(load_settings())
    lake["lake"] = fake_lake(kpi__kpi_dictionary="2026-12-03T10:00:00+00:00")
    assert sorted(sync.smart_refresh(load_settings())["changed"]) == _readers("kpi.kpi_dictionary")
    real_sql = sync.dataset_sql
    monkeypatch.setattr(sync, "dataset_sql", lambda n, s: real_sql(n, s) + (" LIMIT 5" if n == "usage_daily" else ""))
    lake["athena"] = FakeAthena()
    monkeypatch.setattr(lake["athena"], "cursor", FakeAthena().cursor)       # (fake matches on the old SQL)
    r = sync.smart_refresh(load_settings())
    assert r["changed"] == ["usage_daily"]


def test_failed_missing_or_unknown_datasets_are_retried(lake, tmp_path):
    lake["athena"] = FakeAthena(fail={"usage_daily"})
    r = sync.smart_refresh(load_settings())
    assert _manifest(tmp_path)["datasets"]["usage_daily"]["status"] == "failed"
    lake["athena"] = FakeAthena()
    assert sync.smart_refresh(load_settings())["changed"] == ["usage_daily"]             # failed last time
    (tmp_path / "usage_buckets.parquet").unlink()
    assert sync.smart_refresh(load_settings())["changed"] == ["usage_buckets"]           # file missing
    lake["lake"] = fake_lake(silver__usage_events=None)                                   # folder too big to check
    assert sorted(sync.smart_refresh(load_settings())["changed"]) == _readers("silver.usage_events")
    assert sorted(sync.smart_refresh(load_settings())["changed"]) == _readers("silver.usage_events")  # every time
    assert r["action"] == "full"


def test_check_failure_falls_back_to_a_full_refresh(lake, tmp_path, monkeypatch):
    sync.smart_refresh(load_settings())

    def denied(settings, session=None):
        raise sync.CheckError("AccessDenied: s3:ListBucket")
    monkeypatch.setattr(sync, "check_lake", denied)
    lake["athena"] = FakeAthena()
    r = sync.smart_refresh(load_settings())
    assert r["action"] == "full" and r["reason"] == "AccessDenied: s3:ListBucket"
    assert sorted(lake["athena"].ran) == sorted(DATASETS)


def test_new_files_are_swapped_in_together_at_the_end(lake, tmp_path):
    sync.smart_refresh(load_settings())
    old = (tmp_path / "payments_daily.parquet").read_bytes()
    seen = []
    lake["athena"] = FakeAthena(during=lambda name: seen.append((tmp_path / "payments_daily.parquet").read_bytes()))
    sync.smart_refresh(load_settings(), full=True)
    assert all(b == old for b in seen)                                         # never replaced while others run
    assert (tmp_path / "payments_daily.parquet").read_bytes() != old
    assert not list(tmp_path.glob(".*.tmp"))


def test_cli_says_up_to_date(lake, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["sync.py"])
    assert sync.main() == 0
    assert sync.main() == 0
    out = capsys.readouterr().out
    assert "0 of" in out and "already up to date" in out


# ---------------------------------------------------------------- the real check_lake, with a fake boto3 session
class FakeSession:
    def __init__(self, tables, objects, deny_s3=False, pages=None):
        self.tables, self.objects, self.deny_s3, self.pages = tables, objects, deny_s3, pages

    def client(self, name):
        sess = self
        if name == "glue":
            class Glue:
                def get_tables(self, DatabaseName, NextToken=None):
                    layer = re.match(r"acmeplus_([a-z]+)_dev$", DatabaseName).group(1)
                    return {"TableList": [t for k, t in sess.tables.items() if k.startswith(layer + ".")]}
            return Glue()

        class Pager:
            def paginate(self, Bucket, Prefix):
                if sess.deny_s3:
                    raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "ListObjectsV2")
                objs = sess.objects.get(Prefix, [])
                for _ in range(sess.pages or 1):
                    yield {"Contents": objs}

        class S3:
            def get_paginator(self, op):
                return Pager()
        return S3()


T1 = dt.datetime(2026, 11, 30, 14, 45, tzinfo=dt.timezone.utc)
T2 = dt.datetime(2026, 11, 30, 14, 50, tzinfo=dt.timezone.utc)


def _catalog():
    tables = {}
    for key in SOURCES["tables"]:
        name = key.split(".", 1)[1]
        params = {"metadata_location": f"s3://b/{name}/metadata/00003.metadata.json"} if key.startswith("gold.") else {}
        tables[key] = {"Name": name, "Parameters": params, "UpdateTime": T1}
    for v in {v for d in SOURCES["datasets"].values() for v in d.get("views", [])}:
        tables[v] = {"Name": v.split(".", 1)[1], "TableType": "VIRTUAL_VIEW", "UpdateTime": T1}
    objects = {f: [{"Key": f + "a.parquet", "Size": 10, "LastModified": T2}] for f in SOURCES["tables"].values()}
    return tables, objects


def test_check_lake_markers():
    tables, objects = _catalog()
    lake = REAL_CHECK_LAKE(load_settings(), session=FakeSession(tables, objects))
    assert lake["tables"]["gold.fact_payment"].endswith("fact_payment/metadata/00003.metadata.json")   # Iceberg
    assert lake["tables"]["silver.usage_events"] == "1 objects, 10 bytes, newest 2026-11-30T14:50:00+00:00"
    assert set(lake["views"]) == {v for d in SOURCES["datasets"].values() for v in d.get("views", [])}
    assert lake["lake_changed_at"] == "2026-11-30T14:50:00+00:00"


def test_check_lake_too_big_folder_is_unknown():
    tables, objects = _catalog()
    lake = REAL_CHECK_LAKE(load_settings(), session=FakeSession(tables, objects, pages=sync.CHECK_MAX_PAGES + 1))
    assert lake["tables"]["silver.usage_events"] is None and lake["tables"]["gold.fact_payment"]


def test_check_lake_errors_become_check_errors():
    tables, objects = _catalog()
    with pytest.raises(sync.CheckError, match="AccessDenied"):
        REAL_CHECK_LAKE(load_settings(), session=FakeSession(tables, objects, deny_s3=True))
    del tables["gold.dim_user"]
    with pytest.raises(sync.CheckError, match="not in the Glue catalog: gold.dim_user"):
        REAL_CHECK_LAKE(load_settings(), session=FakeSession(tables, objects))


# ---------------------------------------------------------------- the app
@pytest.fixture()
def hosted(monkeypatch, tmp_path, state_dir):
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_SYNC_STATUS", str(tmp_path / "sync_status.json"))
    monkeypatch.setattr(sync, "profile_available", lambda settings: True)
    monkeypatch.setattr(hosting, "refresh_wait", lambda manifest: 0)


def _click(monkeypatch, result):
    """Press the button; the refresh runs in the background worker (v1.3.6), then the page shows its result."""
    from lib import refresher
    refresher.reset()
    monkeypatch.setattr(sync, "smart_refresh", lambda settings, progress=None, full=False, commit=None: result)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    next(b for b in at.button if b.label == LABEL).click().run()
    assert refresher.wait()["state"] == "done"
    at.run()
    refresher.reset()
    return at


def test_app_up_to_date_message_and_no_cooldown(hosted, monkeypatch):
    from lib import data
    # no "Show demo data" switch on the page: force_demo can then only appear through a REAL refresh
    monkeypatch.setattr(data, "live_available", lambda settings: False)
    at = _click(monkeypatch, {"action": "up_to_date", "check_seconds": 0.8, "changed": [], "total": 30,
                              "reason": None, "lake_changed_at": "2026-11-30T14:47:42+00:00", "manifest": {}})
    msg = " ".join(c.value for c in at.caption)
    assert not at.exception
    assert "Already up to date — latest data" in msg and "last pipeline change 30 Nov 14:47 (UTC)" in msg
    assert "checked in 0.8 s" in msg
    assert "_after_refresh" not in at.session_state and "force_demo" not in at.session_state


def test_app_partial_and_fallback_messages(hosted, monkeypatch):
    m = {"datasets": {"usage_daily": {"status": "ok"}}, "last_bytes_scanned": 2048}
    at = _click(monkeypatch, {"action": "partial", "check_seconds": 1.2, "changed": ["usage_daily"], "total": 30,
                              "reason": None, "lake_changed_at": None, "manifest": m})
    msg = " ".join(c.value for c in at.caption)
    assert "Refreshed 1 of 30 datasets ·" in msg and "(2 KB scanned in Athena; the other 29 were already up to date)" in msg
    assert "checked in 1.2 s" in msg
    at = _click(monkeypatch, {"action": "full", "check_seconds": 0.3, "changed": ["usage_daily"], "total": 30,
                              "reason": "AccessDenied: no", "lake_changed_at": None, "manifest": m})
    msg = " ".join(c.value for c in at.caption)
    assert "Couldn't check for new data (AccessDenied: no): did a full refresh instead." in msg


# ---------------------------------------------------------------- the check stays inside the task role's grants
LAYER_FOLDERS = ("gold/", "silver/", "dq/", "reference/")      # = cdk/lib/dashboard-stack.ts LAYER_FOLDERS


def test_every_listed_folder_and_database_is_already_granted():
    """cdk/lib/dashboard-stack.ts grants s3:ListBucket on LAYER_FOLDERS + the other table folders, and glue:GetTables
    on the databases of the datasets' layers, all from lake_sources.json: no new permission is needed."""
    folders = set(SOURCES["tables"].values())
    extra = {f for f in folders if not f.startswith(LAYER_FOLDERS)}
    granted = (*LAYER_FOLDERS, *extra)
    assert all(f.startswith(granted) for f in folders)
    layers = {layer for d in SOURCES["datasets"].values() for layer in d["layers"]}
    checked = {k.split(".", 1)[0] for k in SOURCES["tables"]} | {
        v.split(".", 1)[0] for d in SOURCES["datasets"].values() for v in d.get("views", [])}
    assert checked <= layers
