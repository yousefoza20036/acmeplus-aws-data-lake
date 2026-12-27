"""Filter state: ONE source of truth.

  st.session_state["fs"]   the store (a plain dict). Everything reads it; only these functions write it.
  widgets (lib/filterbar)  are FILLED from the store at the start of every run and WRITE BACK through on_change.
  URL (st.query_params)    is only a COPY of the store, read once when a browser session starts.
  Reset all                rebuilds the store from the defaults, writes the default URL, then st.rerun().

The store never holds dates computed from a preset: resolve() turns it into the state dict that
lib/sql.build_where uses (date_from, date_to, dims, ranges, dq, cross, ...). URL values are checked against
the discovered columns / values; anything unknown is dropped.
"""
from __future__ import annotations

import copy
import datetime as dt
import os
from pathlib import Path

import streamlit as st

from lib import state_store, themeswitch
from lib.config import DASHBOARD_DIR

PRESETS = {"all": "All", "7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days", "mtd": "Month to date",
           "qtd": "Quarter to date", "ytd": "Year to date", "custom": "Custom"}
DEFAULT_PRESET = "all"
GRANS = ["day", "week", "month", "quarter"]
DEFAULT_GRAN = "week"
COMPARES = {"none": "None", "previous": "Previous period", "yoy": "Same period last year"}
DQ_TOGGLES = {  # key -> (label, default)
    "flagged": ("Exclude rows flagged by DQ checks", False),
    "unknown_plan": ("Exclude unknown plans", False),
    "inferred_plan": ("Exclude inferred plans", False),
    "test": ("Include test users", False),
}
# DASHBOARD_SAVED_VIEWS: another file (tests and checks with sample views, never the real one)
SAVED_VIEWS = Path(os.environ.get("DASHBOARD_SAVED_VIEWS") or DASHBOARD_DIR / "saved_views.json")
SEP = "|"
STORE = "fs"


# ---------------------------------------------------------------- the store
def default_store() -> dict:
    return {"preset": DEFAULT_PRESET, "custom": None, "granularity": DEFAULT_GRAN, "compare": "none",
            "dims": {}, "ranges": {}, "dq": {k: d for k, (_l, d) in DQ_TOGGLES.items()},
            "anomalies": False, "hide_partial": False, "cross": []}


def store() -> dict:
    ss = st.session_state
    if STORE not in ss:
        ss[STORE] = default_store()
    return ss[STORE]


def active_dims(fs: dict) -> dict:
    return {c: s for c, s in fs["dims"].items() if s.get("values")}


def active_count(fs: dict) -> int:
    """How many filters change the data (dates / granularity / comparison are not counted)."""
    n = len(active_dims(fs)) + len(fs["ranges"]) + len(fs["cross"])
    n += sum(1 for k, v in fs["dq"].items() if v != DQ_TOGGLES[k][1])
    return n


