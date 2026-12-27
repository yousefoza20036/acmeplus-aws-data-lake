"""Hosted mode (the AWS copy, see dashboard/docs/hosting_plan.md). Everything here is OFF on a PC.

  DASHBOARD_HOSTED=1          set by the container. Sync uses the default AWS credential chain (ECS task role)
                              instead of a named profile; the app reads the start-up sync result below.
  DASHBOARD_ALLOW_REFRESH=0   hides "Refresh data from Athena" (the stack shows it in both modes since v1.3.4).
  DASHBOARD_REFRESH_COOLDOWN  seconds between two refreshes, for everyone (hosted default 1800 = 30 min; PC: 0).
  (one refresh at a time, in the background, for everyone: lib/refresher.py)
  dashboard/data/sync_status.json   written by hosting/entrypoint.py: {"ok", "reason", "seconds", "failed"}
                                    (another file with DASHBOARD_SYNC_STATUS: the tests use a temp file).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from lib.config import DASHBOARD_DIR

NOT_LOADED = "LIVE DATA NOT LOADED — showing demo data"
HOSTED_COOLDOWN = 1800



def is_hosted() -> bool:
    return os.environ.get("DASHBOARD_HOSTED", "").strip() == "1"


def refresh_allowed() -> bool:
    """Hosted copy: the Refresh button only when not switched off (public mode). On a PC: always."""
    return not is_hosted() or os.environ.get("DASHBOARD_ALLOW_REFRESH", "1").strip() != "0"


def refresh_cooldown() -> int:
    """Seconds between two refreshes (for everyone). Hosted: 30 min by default; on a PC: none."""
    default = HOSTED_COOLDOWN if is_hosted() else 0
    try:
        return max(0, int(os.environ.get("DASHBOARD_REFRESH_COOLDOWN") or default))
    except ValueError:
        return default


def refresh_wait(live_manifest: dict | None, now: dt.datetime | None = None) -> int:
    """Seconds until the next refresh is allowed: cooldown minus the time since the last LIVE load (the manifest's
    refreshed_at). No live load yet (e.g. the start-up sync failed) or no cooldown -> 0: refresh right away."""
    cooldown = refresh_cooldown()
    stamp = (live_manifest or {}).get("refreshed_at")
    if not cooldown or not stamp:
        return 0
    try:
        last = dt.datetime.fromisoformat(str(stamp))
    except ValueError:
        return 0
    if last.tzinfo is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    now = now or dt.datetime.now(dt.timezone.utc)
    return max(0, int(cooldown - (now - last).total_seconds()))


def status_file() -> Path:
    return Path(os.environ.get("DASHBOARD_SYNC_STATUS") or DASHBOARD_DIR / "data" / "sync_status.json")


def write_status(status: dict, path: Path | None = None) -> None:
    path = Path(path or status_file())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def sync_status(path: Path | None = None) -> dict | None:
    """The start-up sync result, or None (not hosted, or no file yet). Never raises."""
    if not is_hosted():
        return None
    try:
        data = json.loads(Path(path or status_file()).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"ok": False, "reason": "unreadable sync status"}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"ok": False, "reason": "unreadable sync status"}


def live_possible(settings) -> bool:
    """Can this copy show live data (synced files exist and demo is not forced)? Decides red vs orange banner."""
    from lib import data
    return data.live_available(settings) and os.environ.get("DASHBOARD_DEMO", "") != "1"


def short(error: str, limit: int = 160) -> str:
    """The useful start of an Athena / S3 error, without request IDs:
    'PERMISSION_DENIED: … not authorized to perform: s3:ListBucket …'."""
    text = " ".join(str(error).split())
    text = text.split(" (Service:", 1)[0]                   # drop the request IDs
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def banner(mode: str, status: dict | None) -> tuple[str, str] | None:
    """(kind, text) to show on every page, or None. mode: "live" when live data can be shown, else "demo".
    kind: "error" (no live data: demo shown) or "warning" (live, but some tables failed)."""
    if not is_hosted():
        return None
    reason = str((status or {}).get("reason") or "the start-up sync did not run")
    if mode != "live":
        return "error", f"{NOT_LOADED}. Reason: {reason}"
    failed = (status or {}).get("failed") or []
    if failed:
        errors = (status or {}).get("errors") or {}
        parts = [f"{name} ({short(errors[name])})" if errors.get(name) else str(name) for name in failed]
        return "warning", (f"Live data loaded, but {len(failed)} table{'s' if len(failed) != 1 else ''} did not load: "
                           + "; ".join(parts))
    return None
