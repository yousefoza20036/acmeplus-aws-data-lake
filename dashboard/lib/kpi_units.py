"""KPI units in one place, for every form that asks for a KPI value (Targets, Watch rules).

Percent KPIs are stored as fractions (0.05) but typed and shown as percent (5 = 5 %).
The unit and the number format come from kpis.CARDS, so a new KPI card needs no change here.
"""
from __future__ import annotations

from lib import kpis, theme
from lib import state_store as S

FMT = {k: fmt for k, _label, fmt, _good, _help in kpis.CARDS}


def is_percent(kpi: str) -> bool:
    return FMT.get(kpi) == "percent"


def unit_label(kpi: str, cur: str = "USD") -> str:
    """'%' · '$' (the currency symbol) · 'count' · 'number': for labels like 'Target (%)'."""
    return {"percent": "%", "currency": theme.currency_symbol(cur), "int": "count"}.get(FMT.get(kpi), "number")


def to_stored(kpi: str, typed):
    """What the user typed -> the stored value (percent: 5 -> 0.05). None when not a number."""
    x = S.clean_float(typed)
    return None if x is None else (x / 100 if is_percent(kpi) else x)


def to_typed(kpi: str, stored):
    """The stored value -> what the input box shows (percent: 0.05 -> 5)."""
    x = S.clean_float(stored)
    return None if x is None else (round(x * 100, 6) if is_percent(kpi) else x)


def input_format(kpi: str) -> str:
    """number_input format: never scientific notation ('1e+07')."""
    return "%.2f" if FMT.get(kpi) in ("percent", "currency") else "%.0f"


def input_step(kpi: str) -> float:
    return 0.1 if is_percent(kpi) else 1.0


def example(kpi: str) -> str:
    return "e.g. 5 (= 5%)" if is_percent(kpi) else "e.g. 1000"
