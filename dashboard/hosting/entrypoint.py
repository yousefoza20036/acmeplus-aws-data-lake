"""Container start (dashboard/Dockerfile). Never crash-loops: Streamlit is ALWAYS started at the end.

  DASHBOARD_HOSTED=1   1) run dashboard/sync.py once (default AWS credential chain = ECS task role, no profile),
                          with a time limit (DASHBOARD_SYNC_TIMEOUT, default 900 s); sync.py prints one line per table
                       2) write dashboard/data/sync_status.json ({"ok", "reason", "seconds", "failed"}); the app shows
                          "LIVE DATA NOT LOADED — showing demo data" on every page when no live data was loaded
                       3) exec Streamlit (it becomes the main process and gets the stop signal from ECS)
  otherwise            just exec Streamlit (e.g. the demo smoke test in pr.yml)
  DASHBOARD_PUBLIC_URL (https://<id>.cloudfront.net) is passed to Streamlit as the allowed origin of its live connection
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DASH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DASH))

from lib import hosting  # noqa: E402
from lib.config import load_settings  # noqa: E402

DEFAULT_TIMEOUT = 900


def log(msg: str) -> None:
    print(f"[entrypoint] {msg}", flush=True)


def run_sync(timeout: int, cmd: list[str] | None = None) -> dict:
    """Run the sync in a child process (so a stuck Athena call can be stopped) and describe the result."""
    t0 = time.time()
    cmd = cmd or [sys.executable, "-u", str(DASH / "sync.py")]
    try:
        r = subprocess.run(cmd, timeout=timeout, cwd=str(DASH.parent))
        ok, reason = r.returncode == 0, ("" if r.returncode == 0 else f"sync.py ended with code {r.returncode}")
    except subprocess.TimeoutExpired:
        ok, reason = False, f"the sync took longer than {timeout} s and was stopped"
    except Exception as e:                                    # never stop the container start
        ok, reason = False, f"{type(e).__name__}: {e}"
    errors = failed_tables()
    status = {"ok": ok, "reason": reason, "seconds": round(time.time() - t0, 1), "failed": sorted(errors),
              "errors": errors}
    if errors and not reason:
        status["reason"] = f"{len(errors)} table(s) failed"
    for name, err in errors.items():                          # in the CloudWatch log, one line per table
        log(f"table {name} did not load: {err}")
    return status


def failed_tables() -> dict[str, str]:
    """{table: error} for the tables the manifest marks as failed (empty when there is no manifest)."""
    try:
        m = json.loads((load_settings().data_dir / "manifest.json").read_text(encoding="utf-8"))
        return {k: str(v.get("error") or "unknown error") for k, v in sorted((m.get("datasets") or {}).items())
                if v.get("status") != "ok"}
    except Exception:
        return {}


def streamlit_cmd() -> list[str]:
    """Streamlit, plus the public address as an allowed origin when set (DASHBOARD_PUBLIC_URL, the CloudFront link).
    Behind CloudFront the app sees the load balancer's name as Host while the browser says *.cloudfront.net:
    without this Streamlit refuses the live connection (403) and every page freezes."""
    cmd = [sys.executable, "-m", "streamlit", "run", str(DASH / "app.py")]
    url = os.environ.get("DASHBOARD_PUBLIC_URL", "").strip().rstrip("/")
    if re.fullmatch(r"https://[a-z0-9.-]+", url):
        cmd += ["--server.corsAllowedOrigins", url]
    elif url:
        log(f"ignored DASHBOARD_PUBLIC_URL (not https://<host>): {url!r}")
    return cmd


def main() -> None:
    if hosting.is_hosted():
        try:
            timeout = int(os.environ.get("DASHBOARD_SYNC_TIMEOUT") or DEFAULT_TIMEOUT)
        except ValueError:
            timeout = DEFAULT_TIMEOUT
        log(f"hosted: start-up sync (time limit {timeout} s)")
        status = run_sync(timeout)
        hosting.write_status(status)
        if status["ok"]:
            log(f"sync done in {status['seconds']} s")
        else:
            log(f"{hosting.NOT_LOADED}: {status['reason']} (after {status['seconds']} s)")
    log("starting Streamlit on port 8501")
    cmd = streamlit_cmd()
    os.chdir(DASH.parent)                                     # .streamlit/config.toml is read from here
    os.execv(cmd[0], cmd)


if __name__ == "__main__":
    main()
