"""KPI targets (dashboard/state/targets.json), v1.3.1 design.

Target = {"id", "name" (unique, <= 60 chars), "kpi" (kpis.CARDS key), "value" (> 0, percent KPIs as a fraction:
          5% is stored as 0.05), "from" / "to" (ISO dates, the target's OWN dates), "direction": "higher" | "lower"}.

How "Actual" is computed is decided per KPI (no choice in the UI), always over the target's own dates and with the
dimension filters of the filter bar (the global date range is NOT used):
  sum    revenue, new subscribers, churned ...   -> the TOTAL from the From date to the To date
  level  active subscriptions, MRR               -> the value on the last day with data inside the dates
  rate   churn rate, success rate, ARPU ...      -> the rate computed over the whole date range
kpis.summary(ctx, (from, to)) already computes every KPI exactly like that, so a target reuses it.

Expected = the target value itself (no pro-rating). Progress:
  higher is better -> "82% of target" (above 999%: "×12.5 target")
  lower is better  -> "20% under target" / "15% over target"
Status: "Not started" / "In progress" (the To date is after the latest data: "12 of 31 days elapsed") /
        "Achieved" / "Missed" / "n/a" (no value under the filters).
Old targets (v1.3: one per KPI with a "kind") are converted once to this design, with a warning.
Units (percent typed as %: 5 = 5 %) come from lib/kpi_units.py, shared with Watch rules.
"""
from __future__ import annotations

import datetime as dt
import html

from lib import kpis, theme
from lib import state_store as S

NAME = "targets"
NAME_MAX = 60
DIRECTIONS = {"higher": "Higher is better", "lower": "Lower is better"}
CARD = {k: (label, fmt, good) for k, label, fmt, good, _help in kpis.CARDS}
SUM_KPIS = {"revenue", "net_revenue", "new", "churned", "net_adds"}
LEVEL_KPIS = {"active", "mrr"}
METHOD_TEXT = {
    "sum": "Actual = the total of {label} from the From date to the To date.",
    "level": "Actual = {label} on the last day with data between the From and To dates.",
    "rate": "Actual = {label} computed over the whole From – To range (not an average of daily values).",
}
NOT_STARTED, IN_PROGRESS, ACHIEVED, MISSED = "Not started", "In progress", "Achieved", "Missed"


def method(kpi: str) -> str:
    return "sum" if kpi in SUM_KPIS else "level" if kpi in LEVEL_KPIS else "rate"


def method_text(kpi: str) -> str:
    return METHOD_TEXT[method(kpi)].format(label=CARD[kpi][0])


def default_direction(kpi: str) -> str:
    """Lower is better only for KPIs whose card says so (Churned, Churn rate)."""
    return "higher" if CARD.get(kpi, ("", "", True))[2] else "lower"


