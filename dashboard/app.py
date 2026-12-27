"""Acme Plus web dashboard (Streamlit + DuckDB).

Run from the repo root:   dashboard\\.venv\\Scripts\\python.exe -m streamlit run dashboard/app.py
LIVE data: sidebar -> Data source -> "Refresh data from Athena" (needs the read-only AWS profile).
Otherwise DEMO DATA is shown. Filters live in the bar at the top of every page (lib/filterbar.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import datetime as dt  # noqa: E402
import os  # noqa: E402

import streamlit as st  # noqa: E402

OWN_DIR, VENV_DIR = str(HERE), str(HERE / ".venv")


def _lib_modules() -> dict:
    """Our own modules loaded in this process: lib, lib.*, sync, demo_data ... (files under dashboard/, not .venv)."""
    out = {}
    for n, m in list(sys.modules.items()):
        f = str(getattr(m, "__file__", "") or "")
        if f.startswith(OWN_DIR) and not f.startswith(VENV_DIR) and n != "__main__":
            out[n] = m
    return out


def _mtime(m) -> float | None:
    try:
        return os.path.getmtime(m.__file__)
    except (OSError, TypeError):
        return None


def stamp_lib_modules() -> None:
    """Remember when each loaded file of ours was last changed (the first time we see it)."""
    for m in _lib_modules().values():
        m.__dict__.setdefault("_loaded_mtime", _mtime(m))


def reload_changed_lib_modules() -> list[str]:
    """Streamlit reads every page file fresh on each click but keeps lib/ modules in memory for the life of the
    process. After a `git pull` on a running dashboard the new pages then called the OLD lib code (v1.3.2 bug:
    "evaluate_all() missing 2 required positional arguments", "no attribute 'unit_label'"). So: when any of our
    files changed on disk since it was loaded, drop ALL our modules (they import each other) and this run imports
    the new code. Returns the names of the changed modules (empty = nothing to do)."""
    mods = _lib_modules()
    changed = [n for n, m in mods.items() if "_loaded_mtime" in m.__dict__ and _mtime(m) != m._loaded_mtime]
    if changed:
        for n in mods:
            sys.modules.pop(n, None)
    return changed


_changed_lib = reload_changed_lib_modules()

from lib import data, hosting, localtime, refresher, theme, themeswitch  # noqa: E402
from lib.config import load_settings  # noqa: E402

settings = load_settings()
st.set_page_config(page_title=f"{settings.title} dashboard", page_icon=":material/monitoring:", layout="wide")
theme.inject_css()

PAGES = {
    "Business": [
        ("views/01_overview.py", "Overview", ":material/dashboard:", "overview"),
        ("views/02_revenue.py", "Revenue", ":material/payments:", "revenue"),
        ("views/03_subscribers.py", "Subscribers", ":material/group:", "subscribers"),
        ("views/04_retention.py", "Retention", ":material/grid_on:", "retention"),
        ("views/05_engagement.py", "Engagement", ":material/play_circle:", "engagement"),
        ("views/06_payments.py", "Payments", ":material/credit_card:", "payments"),
        ("views/07_promotions_value.py", "Promotions & value", ":material/sell:", "promotions"),
        ("views/08_app_versions.py", "App versions", ":material/system_update:", "app-versions"),
    ],
    "Trust & tools": [
        ("views/09_data_quality.py", "Data quality", ":material/verified:", "data-quality"),
        ("views/10_kpi_catalog.py", "KPI catalog", ":material/menu_book:", "kpi-catalog"),
        ("views/11_explorer.py", "Explorer", ":material/query_stats:", "explorer"),
    ],
    "Tools": [
        ("views/12_my_board.py", "My board", ":material/push_pin:", "my-board"),
        ("views/14_targets.py", "Targets", ":material/flag:", "targets"),
        ("views/15_watch_rules.py", "Watch rules", ":material/notifications:", "watch-rules"),
    ],
}


def fmt_bytes(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def refresh_message(job: dict, src: data.Source, zone: localtime.Zone) -> str:
    """The line about the LAST shared refresh (lib/refresher job), the same for every viewer."""
    when = localtime.fmt(job.get("finished_at"), zone)
    if job["state"] == "failed":
        return f"Refresh failed: {job.get('error') or 'unknown error'} · {when} — the old data is kept."
    s = job.get("result") or {}
    checked = f"checked in {float(s.get('check_seconds') or 0):.1f} s"
    if s.get("action") == "up_to_date":
        last_day = data.date_bounds(src)[1]
        latest = f"{last_day.day} {last_day:%b %Y}" if last_day else "–"
        return (f"Already up to date — latest data {latest}, last pipeline change "
                f"{localtime.fmt(s.get('lake_changed_at'), zone, date=True)} · {checked}.")
    total, changed = s.get("total") or 0, s.get("changed") or 0
    text = (f"Couldn't check for new data ({s['reason']}): did a full refresh instead. " if s.get("reason") else "")
    text += f"Refreshed {s.get('refreshed', 0)} of {total} datasets · {when} ({fmt_bytes(s.get('bytes'))} scanned in Athena"
    text += f"; the other {total - changed} were already up to date)" if 0 < changed < total else ")"
    text += "" if s.get("reason") else f" · {checked}"
    return text + "." + (f" Failed: {', '.join(s['failed'])}" if s.get("failed") else "")


def refresh_box(has_profile: bool, no_creds: str, src: data.Source, zone: localtime.Zone, polling: bool) -> None:
    """The button + the status of the ONE shared refresh (lib/refresher). Drawn as a fragment: while a refresh runs
    it redraws itself every 5 s (polling=True), not the whole page. The refresh itself runs in the background and
    survives reloads, closed tabs and page changes."""
    import sync
    job = refresher.current()
    running = bool(job and job["state"] in refresher.RUNNING)
    seen = st.session_state.get("_job_seen")
    if job:
        st.session_state["_job_seen"] = (job["id"], job["state"])
    if running != polling or (job and seen and seen[0] == job["id"] and seen[1] in refresher.RUNNING and not running):
        # started (start polling) or finished since this viewer last looked (stop polling, load the new data once)
        if job and not running and job["state"] == "done" and (job["result"] or {}).get("action") != "up_to_date":
            st.session_state["_after_refresh"] = True        # switch "Show demo data instead" off (next run)
        st.rerun()
    wait = hosting.refresh_wait(sync.read_manifest(settings.data_dir))
    next_at = localtime.fmt(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=wait), zone)
    why = (no_creds if not has_profile else
           "A refresh is already running: the new data appears for everyone when it finishes." if running else
           f"Possible again at {next_at} (at most every {hosting.refresh_cooldown() // 60} min, for everyone)."
           if wait else None)
    if st.button("Refresh data from Athena", disabled=bool(why), width="stretch", type="primary", help=why):
        if refresher.start(settings):
            st.session_state["_job_seen"] = (refresher.current()["id"], "checking")
        else:                                                # someone clicked a moment earlier
            st.session_state["_sync_msg"] = "Someone else just started a refresh: the new data appears for everyone."
        st.rerun()
    if running:
        if job["state"] == "checking" or not job.get("total"):
            st.caption(f"Checking for new data… (started {localtime.fmt(job['started_at'], zone)})")
        else:
            share = job["done"] / job["total"]
            st.progress(share, text=f"Refreshing… {job['done']} of {job['total']} ({share:.0%})")
        st.caption("This runs in the background for everyone: you can reload, change page or close the tab.")
    elif has_profile and wait:
        st.caption(f"Next refresh possible at {next_at} (at most every "
                   f"{hosting.refresh_cooldown() // 60} min, for everyone).")
    if job and not running:
        st.caption(refresh_message(job, src, zone))
    if st.session_state.get("_sync_msg"):
        st.caption(st.session_state.pop("_sync_msg"))


def data_panel(src: data.Source) -> None:
    """Sidebar: DEMO / LIVE, freshness, and the Refresh button (the only AWS access)."""
    import sync
    m = src.manifest
    badge = ('<span class="badge badge-live">LIVE</span>' if src.mode == "live"
             else '<span class="badge badge-demo">DEMO DATA</span>')
    zone = localtime.viewer_zone()                   # every time shown in the viewer's own time zone
    refreshed = localtime.fmt(m.get("refreshed_at"), zone, date=True, label=False)
    dq = localtime.fmt(data.dq_freshness(src), zone, date=True, label=False)
    with st.sidebar.expander("Data source", expanded=src.mode == "demo", icon=":material/database:"):
        st.markdown(f"Data {badge}", unsafe_allow_html=True)
        st.caption(f"Refreshed {refreshed} · last DQ run {dq} ({zone.label})")
        if data.live_available(settings):
            st.toggle("Show demo data instead", key="force_demo")
        has_profile = sync.profile_available(settings)
        allowed = hosting.refresh_allowed()              # DASHBOARD_ALLOW_REFRESH=0: no Refresh button at all
        no_creds = ("No AWS credentials in this container." if hosting.is_hosted()
                    else f"AWS profile '{settings.profile}' not found on this PC (see README, 'Web dashboard').")
        if allowed:
            polling = refresher.is_running()
            st.fragment(refresh_box, run_every=5 if polling else None)(has_profile, no_creds, src, zone, polling)
        if not has_profile and not hosting.is_hosted():
            st.caption(f"No AWS profile '{settings.profile}' here, so the dashboard shows **demo data**. "
                       f"Set `{settings.profile_env}` or create that profile to load live data.")
        if hosting.is_hosted() and not allowed:
            st.caption("Refresh is switched off in this copy: data is loaded once when it opens.")
        if src.mode == "live":
            st.caption(f"Last scan {fmt_bytes(m.get('last_bytes_scanned', 0))}")


# ---------------------------------------------------------------- run
# After a refresh, show the new live data: the "Show demo data instead" switch can only be changed BEFORE it is drawn
# (changing it after a refresh raised "cannot be modified after the widget is instantiated" -> "Refresh failed").
if st.session_state.pop("_after_refresh", False):
    st.session_state["force_demo"] = False
src = data.pick_source(settings, prefer_demo=st.session_state.get("force_demo", False))
st.session_state["_app"] = {"settings": settings, "src": src, "disc": data.discover(src, settings),
                            "bounds": data.date_bounds(src), "common": data.common_bounds(src)}

pages = {section: [st.Page(path, title=title, icon=icon, url_path=url, default=(url == "overview"))
                   for path, title, icon, url in items] for section, items in PAGES.items()}
nav = st.navigation(pages, position="sidebar", expanded=True)
st.sidebar.markdown(f"### {settings.title}")
themeswitch.switch()                             # Light / Dark / System, kept in the link (?theme=)
data_panel(src)
_banner = hosting.banner("live" if hosting.live_possible(settings) else "demo", hosting.sync_status())
if _banner:                                      # hosted copy only: the start-up sync did not (fully) work
    (st.error if _banner[0] == "error" else st.warning)(_banner[1], icon=":material/cloud_off:")
if _changed_lib:
    st.toast("The dashboard code was updated on disk: the new version is now loaded.", icon=":material/update:")
try:
    nav.run()
finally:                                     # also after st.stop / st.rerun / a page error
    stamp_lib_modules()

source = "synthetic demo data" if src.mode == "demo" else f"Athena {', '.join(sorted(settings.allowed_databases))}"
st.markdown(f'<div class="classification">Internal · {settings.title} · Source: {source} · amounts in '
            f'{settings.currency}, times in {localtime.label()}</div>', unsafe_allow_html=True)
themeswitch.apply()                              # LAST: keeps the theme in the link after the filters wrote it