# ---------------------------------------------------------------- dates
def preset_range(preset: str, lo: dt.date, hi: dt.date, custom=None) -> tuple[dt.date, dt.date]:
    """Range for a preset, anchored on the LAST day that has data (not today)."""
    if preset == "custom" and custom and len(custom) == 2 and custom[0] and custom[1]:
        a, b = sorted(custom)
        return max(a, lo), min(b, hi)
    days = {"7d": 7, "30d": 30, "90d": 90}
    if preset in days:
        start = hi - dt.timedelta(days=days[preset] - 1)
    elif preset == "mtd":
        start = hi.replace(day=1)
    elif preset == "qtd":
        start = dt.date(hi.year, 3 * ((hi.month - 1) // 3) + 1, 1)
    elif preset == "ytd":
        start = dt.date(hi.year, 1, 1)
    else:
        start = lo
    return max(start, lo), hi


def _minus_year(d: dt.date) -> dt.date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:          # 29 February
        return d.replace(year=d.year - 1, day=28)


def compare_range(lo: dt.date, hi: dt.date, mode: str):
    if mode == "previous":
        n = (hi - lo).days + 1
        return lo - dt.timedelta(days=n), lo - dt.timedelta(days=1)
    if mode == "yoy":
        return _minus_year(lo), _minus_year(hi)
    return None


def resolve(fs: dict, bounds: tuple) -> dict:
    """Store -> the state dict the SQL builder and the pages use."""
    lo, hi = bounds
    if lo is None:
        lo = hi = dt.date.today()
    d_from, d_to = preset_range(fs["preset"], lo, hi, fs.get("custom"))
    return {"preset": fs["preset"], "date_from": d_from, "date_to": d_to, "granularity": fs["granularity"],
            "compare": fs["compare"], "dims": copy.deepcopy(active_dims(fs)), "ranges": dict(fs["ranges"]),
            "dq": dict(fs["dq"]), "anomalies": bool(fs["anomalies"]), "hide_partial": bool(fs["hide_partial"]),
            "cross": list(fs["cross"]), "bounds": (lo, hi)}


# ---------------------------------------------------------------- URL <-> store
def state_to_params(state: dict) -> dict[str, str]:
    """Filter state (or store) -> URL parameters. p / g / c are always written, the rest only when set."""
    p = {"p": state["preset"], "g": state["granularity"], "c": state["compare"]}
    if state["preset"] == "custom":
        a, b = (state.get("custom") or (state.get("date_from"), state.get("date_to")))
        if a and b:
            p["from"], p["to"] = str(a), str(b)
    for col, spec in sorted(state["dims"].items()):
        if spec.get("values"):
            p[f"d.{col}"] = SEP.join(str(v) for v in spec["values"])
            if spec.get("mode") == "exclude":
                p[f"x.{col}"] = "1"
    for col, (a, b) in sorted(state["ranges"].items()):
        p[f"r.{col}"] = f"{a}~{b}"
    on = [k for k, v in state["dq"].items() if v != DQ_TOGGLES[k][1]]
    if on:
        p["dq"] = ",".join(sorted(on))
    if state.get("anomalies"):
        p["an"] = "1"
    if state.get("hide_partial"):
        p["hp"] = "1"
    if state.get("cross"):
        p["xf"] = SEP.join(f"{c['col']}:{c['value']}" for c in state["cross"])
    return p


def params_to_store(params: dict, disc: dict) -> dict:
    """URL / saved-view parameters -> a new store. Unknown columns and values are dropped."""
    fs = default_store()
    dims, ranges = disc.get("dims", {}), disc.get("ranges", {})
    if params.get("p") in PRESETS:
        fs["preset"] = params["p"]
    if params.get("g") in GRANS:
        fs["granularity"] = params["g"]
    if params.get("c") in COMPARES:
        fs["compare"] = params["c"]
    try:
        if params.get("from") and params.get("to"):
            fs["custom"] = (dt.date.fromisoformat(str(params["from"])), dt.date.fromisoformat(str(params["to"])))
    except ValueError:
        pass
    if fs["preset"] == "custom" and not fs["custom"]:
        fs["preset"] = DEFAULT_PRESET
    for key, raw in params.items():
        key = str(key)
        if key.startswith("d.") and key[2:] in dims:
            col = key[2:]
            vals = [v for v in str(raw).split(SEP) if v in dims[col]]
            if vals:
                fs["dims"][col] = {"values": vals, "mode": "exclude" if params.get(f"x.{col}") == "1" else "include"}
        elif key.startswith("r.") and key[2:] in ranges:
            col = key[2:]
            try:
                a, b = (float(x) for x in str(raw).split("~"))
                lo, hi = ranges[col]
                if isinstance(lo, int) and isinstance(hi, int):
                    a, b = int(a), int(b)
                rng = (max(lo, min(a, b)), min(hi, max(a, b)))
                if rng != (lo, hi):
                    fs["ranges"][col] = rng
            except (ValueError, TypeError):
                pass
    on = set(str(params.get("dq", "")).split(",")) if params.get("dq") else set()
    for k, (_label, default) in DQ_TOGGLES.items():
        fs["dq"][k] = (not default) if k in on else default
    fs["anomalies"] = params.get("an") == "1"
    fs["hide_partial"] = params.get("hp") == "1"
    for item in str(params.get("xf", "")).split(SEP) if params.get("xf") else []:
        col, _, val = item.partition(":")
        if col in dims and val in dims[col] and not any(c["col"] == col for c in fs["cross"]):
            fs["cross"].append({"col": col, "value": val})
    return fs


def init_from_url(disc: dict) -> None:
    """Once per browser session: the store starts from the URL (a shared link reproduces the view)."""
    if st.session_state.get("_fs_from_url"):
        return
    params = {k: st.query_params.get(k) for k in st.query_params.keys()}
    st.session_state[STORE] = params_to_store(params, disc)
    st.session_state["_fs_from_url"] = True


def write_url(fs: dict) -> None:
    params = {**state_to_params(fs), **themeswitch.url_param()}      # the theme choice stays in the link
    current = {k: st.query_params.get(k) for k in st.query_params.keys()}
    if current != params:
        st.query_params.from_dict(params)


def reset_all() -> None:
    """Every filter back to its default: store, URL and cross-filter. The caller then calls st.rerun()."""
    st.session_state[STORE] = default_store()
    st.session_state["xf_v"] = st.session_state.get("xf_v", 0) + 1
    st.query_params.from_dict({**state_to_params(default_store()), **themeswitch.url_param()})


# ---------------------------------------------------------------- small edits (used as on_click callbacks)
def clear_dim(col: str) -> None:
    store()["dims"].pop(col, None)


def clear_range(col: str) -> None:
    store()["ranges"].pop(col, None)


def clear_dq(k: str) -> None:
    store()["dq"][k] = DQ_TOGGLES[k][1]


def clear_preset() -> None:
    fs = store()
    fs["preset"], fs["custom"] = DEFAULT_PRESET, None


def set_compare(mode: str) -> None:
    store()["compare"] = mode


def add_cross_filter(col: str, value, disc: dict) -> bool:
    value = str(value)
    if col not in disc.get("dims", {}) or value not in disc["dims"][col]:
        return False
    cross = store()["cross"]
    if {"col": col, "value": value} in cross:
        return False
    cross[:] = [c for c in cross if c["col"] != col] + [{"col": col, "value": value}]
    st.session_state["xf_v"] = st.session_state.get("xf_v", 0) + 1
    return True


def cut_cross(i: int) -> None:
    fs = store()
    fs["cross"] = fs["cross"][:i]
    st.session_state["xf_v"] = st.session_state.get("xf_v", 0) + 1


# ---------------------------------------------------------------- saved views (dashboard/saved_views.json, not in Git)
# Stored through lib/state_store (local file, or S3 in the hosted copy; a broken file is kept as *.broken-<time>).
def load_saved_views() -> dict:
    return state_store.load_views(Path(SAVED_VIEWS))


def save_view() -> None:
    name = str(st.session_state.get("w_view_name", "")).strip()[:60]
    if not name:
        return
    params = {**state_to_params(store()), **themeswitch.url_param()}   # a saved view carries the theme too
    state_store.update_views(Path(SAVED_VIEWS), lambda views: views.__setitem__(name, params))
    st.session_state["_view_msg"] = f"Saved view '{name}'."


def load_view(disc: dict) -> None:
    name = st.session_state.get("w_view_pick")
    views = load_saved_views()
    if name in views:
        st.session_state[STORE] = params_to_store(views[name], disc)
        st.session_state["xf_v"] = st.session_state.get("xf_v", 0) + 1
        if themeswitch.PARAM in views[name]:                       # saved with a theme: switch to it
            themeswitch.set_choice(views[name][themeswitch.PARAM])
            st.session_state.pop(themeswitch.WIDGET, None)
        st.session_state["_view_msg"] = f"Loaded view '{name}'."


def delete_view() -> None:
    name = st.session_state.get("w_view_pick")
    if name in load_saved_views():
        state_store.update_views(Path(SAVED_VIEWS), lambda views: views.pop(name, None))
        st.session_state["_view_msg"] = f"Deleted view '{name}'."
