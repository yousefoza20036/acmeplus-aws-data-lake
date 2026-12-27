"""Watch rules (dashboard/state/watch_rules.json): "tell me when a KPI crosses a line".

Rule = {"id", "name" (<= 60 chars), "kpi" (kpis.CARDS key), "op": "<" | "<=" | ">" | ">=", "threshold"
        (percent KPIs as a fraction: typed 5 -> stored 0.05), "on": "latest" | "range", "enabled"}.
  "<"  = alert when the value is BELOW the threshold, ">" = alert when it is ABOVE ("<=" / ">=": also when equal).
  on = "latest": the last complete period of the selected granularity, e.g. "Latest week (5–11 Jan 2027)"
       "range":  the whole selected date range, e.g. "Whole selected range (28 Jun 2026 – 11 Jan 2027)"
Evaluated on the current filtered data each time a page is drawn. The operator comes from a fixed table
(never eval). A KPI without a value under the filters gives "n/a" and never triggers; a disabled rule is "off".
"""
from __future__ import annotations

import operator

import pandas as pd

from lib import kpis, theme
from lib import state_store as S

NAME = "watch_rules"
NAME_MAX = 60
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
OP_HELP = ("“<” = alert when the value is BELOW the threshold · “>” = alert when it is ABOVE "
           "(“<=” / “>=”: also when equal).")
ON = ("latest", "range")
CARD = {k: (label, fmt) for k, label, fmt, _good, _help in kpis.CARDS}
GOOD = {k: good for k, _label, _fmt, good, _help in kpis.CARDS}
TRIGGERED, OK, NA, OFF = "triggered", "ok", "n/a", "off"


def on_label(on: str, gran: str) -> str:
    return f"Latest {gran}" if on == "latest" else "Whole selected range"


def default_op(kpi: str) -> str:
    """Alert when a good-when-high KPI drops below the line, and when a bad-when-high one (churn) goes above."""
    return "<" if GOOD.get(kpi, True) else ">"


def validate(item: dict) -> dict | None:
    rid, threshold = S.clean_id(item.get("id")), S.clean_float(item.get("threshold"))
    if not rid or item.get("kpi") not in CARD or item.get("op") not in OPS or threshold is None:
        return None
    return {"id": rid, "name": S.clean_text(item.get("name"), NAME_MAX) or CARD[item["kpi"]][0],
            "kpi": item["kpi"], "op": item["op"], "threshold": threshold,
            "on": item.get("on") if item.get("on") in ON else "latest", "enabled": item.get("enabled") is not False}


def load() -> list[dict]:
    return S.load(NAME, validate)


def save_rule(rule: dict) -> str | None:
    """Add (no id) or replace (same id) a rule. Returns an error message or None."""
    r = validate({**rule, "id": rule.get("id") or S.new_id()})
    if r is None:
        return "A rule needs a KPI, an operator and a number as threshold."

    def change(items):
        if any(x["id"] == r["id"] for x in items):
            return [r if x["id"] == r["id"] else x for x in items]
        items.append(r)
    S.update(NAME, validate, change)
    return None


def delete(rid: str) -> None:
    S.update(NAME, validate, lambda items: [x for x in items if x["id"] != rid])


# ---------------------------------------------------------------- evaluation
def latest_period(series: pd.DataFrame, kpi: str, gran: str) -> tuple[float | None, str]:
    """(value, 'Latest week (5–11 Jan 2027)') of the last complete period with a value (kpis.series keeps complete
    periods only)."""
    label = on_label("latest", gran)
    if series is None or series.empty or kpi not in series:
        return None, label
    df = series.assign(_v=pd.to_numeric(series[kpi], errors="coerce")).dropna(subset=["_v"]).sort_values("b")
    if df.empty:
        return None, label
    b = pd.Timestamp(df["b"].iloc[-1])
    return float(df["_v"].iloc[-1]), f"{label} ({theme.fmt_span(b.date(), kpis.bucket_end(b, gran).date())})"


def evaluate(rule: dict, range_value, latest) -> dict:
    value = S.clean_float(latest if rule["on"] == "latest" else range_value)
    if not rule["enabled"]:
        return {"value": value, "status": OFF}
    if value is None:
        return {"value": None, "status": NA}
    return {"value": value, "status": TRIGGERED if OPS[rule["op"]](value, rule["threshold"]) else OK}


def evaluate_all(ctx, summary: dict, series: pd.DataFrame,
                 rules: list[dict] | None = None) -> list[tuple[dict, dict]]:
    """Every rule with {value, status, period}: period says which dates were checked."""
    rules = load() if rules is None else rules
    whole = f"{on_label('range', ctx.gran)} ({theme.fmt_span(*ctx.range)})"
    out = []
    for r in rules:
        latest, label = latest_period(series, r["kpi"], ctx.gran)
        res = evaluate(r, summary.get(r["kpi"]), latest)
        out.append((r, {**res, "period": label if r["on"] == "latest" else whole}))
    return out


def fmt_threshold(rule: dict, cur: str = "USD") -> str:
    return theme.fmt_value(rule["threshold"], CARD[rule["kpi"]][1], cur)


def condition(rule: dict, cur: str = "USD") -> str:
    """'Churn rate > 5.0%': formatted by the KPI's unit, never '1e+07'."""
    return f"{CARD[rule['kpi']][0]} {rule['op']} {fmt_threshold(rule, cur)}"


def describe(rule: dict, gran: str = "week", cur: str = "USD") -> str:
    """'Churn rate > 5.0% (latest week)'."""
    return f"{condition(rule, cur)} ({on_label(rule['on'], gran).lower()})"
