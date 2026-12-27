"""Hosting part 2: board, targets, watch rules and saved views in S3 (DASHBOARD_STATE_S3), with a FAKE S3 client.
No real AWS: the fake keeps objects in a dict and raises the same ClientError codes as boto3."""
import json

import pytest
from botocore.exceptions import ClientError
from streamlit.testing.v1 import AppTest

from conftest import POPULATED
from lib import board, targets, watch
from lib import filters as F
from lib import state_store as S

URL = "s3://lake-bucket/dashboard-state/dev/"


class FakeS3:
    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}
        self.calls: list[str] = []
        self.fail_get: str | None = None       # e.g. "AccessDenied"
        self.fail_put = False
        self.fail_list = False
        self.like_task_role = True             # like the real task role (ListBucket only on its prefix): a MISSING
                                               # object answers AccessDenied, not NoSuchKey

    def _err(self, code, op):
        return ClientError({"Error": {"Code": code, "Message": code}}, op)

    def get_object(self, Bucket, Key):
        self.calls.append(f"get {Key}")
        if self.fail_get:
            raise self._err(self.fail_get, "GetObject")
        if (Bucket, Key) not in self.objects:
            raise self._err("AccessDenied" if self.like_task_role else "NoSuchKey", "GetObject")
        body = self.objects[(Bucket, Key)]
        return {"Body": type("B", (), {"read": lambda _self: body})()}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.calls.append(f"put {Key}")
        if self.fail_put:
            raise self._err("AccessDenied", "PutObject")
        self.objects[(Bucket, Key)] = Body

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000):
        self.calls.append(f"list {Prefix}")
        if self.fail_list:
            raise self._err("AccessDenied", "ListObjectsV2")
        keys = sorted(k for b, k in self.objects if b == Bucket and k.startswith(Prefix))[:MaxKeys]
        return {"KeyCount": len(keys), "Contents": [{"Key": k} for k in keys]}

    def copy_object(self, Bucket, Key, CopySource):
        self.calls.append(f"copy {CopySource['Key']} -> {Key}")
        self.objects[(Bucket, Key)] = self.objects[(CopySource["Bucket"], CopySource["Key"])]

    def text(self, key):
        return self.objects[("lake-bucket", key)].decode("utf-8")


@pytest.fixture()
def s3(monkeypatch, state_dir):
    fake = FakeS3()
    monkeypatch.setenv("DASHBOARD_STATE_S3", URL)
    monkeypatch.setattr(S, "s3_client", lambda: fake)
    return fake


def _rule(name="R"):
    return {"id": S.new_id(), "name": name, "kpi": "churn_rate", "op": ">", "threshold": 0.05, "on": "latest",
            "enabled": True}


# ---------------------------------------------------------------- round trips, keys, nothing local
def test_every_tool_round_trips_through_s3(s3, state_dir):
    S.save("board", POPULATED["board"])
    assert targets.save_target({"name": "Rev", "kpi": "revenue", "value": 10, "from": "2026-07-01",
                                "to": "2026-07-31"}) is None
    assert watch.save_rule(_rule()) is None
    F.state_store.update_views(F.Path(F.SAVED_VIEWS), lambda v: v.__setitem__("Mine", {"p": "90d"}))
    assert [p["id"] for p in board.load()] == ["pin1", "pin2"]
    assert [t["name"] for t in targets.load()] == ["Rev"] and len(watch.load()) == 1
    assert F.load_saved_views() == {"Mine": {"p": "90d"}}
    assert sorted(k for _b, k in s3.objects) == [f"dashboard-state/dev/{n}.json" for n in
                                                 ("board", "saved_views", "targets", "watch_rules")]
    assert json.loads(s3.text("dashboard-state/dev/board.json"))["schema_version"] == S.SCHEMA_VERSION
    assert list(state_dir.iterdir()) == []                    # nothing written on the local disk


def test_without_the_variable_local_files_and_no_s3(monkeypatch, state_dir):
    def boom():
        raise AssertionError("S3 must not be used without DASHBOARD_STATE_S3")
    monkeypatch.setattr(S, "s3_client", boom)
    S.save("board", POPULATED["board"])
    assert (state_dir / "board.json").exists() and len(board.load()) == 2


# ---------------------------------------------------------------- broken / unreadable / unwritable
@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe garbage", b'{"schema_version": 99, "items": []}',
                                     b'["a list"]'])
