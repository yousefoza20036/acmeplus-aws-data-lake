"""Small JSON files for the v1.3 tools: dashboard/state/{board,targets,watch_rules}.json (not in Git).

  format    {"schema_version": 1, "items": [ ... ]}
  load      missing file -> [] · unreadable / wrong shape / newer version -> the file is renamed to
            <name>.json.broken-<timestamp>, a warning is shown and the tool starts empty (never raises)
            every item goes through the feature's validator: bad items are dropped, unknown keys ignored
  save      temp file + os.replace (atomic), under ONE lock for the whole process: several viewers of the same
            `streamlit run` can save at the same time without losing an edit (update() = load + change + save
            inside the lock). Two separate streamlit processes on one folder are not locked against each other.
Folder: DASHBOARD_STATE_DIR (tests use a temp folder) or dashboard/state/.
Hosted copy only: DASHBOARD_STATE_S3=s3://<bucket>/<prefix>/ keeps the same documents as S3 objects instead
(same format, checks and lock; a broken object is copied to <name>.json.broken-<time> and reset to empty).
Saved views (lib/filters.py) use the same storage: load_views / update_views.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from lib.config import DASHBOARD_DIR

SCHEMA_VERSION = 1
NAMES = ("board", "targets", "watch_rules")
_LOCK = threading.RLock()
_last_warning: dict[str, str] = {}

Validator = Callable[[dict], "dict | None"]


S3_ENV = "DASHBOARD_STATE_S3"            # s3://<bucket>/<prefix>/  (hosted copy only; never set on a PC)
SAVED_VIEWS = "saved_views"
_S3: dict = {}


class StateReadError(Exception):
    """The document exists (or may exist) but could not be read, e.g. S3 AccessDenied / network: never overwrite it."""


def state_dir() -> Path:
    return Path(os.environ.get("DASHBOARD_STATE_DIR") or DASHBOARD_DIR / "state")


def path(name: str) -> Path:
    if name not in NAMES:
        raise ValueError(f"unknown state file {name!r}")
    return state_dir() / f"{name}.json"


def s3_url() -> str | None:
    return os.environ.get(S3_ENV, "").strip() or None


def s3_client():
    """One boto3 S3 client per process (default credential chain = the ECS task role). Tests replace this function."""
    if "client" not in _S3:
        import boto3

        from lib.config import load_settings
        _S3["client"] = boto3.client("s3", region_name=load_settings().region)
    return _S3["client"]


def _replace(src: Path, dst: Path, tries: int = 10) -> None:
    """os.replace, retried briefly on PermissionError: on Windows a file just written can be held for a moment
    (antivirus, search indexer), which once made one of 20 parallel saves fail."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05 * (i + 1))


