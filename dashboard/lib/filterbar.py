"""The top filter bar (every page).

  row 1  date range · granularity · compare · Chart options · Saved views · Reset all
  row 2  one popover per GROUP (semantic.yaml "group:"), with an active-count badge, e.g. "Payment (2)",
         plus "Data quality" and "Numbers"; inside: search, Select all / Clear, Include only / Exclude
  row 3  active-filter chips (✕ removes only that filter), cross-filter breadcrumb, context line

Widgets are filled FROM the store (lib/filters) at the start of every run and write BACK through on_change,
so the store is the only truth. Filters the current page's data cannot use are greyed out with a tooltip.
"""
from __future__ import annotations

import datetime as dt
import html

import streamlit as st

from lib import filters as F
from lib.config import Settings

MODES = ["Include only", "Exclude"]


# ---------------------------------------------------------------- widget <-> store
def _changed(key: str) -> None:
    """on_change of every filter widget: copy the widget value into the store."""
    fs, ss = F.store(), st.session_state
    v = ss.get(key)
    if key == "w_preset":
        fs["preset"] = v or F.DEFAULT_PRESET
        if fs["preset"] != "custom":
            fs["custom"] = None
    elif key == "w_custom":
        if isinstance(v, (tuple, list)) and len(v) == 2 and all(v):
            fs["custom"] = (v[0], v[1])
    elif key == "w_gran":
        fs["granularity"] = v or F.DEFAULT_GRAN
    elif key == "w_cmp":
        fs["compare"] = v or "none"
    elif key == "w_anom":
        fs["anomalies"] = bool(v)
    elif key == "w_hide_partial":
        fs["hide_partial"] = bool(v)
    elif key.startswith("w_dim_"):
        col = key[6:]
        mode = fs["dims"].get(col, {}).get("mode", "include")
        if v:
            fs["dims"][col] = {"values": list(v), "mode": mode}
        else:
            fs["dims"].pop(col, None)
    elif key.startswith("w_mode_"):
        col = key[7:]
        if col in fs["dims"]:
            fs["dims"][col]["mode"] = "exclude" if v == "Exclude" else "include"
    elif key.startswith("w_rng_"):
        col = key[6:]
        full = tuple(ss.get("_rng_defaults", {}).get(col, ()))
        if v is None or tuple(v) == full:
            fs["ranges"].pop(col, None)
        else:
            fs["ranges"][col] = tuple(v)
    elif key.startswith("w_dq_"):
        fs["dq"][key[5:]] = bool(v)


def _select_all(col: str, options: tuple) -> None:
    fs = F.store()
    fs["dims"][col] = {"values": list(options), "mode": fs["dims"].get(col, {}).get("mode", "include")}


def _seed(fs: dict, disc: dict, bounds: tuple) -> None:
    """Fill every widget key from the store (before any widget of this run is created)."""
    ss = st.session_state
    lo, hi = bounds
    ss["w_preset"], ss["w_gran"], ss["w_cmp"] = fs["preset"], fs["granularity"], fs["compare"]
    ss["w_anom"], ss["w_hide_partial"] = bool(fs["anomalies"]), bool(fs["hide_partial"])
    if fs["preset"] == "custom":
        if not fs.get("custom") and lo and hi:
            fs["custom"] = (max(lo, hi - dt.timedelta(days=89)), hi)
        ss["w_custom"] = tuple(fs["custom"])
    for col in disc.get("dims", {}):
        spec = fs["dims"].get(col, {})
        ss[f"w_dim_{col}"] = list(spec.get("values", []))
        ss[f"w_mode_{col}"] = "Exclude" if spec.get("mode") == "exclude" else "Include only"
    ss["_rng_defaults"] = {c: tuple(v) for c, v in disc.get("ranges", {}).items()}
    for col, full in ss["_rng_defaults"].items():
        ss[f"w_rng_{col}"] = tuple(fs["ranges"].get(col, full))
    for k in F.DQ_TOGGLES:
        ss[f"w_dq_{k}"] = bool(fs["dq"].get(k, F.DQ_TOGGLES[k][1]))