def test_broken_object_is_copied_aside_and_reset(s3, content):
    s3.objects[("lake-bucket", "dashboard-state/dev/targets.json")] = content
    assert targets.load() == []
    broken = [k for _b, k in s3.objects if ".broken-" in k]
    assert len(broken) == 1 and broken[0].startswith("dashboard-state/dev/targets.json.broken-")
    assert s3.objects[("lake-bucket", broken[0])] == content                     # the original bytes are kept
    assert json.loads(s3.text("dashboard-state/dev/targets.json")) == {"schema_version": 1, "items": []}
    assert "could not be read" in S.last_warning("targets")
    assert targets.load() == [] and len([k for _b, k in s3.objects if ".broken-" in k]) == 1   # only once


def test_read_error_shows_nothing_and_never_overwrites(s3):
    S.save("watch_rules", [_rule("Keep me")])
    before = s3.text("dashboard-state/dev/watch_rules.json")
    s3.fail_get = "AccessDenied"
    assert watch.load() == [] and "AccessDenied" in S.last_warning("watch_rules")
    assert watch.save_rule(_rule("New")) is None                                 # the page does not crash ...
    s3.fail_get = None
    assert s3.text("dashboard-state/dev/watch_rules.json") == before             # ... and nothing was overwritten
    assert [r["name"] for r in watch.load()] == ["Keep me"]


def test_missing_object_with_the_real_task_role_is_empty_not_an_error(s3):
    """First use in the AWS copy: no targets.json yet, S3 answers AccessDenied; the listing shows it is missing."""
    assert targets.load() == [] and "list dashboard-state/dev/targets.json" in s3.calls
    assert targets.save_target({"name": "First", "kpi": "revenue", "value": 1, "from": "2026-07-01",
                                "to": "2026-07-31"}) is None
    assert [t["name"] for t in targets.load()] == ["First"]
    s3.like_task_role = False                                                   # plain NoSuchKey works too
    assert watch.load() == []


def test_denied_and_listing_fails_counts_as_existing(s3):
    s3.fail_list = True                                                         # in doubt: never save over it
    assert board.load() == [] and "AccessDenied" in S.last_warning("board")
    S.update("board", board.validate, lambda items: items.append(POPULATED["board"][0]))
    assert ("lake-bucket", "dashboard-state/dev/board.json") not in s3.objects


def test_write_error_is_a_warning_not_a_crash(s3):
    s3.fail_put = True
    assert S.save("board", POPULATED["board"]) is False
    assert "could not be saved" in S.last_warning("board")


def test_bad_variable_is_a_warning(monkeypatch, state_dir):
    monkeypatch.setenv("DASHBOARD_STATE_S3", "not-an-s3-url")
    assert board.load() == [] and "DASHBOARD_STATE_S3" in S.last_warning("board")
    assert S.save("board", POPULATED["board"]) is False                          # never raises, never writes
    assert S.update("board", board.validate, lambda items: items.append(POPULATED["board"][0])) == []
    assert list(state_dir.iterdir()) == []


def test_saved_views_broken_in_s3(s3):
    s3.objects[("lake-bucket", "dashboard-state/dev/saved_views.json")] = b"[1, 2]"
    assert F.load_saved_views() == {}
    assert s3.text("dashboard-state/dev/saved_views.json") == "{}"
    assert any(".broken-" in k for _b, k in s3.objects)


def test_saved_views_local_format_unchanged(state_dir):
    path = F.Path(F.SAVED_VIEWS)
    F.state_store.update_views(path, lambda v: v.__setitem__("B", {"g": "month"}))
    F.state_store.update_views(path, lambda v: v.__setitem__("A", {"p": "all"}))
    assert json.loads(path.read_text(encoding="utf-8")) == {"A": {"p": "all"}, "B": {"g": "month"}}   # plain dict


# ---------------------------------------------------------------- the app with S3 state
def test_every_tool_page_renders_with_s3_state(s3):
    for name, items in POPULATED.items():
        S.save(name, json.loads(json.dumps(items)))
    at = AppTest.from_file(str(F.DASHBOARD_DIR / "app.py"), default_timeout=180)
    at.run()
    for page in ("views/01_overview.py", "views/12_my_board.py", "views/14_targets.py", "views/15_watch_rules.py"):
        at.switch_page(page)
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])
    assert any(c.startswith("get dashboard-state/dev/") for c in s3.calls)


def test_windows_file_lock_is_retried(state_dir, monkeypatch):
    """os.replace can fail for a moment on Windows (antivirus / indexer): the save retries instead of losing it."""
    real, fails = S.os.replace, [PermissionError("locked"), PermissionError("locked")]

    def flaky(src, dst):
        if fails:
            raise fails.pop(0)
        real(src, dst)
    monkeypatch.setattr(S.os, "replace", flaky)
    S.save("board", POPULATED["board"])
    assert not fails and len(board.load()) == 2