class _Doc:
    """Where one JSON document lives: a local file (default) or, with DASHBOARD_STATE_S3, the S3 object
    <prefix><file name>. Same names in both places: board.json, targets.json, watch_rules.json, saved_views.json."""

    def __init__(self, local: Path):
        self.local = Path(local)
        self.bucket = self.key = self.error = None
        url = s3_url()
        if url and (not url.startswith("s3://") or "/" not in url[5:] or not url[5:].split("/", 1)[0]):
            self.bucket, self.error = "?", f"{S3_ENV} must look like s3://bucket/prefix/"   # read: warning, never save
        elif url:
            self.bucket, prefix = url[5:].split("/", 1)
            prefix = prefix.strip("/")
            self.key = f"{prefix}/{self.local.name}" if prefix else self.local.name

    @property
    def label(self) -> str:
        return self.local.name if self.bucket is None else f"s3://{self.bucket}/{self.key}"

    def read(self) -> str | None:
        """The text, or None when the document does not exist. Raises ValueError (bad bytes) or StateReadError."""
        if self.bucket is None:
            return self.local.read_text(encoding="utf-8") if self.local.exists() else None
        if self.error:
            raise StateReadError(self.error)
        try:
            body = s3_client().get_object(Bucket=self.bucket, Key=self.key)["Body"].read()
        except Exception as e:
            code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code") or type(e).__name__
            if code in ("NoSuchKey", "404", "NotFound"):
                return None
            if code in ("AccessDenied", "403") and not self._exists():
                return None      # S3 says AccessDenied (not NoSuchKey) for a missing object when the role may only
                                 # list its own prefix: the listing shows it does not exist yet (e.g. first save)
            raise StateReadError(code) from e
        return body.decode("utf-8")

    def _exists(self) -> bool:
        """Does the object exist? Asked with a listing of exactly its key (allowed by the prefix-limited ListBucket).
        Any doubt (the listing fails too) counts as "exists", so nothing is ever saved over an unreadable object."""
        try:
            r = s3_client().list_objects_v2(Bucket=self.bucket, Prefix=self.key, MaxKeys=1)
            return any(o.get("Key") == self.key for o in r.get("Contents", []))
        except Exception:
            return True

    def write(self, text: str) -> None:
        if self.bucket is None:
            self.local.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.local.with_name(f"{self.local.name}.tmp-{os.getpid()}-{threading.get_ident()}")
            tmp.write_text(text, encoding="utf-8")
            _replace(tmp, self.local)                         # atomic on one disk
        else:                                                 # one PUT replaces the whole object (atomic in S3)
            if self.error:
                raise ValueError(self.error)
            s3_client().put_object(Bucket=self.bucket, Key=self.key, Body=text.encode("utf-8"),
                                   ContentType="application/json")

    def quarantine(self, empty_text: str) -> str | None:
        """Keep the unreadable document as <name>.broken-<time>; afterwards the document is missing (local) or empty
        (S3: copy + overwrite the original with an empty document, so only Get + Put rights are needed)."""
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        broken = f"{self.local.name}.broken-{stamp}"
        try:
            if self.bucket is None:
                os.replace(self.local, self.local.with_name(broken))
            else:
                s3_client().copy_object(Bucket=self.bucket, Key=f"{self.key}.broken-{stamp}",
                                        CopySource={"Bucket": self.bucket, "Key": self.key})
                self.write(empty_text)
            return broken
        except Exception:
            return None


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _warn(name: str, msg: str) -> None:
    _last_warning[name] = msg
    try:                                     # outside a Streamlit run (unit tests) this is a no-op
        import streamlit as st
        st.warning(msg, icon=":material/warning:")
    except Exception:
        pass


def last_warning(name: str) -> str | None:
    return _last_warning.get(name)


def _quarantine(doc: _Doc, name: str, why: str, empty_text: str) -> None:
    broken = doc.quarantine(empty_text)
    where = f"It was saved as {broken} and" if broken else "It could not be renamed and"
    _warn(name, f"{doc.local.name} could not be read ({why}). {where} {name.replace('_', ' ')} starts empty.")


def _read_json(doc: _Doc, name: str, empty_text: str) -> tuple[object, bool]:
    """(parsed JSON or None, writable). Bad bytes / bad JSON -> quarantined, (None, True).
    Read error (S3) -> warning, (None, False): the caller must not save over a document it could not see."""
    try:
        text = doc.read()
    except StateReadError as e:
        _warn(name, f"{doc.label} could not be read ({e}). {name.replace('_', ' ').capitalize()} shows nothing "
                    "for now, and nothing is saved until it can be read again.")
        return None, False
    except (OSError, ValueError) as e:
        _quarantine(doc, name, type(e).__name__, empty_text)
        return None, True
    if text is None:
        return None, True
    try:
        return json.loads(text), True
    except ValueError as e:
        _quarantine(doc, name, type(e).__name__, empty_text)
        return None, True


def _empty_state() -> str:
    return json.dumps({"schema_version": SCHEMA_VERSION, "items": []}, indent=2)