# ---------------------------------------------------------------- pieces
def _group_columns(settings: Settings, disc: dict) -> dict[str, list[str]]:
    order = [c for c in settings.filters.get("order", []) if c in disc["dims"]]
    order += sorted(c for c in disc["dims"] if c not in order)
    groups: dict[str, list[str]] = {g: [] for g in settings.groups}
    for c in order:
        groups.setdefault(settings.group(c), []).append(c)
    return {g: cols for g, cols in groups.items() if cols}


def _dim_filter(settings: Settings, col: str, options: list, applies: bool, fs: dict) -> None:
    label = settings.label(col)
    tip = None if applies else (f"Greyed out: this page's data has no {label}. "
                                "The filter is kept and still works on the pages that have it.")
    values = fs["dims"].get(col, {}).get("values", [])
    st.multiselect(label, options, key=f"w_dim_{col}", on_change=_changed, args=(f"w_dim_{col}",),
                   placeholder="All", filter_mode="fuzzy", select_all=False, disabled=not applies, help=tip)
    b1, b2, b3 = st.columns([1, 1, 2.4], vertical_alignment="center")
    b1.button("Select all", key=f"sa_{col}", on_click=_select_all, args=(col, tuple(options)), type="tertiary",
              disabled=not applies)
    b2.button("Clear", key=f"cl_{col}", on_click=F.clear_dim, args=(col,), type="tertiary",
              disabled=not applies or not values)
    b3.radio(f"{label} mode", MODES, key=f"w_mode_{col}", on_change=_changed, args=(f"w_mode_{col}",),
             horizontal=True, label_visibility="collapsed", disabled=not applies or not values,
             help="Include only = keep just the selected values. Exclude = keep everything except them.")


def context_line(fs: dict, state: dict, settings: Settings, mode: str) -> str:
    a, b = state["date_from"], state["date_to"]
    n = F.active_count(fs)
    parts = [f"Range {a:%d %b %Y} → {b:%d %b %Y}", state["granularity"],
             "no comparison" if state["compare"] == "none" else f"vs {F.COMPARES[state['compare']].lower()}",
             f"{n} filter{'s' if n != 1 else ''}", f"data until {state['bounds'][1]:%d %b %Y}"]
    badge = ('<span class="badge badge-live">LIVE</span>' if mode == "live"
             else '<span class="badge badge-demo">DEMO DATA</span>')
    return f'<div class="context-line">{html.escape(" · ".join(parts))} {badge}</div>'


def _chips(fs: dict, settings: Settings) -> None:
    chips = []
    if fs["preset"] != F.DEFAULT_PRESET:
        chips.append((f"Dates: {F.PRESETS[fs['preset']]}", F.clear_preset, ()))
    for col, spec in F.active_dims(fs).items():
        vals = spec["values"]
        shown = ", ".join(vals[:3]) + (f" +{len(vals) - 3}" if len(vals) > 3 else "")
        op = "≠" if spec.get("mode") == "exclude" else "="
        chips.append((f"{settings.label(col)} {op} {shown}", F.clear_dim, (col,)))
    for col, (a, b) in fs["ranges"].items():
        chips.append((f"{settings.label(col)} {a}–{b}", F.clear_range, (col,)))
    for k, v in fs["dq"].items():
        if v != F.DQ_TOGGLES[k][1]:
            chips.append((F.DQ_TOGGLES[k][0], F.clear_dq, (k,)))
    for i, c in enumerate(fs["cross"]):
        chips.append((f"Cross-filter: {settings.label(c['col'])} = {c['value']}", F.cut_cross, (i,)))
    if not chips:
        return
    row = st.container(horizontal=True, gap="small")
    for i, (label, fn, args) in enumerate(chips):
        row.button(f"{label}  ✕", key=f"chip_{i}", on_click=fn, args=args, help="Remove only this filter")


