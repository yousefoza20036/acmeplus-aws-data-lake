"""My board: pinned charts (dashboard/state/board.json).

A pin = {"id", "chart" (catalog id or "explorer"), "spec" (Explorer choices, explorer pins only), "title",
         "page", "filters" ("follow" or the URL parameters of the global filters at pin time), "settings"
         ({"split", "view"} of a trend chart), "created"}.
"follow" pins use the global filters of the board page; frozen pins get their OWN copy of the filters
(resolved into a separate Ctx): nothing a pin does touches the global filter store or the URL.
"""
from __future__ import annotations

import dataclasses

import streamlit as st

from lib import filters as F
from lib import state_store as S

NAME = "board"
MAX_PINS = 30
TITLE_MAX = 80
SPEC_KEYS = {"ds": str, "measure": str, "agg": str, "dims": list, "chart": str, "top": int, "sort": str}


def validate(item: dict) -> dict | None:
    pid, chart = S.clean_id(item.get("id")), item.get("chart")
    if not pid or not isinstance(chart, str) or not 1 <= len(chart) <= 64:
        return None
    filters = item.get("filters", "follow")
    if filters != "follow":
        if not isinstance(filters, dict):
            return None
        filters = {str(k)[:64]: str(v)[:2000] for k, v in list(filters.items())[:200]}
    settings = item.get("settings") if isinstance(item.get("settings"), dict) else {}
    settings = {k: str(settings[k])[:64] for k in ("split", "view") if k in settings}
    out = {"id": pid, "chart": chart, "title": S.clean_text(item.get("title"), TITLE_MAX) or chart,
           "page": str(item.get("page", ""))[:32], "filters": filters, "settings": settings,
           "created": str(item.get("created", ""))[:40]}
    if chart == "explorer":
        spec = item.get("spec")
        if not isinstance(spec, dict) or any(not isinstance(spec.get(k), t) for k, t in SPEC_KEYS.items()):
            return None
        out["spec"] = {k: spec[k] for k in SPEC_KEYS}
        out["spec"]["dims"] = [str(d)[:64] for d in spec["dims"][:2]]
    return out


def load() -> list[dict]:
    return S.load(NAME, validate)


# ---------------------------------------------------------------- edits (button callbacks)
def add_pin(page: str, chart: str, title: str, frozen: bool, settings: dict | None = None,
            spec: dict | None = None) -> str | None:
    pin = validate({"id": S.new_id(), "chart": chart, "title": title, "page": page, "settings": settings or {},
                    "filters": F.state_to_params(F.store()) if frozen else "follow", "spec": spec,
                    "created": S.now_iso()})
    if pin is None:
        return None
    full = []

    def change(items):
        if len(items) >= MAX_PINS:
            full.append(True)
            return
        items.append(pin)
    S.update(NAME, validate, change)
    return None if full else pin["id"]


def remove(pid: str) -> None:
    S.update(NAME, validate, lambda items: [p for p in items if p["id"] != pid])


def move(pid: str, step: int) -> None:
    def change(items):
        i = next((n for n, p in enumerate(items) if p["id"] == pid), None)
        j = None if i is None else i + step
        if i is not None and 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]
    S.update(NAME, validate, change)


def rename(pid: str, key: str) -> None:
    title = S.clean_text(st.session_state.get(key), TITLE_MAX)
    if not title:
        return

    def change(items):
        for p in items:
            if p["id"] == pid:
                p["title"] = title
    S.update(NAME, validate, change)


# ---------------------------------------------------------------- the 📌 button under a chart
def _pin_clicked(page: str, chart: str, pk: str, split_key: str | None, spec: dict | None) -> None:
    ss = st.session_state
    settings = {}
    if split_key:
        settings = {k: ss[f"{k}_{split_key}"] for k in ("split", "view") if ss.get(f"{k}_{split_key}")}
    pid = add_pin(page, chart, ss.get(f"{pk}title") or chart, ss.get(f"{pk}mode") == "Freeze current filters",
                  settings, spec)
    ss[f"{pk}msg"] = "Pinned. Open **My board** in the sidebar." if pid else f"Not pinned: the board is full ({MAX_PINS})."


def pin_button(page: str, chart: str, title: str, split_key: str | None = None, spec: dict | None = None) -> None:
    pk = f"pin:{page}:{chart}:"
    with st.popover("📌 Pin", key=f"{pk}pop", help="Pin this chart to My board"):
        st.text_input("Title on the board", value=title, key=f"{pk}title", max_chars=TITLE_MAX)
        st.radio("Filters", ["Follow global filters", "Freeze current filters"], key=f"{pk}mode",
                 help="Follow = the pin uses whatever filters are set on the board. Freeze = it keeps the filters "
                      "you have now.")
        st.button("Pin to My board", key=f"{pk}go", on_click=_pin_clicked, args=(page, chart, pk, split_key, spec),
                  type="primary", width="stretch")
        if st.session_state.get(f"{pk}msg"):
            st.caption(st.session_state.pop(f"{pk}msg"))


# ---------------------------------------------------------------- drawing one pin on the board
def pin_ctx(pin: dict, ctx):
    """(Ctx for this pin, number of frozen filter values that no longer exist)."""
    if pin["filters"] == "follow":
        return ctx, 0
    fs = F.params_to_store(pin["filters"], ctx.disc)
    asked = sum(len(str(v).split(F.SEP)) for k, v in pin["filters"].items() if str(k).startswith("d."))
    kept = sum(len(s["values"]) for s in fs["dims"].values())
    return dataclasses.replace(ctx, state=F.resolve(fs, ctx.state["bounds"])), max(0, asked - kept)


def describe_filters(pin: dict, settings) -> str:
    if pin["filters"] == "follow":
        return "Follows the global filters"
    p = pin["filters"]
    parts = [F.PRESETS.get(p.get("p"), "All"), p.get("g", F.DEFAULT_GRAN)]
    parts += [f"{settings.label(k[2:])} {'≠' if p.get('x.' + k[2:]) == '1' else '='} {v.replace(F.SEP, ', ')}"
              for k, v in sorted(p.items()) if k.startswith("d.")]
    return "Frozen filters: " + " · ".join(parts)