def _load(name: str, validate: Validator) -> tuple[list[dict], bool]:
    """(valid items, writable)."""
    doc = _Doc(path(name))
    with _LOCK:
        raw, writable = _read_json(doc, name, _empty_state())
        if raw is None:
            return [], writable
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
            _quarantine(doc, name, "unexpected format", _empty_state())
            return [], True
        ver = raw.get("schema_version")
        if not isinstance(ver, int) or ver > SCHEMA_VERSION or ver < 1:
            _quarantine(doc, name, f"schema_version {ver!r}", _empty_state())
            return [], True
        out = []
        for item in raw["items"]:
            try:
                clean = validate(item) if isinstance(item, dict) else None
            except Exception:                # a validator must never crash the page
                clean = None
            if clean is not None:
                out.append(clean)
        dropped = len(raw["items"]) - len(out)
        if dropped:
            _warn(name, f"{doc.local.name}: {dropped} invalid entr{'y was' if dropped == 1 else 'ies were'} skipped.")
        return out, True


def load(name: str, validate: Validator) -> list[dict]:
    """The valid items of one state document (never raises)."""
    return _load(name, validate)[0]


def _write(doc: _Doc, name: str, text: str) -> bool:
    try:
        doc.write(text)
        return True
    except Exception as e:
        if doc.bucket is None:
            raise                             # a local disk error is a real problem: show it, as before
        _warn(name, f"{doc.label} could not be saved ({type(e).__name__}). Your last change is not stored.")
        return False


def save(name: str, items: list[dict]) -> bool:
    """Write the whole document. Hosted: False (with a warning) when S3 refused it."""
    with _LOCK:
        return _write(_Doc(path(name)), name,
                      json.dumps({"schema_version": SCHEMA_VERSION, "items": items}, indent=2, ensure_ascii=False))


def update(name: str, validate: Validator, change: Callable[[list[dict]], "list[dict] | None"]) -> list[dict]:
    """Load, change, save as one step under the lock. `change` edits the list in place or returns a new one.
    Nothing is saved when the document could not be read (it would overwrite entries nobody could see)."""
    with _LOCK:
        items, writable = _load(name, validate)
        if not writable:
            return items
        res = change(items)
        items = items if res is None else res
        save(name, items)
        return items


# ---------------------------------------------------------------- saved views (lib/filters.py)
# Same place rules (local DASHBOARD_SAVED_VIEWS / dashboard/saved_views.json, or S3 <prefix>saved_views.json), same
# broken-file handling and lock. The format stays as it always was: {"view name": {url param: value}}.
def _load_views(local: Path) -> tuple[dict, bool]:
    doc = _Doc(local)
    with _LOCK:
        raw, writable = _read_json(doc, SAVED_VIEWS, "{}")
        if raw is None:
            return {}, writable
        if not isinstance(raw, dict):
            _quarantine(doc, SAVED_VIEWS, "unexpected format", "{}")
            return {}, True
        return {str(k): {str(a): str(b) for a, b in v.items()} for k, v in raw.items() if isinstance(v, dict)}, True


def load_views(local: Path) -> dict:
    return _load_views(local)[0]


def update_views(local: Path, change: Callable[[dict], None]) -> dict:
    """Load, change (in place), save under the lock; nothing is saved when the views could not be read."""
    with _LOCK:
        views, writable = _load_views(local)
        if writable:
            change(views)
            _write(_Doc(local), SAVED_VIEWS, json.dumps(views, indent=2, sort_keys=True))
        return views


# ---------------------------------------------------------------- small validators shared by the features
def clean_text(v, max_len: int) -> str | None:
    if not isinstance(v, str):
        return None
    v = v.strip()
    return v[:max_len] if v else None


def clean_float(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def clean_id(v) -> str | None:
    return v if isinstance(v, str) and 1 <= len(v) <= 32 and v.isalnum() else None