# ---------------------------------------------------------------- the bar
def render(settings: Settings, disc: dict, bounds: tuple, page_cols: set, mode: str) -> dict:
    """Draw the bar; return the resolved filter state."""
    fs = F.store()
    _seed(fs, disc, bounds)
    lo, hi = bounds
    st.markdown('<div class="bar-label">Filters</div>', unsafe_allow_html=True)

    # row 1
    c = st.columns([1.55, 1.0, 1.95, 1.4, 1.35, 1.15], vertical_alignment="bottom")
    c[0].selectbox("Date range", list(F.PRESETS), format_func=F.PRESETS.get, key="w_preset",
                   on_change=_changed, args=("w_preset",))
    c[1].selectbox("Granularity", F.GRANS, key="w_gran", on_change=_changed, args=("w_gran",))
    c[2].selectbox("Compare", list(F.COMPARES), format_func=F.COMPARES.get, key="w_cmp", on_change=_changed,
                   args=("w_cmp",),
                   help="What the selected period is compared with: arrows on the KPI cards, a dotted line on the "
                        "charts and the 'What changed' tab. None = no comparison.")
    with c[3].popover("Chart options", icon=":material/tune:", width="stretch"):
        st.toggle("Anomaly markers", key="w_anom", on_change=_changed, args=("w_anom",),
                  help="Marks points more than 2.5 standard deviations away from the rolling mean.")
        st.toggle("Hide partial periods", key="w_hide_partial", on_change=_changed, args=("w_hide_partial",),
                  help="A first / last period that is only partly covered by the data is drawn dotted and lighter. "
                       "Turn this on to leave it out instead.")
    with c[4].popover("Saved views", icon=":material/bookmark:", width="stretch"):
        views = F.load_saved_views()
        st.text_input("Name", key="w_view_name", placeholder="e.g. Egypt cards, last 90 days")
        st.button("Save current view", on_click=F.save_view, width="stretch", key="btn_save_view")
        if views:
            st.selectbox("Saved", sorted(views), key="w_view_pick")
            v1, v2 = st.columns(2)
            v1.button("Load", on_click=F.load_view, args=(disc,), width="stretch", key="btn_load_view")
            v2.button("Delete", on_click=F.delete_view, width="stretch", key="btn_del_view")
        if st.session_state.get("_view_msg"):
            st.caption(st.session_state.pop("_view_msg"))
    if c[5].button("Reset all", key="btn_reset", icon=":material/restart_alt:", width="stretch",
                   help="Every filter back to its default (All dates, week, no comparison, no filters)."):
        F.reset_all()
        st.rerun()
    if fs["preset"] == "custom":
        d1, _ = st.columns([2.1, 6.4])
        d1.date_input("From – to", key="w_custom", min_value=lo, max_value=hi, on_change=_changed,
                      args=("w_custom",))

    # row 2: one popover per group (+ data quality + numbers)
    groups = _group_columns(settings, disc)
    n_extra = 1 + (1 if disc.get("ranges") else 0)
    cols = st.columns(len(groups) + n_extra)
    for i, (g, gcols) in enumerate(groups.items()):
        n = sum(1 for col in gcols if fs["dims"].get(col, {}).get("values"))
        applies_any = any(col in page_cols for col in gcols)
        with cols[i].popover(f"{g} ({n})" if n else g, width="stretch",
                             help=None if applies_any else "None of these filters applies to this page."):
            for col in gcols:
                _dim_filter(settings, col, disc["dims"][col], col in page_cols, fs)
    k = len(groups)
    n_dq = sum(1 for key, v in fs["dq"].items() if v != F.DQ_TOGGLES[key][1])
    with cols[k].popover(f"Data quality ({n_dq})" if n_dq else "Data quality", width="stretch"):
        for key, (label, _d) in F.DQ_TOGGLES.items():
            st.toggle(label, key=f"w_dq_{key}", on_change=_changed, args=(f"w_dq_{key}",))
        st.caption("Flags come from the pipeline's DQ checks (dq_flagged_* tables). Unknown / inferred plans are "
                   "rows where the plan was missing or guessed from the price.")
    if disc.get("ranges"):
        n_r = len(fs["ranges"])
        with cols[k + 1].popover(f"Numbers ({n_r})" if n_r else "Numbers", width="stretch"):
            for col, (rlo, rhi) in disc["ranges"].items():
                if rlo == rhi:
                    continue
                applies = col in page_cols
                st.slider(settings.label(col), min_value=rlo, max_value=rhi, key=f"w_rng_{col}",
                          on_change=_changed, args=(f"w_rng_{col}",), disabled=not applies,
                          help=None if applies else f"Greyed out: this page's data has no {settings.label(col)}.")

    # row 3: chips + context line
    state = F.resolve(fs, bounds)
    _chips(fs, settings)
    st.markdown(context_line(fs, state, settings, mode), unsafe_allow_html=True)
    F.write_url(fs)
    return state