def current_month(today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    d = today or dt.date.today()
    nxt = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return d.replace(day=1), nxt - dt.timedelta(days=1)


# ---------------------------------------------------------------- storage
def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def validate(item: dict) -> dict | None:
    kpi, value = item.get("kpi"), S.clean_float(item.get("value"))
    name, rid = S.clean_text(item.get("name"), NAME_MAX), S.clean_id(item.get("id"))
    d0, d1 = _date(item.get("from")), _date(item.get("to"))
    if not rid or not name or kpi not in CARD or value is None or value <= 0 or not d0 or not d1 or d0 > d1:
        return None
    direction = item.get("direction") if item.get("direction") in DIRECTIONS else default_direction(kpi)
    return {"id": rid, "name": name, "kpi": kpi, "value": value, "from": d0.isoformat(), "to": d1.isoformat(),
            "direction": direction}


def _is_old(item) -> bool:
    return isinstance(item, dict) and "kind" in item and "name" not in item


def _migrate(item: dict, used: set[str]) -> dict | None:
    """A v1.3 target (one per KPI, compared with the global range) -> a named target for the current month."""
    kpi = item.get("kpi")
    if kpi not in CARD:
        return None
    name, i = CARD[kpi][0], 2
    while name.lower() in used:
        name, i = f"{CARD[kpi][0]} ({i})", i + 1
    d0, d1 = current_month()
    return validate({"id": S.new_id(), "name": name, "kpi": kpi, "value": item.get("value"),
                     "from": d0.isoformat(), "to": d1.isoformat(), "direction": item.get("direction")})


def _load_any(item: dict) -> dict | None:
    return item if _is_old(item) else validate(item)


def load() -> list[dict]:
    """All targets. Old v1.3 targets are converted (and saved) once, with a warning."""
    items = S.load(NAME, _load_any)
    if not any(_is_old(x) for x in items):
        return items

    def change(raw):
        out, used, old = [], set(), 0
        for x in raw:
            if not _is_old(x):
                out.append(x)
                used.add(x["name"].lower())
        for x in raw:
            if _is_old(x):
                old += 1
                m = _migrate(x, used)
                if m:
                    out.append(m)
                    used.add(m["name"].lower())
        S._warn(NAME, f"{old} target{'s' if old != 1 else ''} from the old design "
                      f"{'were' if old != 1 else 'was'} converted: named after the KPI, dates = this month. "
                      "Please check the dates and values on the Targets page.")
        return out
    return S.update(NAME, _load_any, change)


def name_taken(items: list[dict], name: str, except_id: str | None = None) -> bool:
    n = (name or "").strip().lower()
    return any(t["name"].lower() == n and t["id"] != except_id for t in items)


def save_target(target: dict) -> str | None:
    """Add (no id) or replace (same id) a target. Never overwrites another target. Returns an error or None."""
    t = validate({**target, "id": target.get("id") or S.new_id()})
    if t is None:
        name, value = S.clean_text(target.get("name"), NAME_MAX), S.clean_float(target.get("value"))
        d0, d1 = _date(target.get("from")), _date(target.get("to"))
        if not name:
            return "Please give the target a name."
        if value is None or value <= 0:
            return "The target value must be a number above 0."
        if not d0 or not d1 or d0 > d1:
            return "The From date must be on or before the To date."
        return "This target could not be saved."
    err = []

    def change(items):
        if name_taken(items, t["name"], t["id"]):
            err.append(f"A target named “{t['name']}” already exists. Please pick another name.")
            return items
        if any(x["id"] == t["id"] for x in items):
            return [t if x["id"] == t["id"] else x for x in items]
        return items + [t]
    S.update(NAME, _load_any, change)
    return err[0] if err else None


def delete(tid: str) -> None:
    S.update(NAME, _load_any, lambda items: [x for x in items if x.get("id") != tid])


# ---------------------------------------------------------------- evaluation
def latest_data_day(ctx) -> dt.date | None:
    """The last day where every main dataset has data (else the last day of any data)."""
    hi = (ctx.common or (None, None))[1] or ctx.state.get("bounds", (None, None))[1]
    return hi if isinstance(hi, dt.date) else None


def progress_text(actual, value: float, direction: str) -> str:
    a = S.clean_float(actual)
    if a is None or not value:
        return theme.NA
    if direction == "higher":
        r = a / value
        if r > 9.99:
            return f"×{r:,.1f} target" if r < 100 else f"×{r:,.0f} target"
        return "<1% of target" if 0 < r < 0.005 else f"{r:.0%} of target"
    gap = (a - value) / value
    return f"{abs(gap):.0%} {'over' if gap > 0 else 'under'} target"


def evaluate(t: dict, actual, latest: dt.date | None) -> dict:
    """{actual, ratio, good, progress, status, elapsed, days, fill} for one target."""
    d0, d1 = dt.date.fromisoformat(t["from"]), dt.date.fromisoformat(t["to"])
    days = (d1 - d0).days + 1
    a = S.clean_float(actual)
    if latest is not None and latest < d0:
        a, status, elapsed = None, NOT_STARTED, 0
    elif latest is not None and d1 > latest:
        status, elapsed = IN_PROGRESS, (latest - d0).days + 1
    else:
        status, elapsed = None, days
    ratio = None if a is None else a / t["value"]
    good = None if ratio is None else (ratio >= 1 if t["direction"] == "higher" else ratio <= 1)
    if status is None:
        status = theme.NA if good is None else (ACHIEVED if good else MISSED)
    return {"actual": a, "ratio": ratio, "good": good, "progress": progress_text(a, t["value"], t["direction"]),
            "status": status, "elapsed": elapsed, "days": days,
            "fill": None if ratio is None else max(0.0, min(ratio, 1.0)) * 100}


def status_text(res: dict) -> str:
    if res["status"] in (IN_PROGRESS, NOT_STARTED):
        return f"{res['status']} · {res['elapsed']} of {res['days']} days elapsed"
    return res["status"]


def evaluate_all(ctx, items: list[dict] | None = None) -> list[tuple[dict, dict]]:
    """Every target with its result. One kpis.summary per distinct date range (the query cache does the rest)."""
    items = load() if items is None else items
    latest, cache = latest_data_day(ctx), {}
    out = []
    for t in items:
        rng = (dt.date.fromisoformat(t["from"]), dt.date.fromisoformat(t["to"]))
        if rng not in cache:
            cache[rng] = kpis.summary(ctx, rng)
        out.append((t, evaluate(t, cache[rng].get(t["kpi"]), latest)))
    return out


def fmt_range(t: dict) -> str:
    return theme.fmt_span(dt.date.fromisoformat(t["from"]), dt.date.fromisoformat(t["to"]))


def bar_html(t: dict, res: dict, cur: str) -> str:
    """Thin progress bar (0–100 %) + 'Name · 82% of target · In progress' (green good, red not), HTML-escaped."""
    pal = theme.palette()
    status = status_text(res)
    if res["fill"] is None:
        return f'<div class="target-line">{html.escape(t["name"])} · {html.escape(status)}</div>'
    open_ = res["status"] in (IN_PROGRESS, NOT_STARTED)        # not finished yet: neutral unless already reached
    col = pal["up"] if res["good"] else (pal["muted"] if open_ else pal["down"])
    text = f"{t['name']} · {res['progress']} · target {theme.fmt_value(t['value'], CARD[t['kpi']][1], cur)}"
    if open_:
        text += f" · {status}"
    return (f'<div class="target-track"><div class="target-fill" style="width:{res["fill"]:.1f}%;background:{col}">'
            f'</div></div><div class="target-line" style="color:{col}">{html.escape(text)}</div>')
