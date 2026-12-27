"""The shared "Refresh data from Athena": ONE background job for the whole server process (v1.3.6).

Before v1.3.6 the refresh ran inside the clicking viewer's script. A reload, a closed tab or a page change ended that
session; Streamlit stopped its script at the next screen update and the refresh died half-way: no new data, no
cooldown, no message. Now the button only STARTS a plain background thread that belongs to no browser session:

  state     "checking" (the "anything new?" check) -> "refreshing" (Athena, n of N) -> "done" | "failed"
  status    the same for every viewer (one container, one data copy); the sidebar redraws it every 5 s while it runs
  done      the new files are swapped in together and refreshed_at is updated (the cooldown starts) - or "up to date"
  failed    the old data is kept and the reason is recorded
  stalled   no progress for DASHBOARD_REFRESH_STALL seconds (default 20 min) -> marked failed, the button works again;
            if that job finishes later anyway it throws its files away (it is no longer the current job)

The job lives in a small registry in sys.modules (not in this module): app.py's reload guard re-imports our modules
after a code change on disk, and that must not forget a running job.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import threading
import types
import uuid
from typing import Callable

RUNNING = ("checking", "refreshing")
DEFAULT_STALL = 1200
_KEY = "_acmeplus_dashboard_refresh_job"


def _registry() -> types.ModuleType:
    reg = sys.modules.get(_KEY)
    if reg is None:
        reg = types.ModuleType(_KEY)
        reg.lock = threading.Lock()
        reg.job = None
        sys.modules[_KEY] = reg
    return reg


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def stall_seconds() -> int:
    try:
        return max(1, int(os.environ.get("DASHBOARD_REFRESH_STALL") or DEFAULT_STALL))
    except ValueError:
        return DEFAULT_STALL


def current(now: dt.datetime | None = None) -> dict | None:
    """A copy of the latest job (None = no refresh since the server started). A running job without progress for
    stall_seconds() is marked failed here, so the button works again."""
    reg = _registry()
    with reg.lock:
        job = reg.job
        if job is None:
            return None
        now = now or _now()
        if job["state"] in RUNNING and (now - job["progress_at"]).total_seconds() > stall_seconds():
            job.update(state="failed", finished_at=now,
                       error=f"no progress for {stall_seconds() // 60} min: marked failed")
        return dict(job)


def is_running() -> bool:
    job = current()
    return bool(job and job["state"] in RUNNING)


def _is_current(job_id: str) -> bool:
    """True while `job_id` is the current job and still running (a stalled or replaced job must not swap files)."""
    reg = _registry()
    with reg.lock:
        return bool(reg.job and reg.job["id"] == job_id and reg.job["state"] in RUNNING)


def _update(job_id: str, **fields) -> None:
    reg = _registry()
    with reg.lock:
        if reg.job and reg.job["id"] == job_id and reg.job["state"] in RUNNING:
            reg.job.update(fields)


def summarize(r: dict) -> dict:
    """The part of sync.smart_refresh's result the viewers need (no manifest)."""
    m = r.get("manifest") or {}
    changed = list(r.get("changed") or [])
    failed = [k for k in changed if (m.get("datasets", {}).get(k) or {}).get("status") != "ok"]
    return {"action": r.get("action"), "total": r.get("total"), "changed": len(changed),
            "refreshed": len(changed) - len(failed), "failed": failed, "reason": r.get("reason"),
            "check_seconds": r.get("check_seconds"), "lake_changed_at": r.get("lake_changed_at"),
            "bytes": int(m.get("last_bytes_scanned") or 0) if r.get("action") != "up_to_date" else 0}


def start(settings, runner: Callable | None = None) -> bool:
    """Start the shared refresh in the background. False when one is already running (one at a time).
    runner(settings, progress=..., commit=...) defaults to sync.smart_refresh."""
    reg = _registry()
    now = _now()
    current(now)                                             # marks a stalled job failed first
    with reg.lock:
        if reg.job and reg.job["state"] in RUNNING:
            return False
        job_id = uuid.uuid4().hex[:12]
        reg.job = {"id": job_id, "state": "checking", "started_at": now, "progress_at": now, "done": 0,
                   "total": None, "result": None, "error": None, "finished_at": None}
    if runner is None:
        import sync
        runner = sync.smart_refresh
    threading.Thread(target=_work, args=(job_id, settings, runner), name=f"dashboard-refresh-{job_id}",
                     daemon=True).start()
    return True


def _work(job_id: str, settings, runner: Callable) -> None:
    """Runs in the background thread: no Streamlit calls here, only the shared job record."""
    def progress(i, n, name, info):
        _update(job_id, state="refreshing", done=i, total=n, progress_at=_now(), last=name)

    try:
        r = runner(settings, progress=progress, commit=lambda: _is_current(job_id))
        _update(job_id, state="done", result=summarize(r), finished_at=_now())
    except BaseException as e:  # noqa: BLE001 - recorded for the viewers, never raised into a session
        from lib import hosting
        _update(job_id, state="failed", error=hosting.short(f"{type(e).__name__}: {e}", 300), finished_at=_now())


def wait(timeout: float = 30.0) -> dict | None:
    """Tests and the CLI: block until the current job is no longer running (or the timeout)."""
    import time
    end = time.time() + timeout
    while time.time() < end:
        job = current()
        if not job or job["state"] not in RUNNING:
            return job
        time.sleep(0.05)
    return current()


def reset() -> None:
    """Tests only: forget the job (a running thread keeps going but can no longer swap files)."""
    reg = _registry()
    with reg.lock:
        reg.job = None
