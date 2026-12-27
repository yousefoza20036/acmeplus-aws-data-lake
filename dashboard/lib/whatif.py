"""What-if projection (Revenue page). Pure functions: nothing is written, no filter is changed.

Starting point = the LAST COMPLETE MONTH of the selected range (filters applied):
  subs0  active subscriptions at the end of that month
  churn  churn rate of that month = churned / (base at the start + new subscribers)
  new    new (billable) subscribers in that month
  arpu   MRR / active subscriptions at the end of that month (monthly revenue per subscription)

Projection, month t = 1 .. horizon (the same function gives the baseline with every change at 0):
  churn'      = clamp(churn + churn_change_pp / 100, 0, 1)
  subs[t]     = subs[t-1] x (1 - churn') + new x (1 + new_change_pct / 100)
  MRR[t]      = subs[t] x arpu x (1 + price_change_pct / 100)
"""
from __future__ import annotations

import copy
import dataclasses
import math
from dataclasses import dataclass

import pandas as pd

from lib import kpis

FORMULA = ("churn' = clamp(churn + Δchurn, 0 %, 100 %)  ·  subscribers[t+1] = subscribers[t] × (1 − churn') + "
           "new × (1 + Δnew %)  ·  MRR[t] = subscribers[t] × ARPU × (1 + Δprice %)")
PRICE, CHURN_PP, NEW, HORIZON = (-30, 30), (-5.0, 5.0), (-50, 50), (1, 12)


@dataclass(frozen=True)
class Inputs:
    month: pd.Timestamp
    subs: float
    churn: float
    new: float
    arpu: float


def _ok(v) -> bool:
    try:
        return not (math.isnan(float(v)) or math.isinf(float(v)))
    except (TypeError, ValueError):
        return False


def monthly_ctx(ctx):
    state = copy.deepcopy(ctx.state)
    state["granularity"] = "month"
    return dataclasses.replace(ctx, state=state)


def inputs_from_series(monthly: pd.DataFrame) -> Inputs | None:
    """The last complete month that has every input, or None."""
    if monthly is None or monthly.empty or not {"b", "active", "mrr", "churn_rate", "new"} <= set(monthly.columns):
        return None
    for _, r in monthly.sort_values("b", ascending=False).iterrows():
        if all(_ok(r[c]) for c in ("active", "mrr", "churn_rate", "new")) and float(r["active"]) > 0:
            return Inputs(pd.Timestamp(r["b"]), float(r["active"]), float(r["churn_rate"]), float(r["new"]),
                          float(r["mrr"]) / float(r["active"]))
    return None


def inputs(ctx) -> Inputs | None:
    return inputs_from_series(kpis.series(monthly_ctx(ctx)))


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def project(inp: Inputs, horizon: int, price_pct: float = 0.0, churn_pp: float = 0.0,
            new_pct: float = 0.0) -> pd.DataFrame:
    """month · subscribers · mrr for t = 0 (the real starting month) .. horizon."""
    horizon = int(clamp(horizon, *HORIZON))
    churn = clamp(inp.churn + churn_pp / 100.0)
    new = inp.new * (1 + new_pct / 100.0)
    rows, subs = [(inp.month, inp.subs, inp.subs * inp.arpu)], inp.subs
    for t in range(1, horizon + 1):
        subs = subs * (1 - churn) + new
        rows.append((inp.month + pd.DateOffset(months=t), subs, subs * inp.arpu * (1 + price_pct / 100.0)))
    return pd.DataFrame(rows, columns=["month", "subscribers", "mrr"])
