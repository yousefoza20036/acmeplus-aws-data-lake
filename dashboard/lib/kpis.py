"""Headline KPIs for a date range and per time bucket (Overview cards + sparklines + 'what changed').

KPI rules: flows are SUMMED, snapshots take the value at the END of the period, ratios are REBUILT from
their parts (never averaged), distinct counts are recounted (MAU comes from the monthly distinct table).
"""
from __future__ import annotations

import pandas as pd

from lib.context import Ctx
from lib.sql import time_bucket

CARDS = [  # key, label, format, higher_is_good, help
    ("mrr", "MRR", "currency", True, "Monthly recurring revenue of the active base at the end of the period (yearly price ÷ 12)."),
    ("revenue", "Revenue (TTV)", "currency", True, "What users paid on successful charges, minus refunds (incl. VAT)."),
    ("net_revenue", "Net revenue", "currency", True, "What the platform keeps after VAT, partner and merchant shares."),
    ("active", "Active subscriptions", "int", True, "Active subscriptions on the last day of the period."),
    ("new", "New subscribers", "int", True, "Subscribe events whose first payment succeeded (billable acquisitions)."),
    ("churned", "Churned", "int", False, "Cancel events in the period."),
    ("net_adds", "Net adds", "int", True, "New subscribers − churned."),
    ("churn_rate", "Churn rate", "percent", False, "Churned ÷ (base at the start + new subscribers)."),
    ("arpu", "ARPU", "currency", True, "Revenue (TTV) ÷ average daily active base in the period."),
    ("success_rate", "Payment success rate", "percent", True, "Successful ÷ (successful + failed) charges."),
    ("dau", "DAU (avg)", "int", True, "Average daily active users."),
    ("stickiness", "DAU / MAU", "percent", True, "Average DAU ÷ average monthly active users (stickiness)."),
]
# card -> its name in the KPI catalog (kpi_dictionary), so the "?" shows the official definition
DICTIONARY_NAME = {"mrr": "MRR / ARR", "revenue": "TTV reported", "net_revenue": "Platform keeps",
                   "active": "Total subscription base", "new": "Billable acquisitions", "churned": "Churn",
                   "net_adds": "Net adds", "churn_rate": "Churn rate", "arpu": "ARPU (TTV)",
                   "success_rate": "Success / failure rate", "dau": "DAU / MAU / stickiness",
                   "stickiness": "DAU / MAU / stickiness"}


def card_help(ctx: Ctx) -> dict[str, str]:
    """Help text per card: KPI catalog definition + formula + type, then how the dashboard computes it."""
    d = ctx.q('SELECT kpi_name, definition, formula, kpi_type FROM "kpi_dictionary"')
    by_name = {r.kpi_name: r for r in d.itertuples()} if not d.empty else {}
    out = {}
    for key, _label, _fmt, _good, mine in CARDS:
        r = by_name.get(DICTIONARY_NAME.get(key, ""))
        out[key] = (f"**{r.kpi_name}** ({r.kpi_type}): {r.definition}. Formula: `{r.formula}`.\n\n"
                    f"Here: {mine}") if r is not None else mine
    return out


def _w(ctx: Ctx, name: str, rng, **kw):
    return ctx.where(name, date_range=rng, **kw)


def _safe_div(a, b):
    try:
        return float(a) / float(b) if b not in (0, None) and pd.notna(b) and pd.notna(a) else None
    except (TypeError, ValueError):
        return None


def _first(df: pd.DataFrame, col: str):
    return None if df.empty or col not in df or pd.isna(df[col].iloc[0]) else float(df[col].iloc[0])


def summary(ctx: Ctx, rng) -> dict:
    """All headline KPIs for one date range."""
    out = {}
    w, p, _ = _w(ctx, "payments_daily", rng)
    pay = ctx.q('SELECT SUM(ttv) ttv, SUM(platform_keeps) net, SUM(successful_transactions) ok, '
                f'SUM(failed_transactions) fail FROM "payments_daily"{w}', p)
    w, p, _ = _w(ctx, "subscription_events_daily", rng)
    sub = ctx.q('SELECT SUM(billable_acquisitions) new, SUM(churn) churned '
                f'FROM "subscription_events_daily"{w}', p)
    w, p, _ = _w(ctx, "active_base_daily", rng)
    base = ctx.q('SELECT arg_max(a, d) last_a, arg_min(a, d) first_a, AVG(a) avg_a, arg_max(m, d) mrr FROM '
                 f'(SELECT CAST(date AS DATE) d, SUM(active_subscriptions) a, SUM(mrr) m FROM "active_base_daily"{w} '
                 'GROUP BY 1)', p)
    w, p, _ = _w(ctx, "usage_daily", rng)
    use = ctx.q(f'SELECT AVG(d) dau FROM (SELECT date, SUM(dau) d FROM "usage_daily"{w} GROUP BY 1)', p)
    w, p, _ = _w(ctx, "usage_active_periods", rng)
    w = (w + " AND " if w else " WHERE ") + "period_type = 'month'"
    mau = ctx.q(f'SELECT AVG(u) mau FROM (SELECT date, SUM(active_users) u FROM "usage_active_periods"{w} GROUP BY 1)', p)

    out["revenue"], out["net_revenue"] = _first(pay, "ttv"), _first(pay, "net")
    ok, fail = _first(pay, "ok"), _first(pay, "fail")
    out["success_rate"] = _safe_div(ok, (ok or 0) + (fail or 0))
    out["new"], out["churned"] = _first(sub, "new"), _first(sub, "churned")
    out["net_adds"] = None if out["new"] is None and out["churned"] is None else (out["new"] or 0) - (out["churned"] or 0)
    out["active"], out["mrr"] = _first(base, "last_a"), _first(base, "mrr")
    out["churn_rate"] = _safe_div(out["churned"], (_first(base, "first_a") or 0) + (out["new"] or 0))
    out["arpu"] = _safe_div(out["revenue"], _first(base, "avg_a"))
    out["dau"] = _first(use, "dau")
    out["stickiness"] = _safe_div(out["dau"], _first(mau, "mau"))
    return out


def series(ctx: Ctx) -> pd.DataFrame:
    """Every headline KPI per time bucket of the selected granularity (for sparklines and trend lines)."""
    b = ctx.bucket("date")
    w, p, _ = ctx.where("payments_daily")
    pay = ctx.q(f'SELECT {b} b, SUM(ttv) revenue, SUM(platform_keeps) net_revenue, SUM(successful_transactions) ok, '
                f'SUM(failed_transactions) fail FROM "payments_daily"{w} GROUP BY 1', p)
    w, p, _ = ctx.where("subscription_events_daily")
    sub = ctx.q(f'SELECT {b} b, SUM(billable_acquisitions) new, SUM(churn) churned FROM "subscription_events_daily"{w} '
                'GROUP BY 1', p)
    w, p, _ = ctx.where("active_base_daily")
    bb = time_bucket("d", ctx.gran)            # bucket of the inner per-day column "d"
    base = ctx.q(f'SELECT {bb} b, arg_max(a, d) active, arg_min(a, d) first_a, AVG(a) avg_a, arg_max(m, d) mrr FROM '
                 f'(SELECT CAST(date AS DATE) d, SUM(active_subscriptions) a, SUM(mrr) m FROM "active_base_daily"{w} '
                 'GROUP BY 1) GROUP BY 1', p)
    w, p, _ = ctx.where("usage_daily")
    use = ctx.q(f'SELECT {bb} b, AVG(x) dau FROM (SELECT CAST(date AS DATE) d, SUM(dau) x FROM "usage_daily"{w} '
                'GROUP BY 1) GROUP BY 1', p)
    df = pay.merge(sub, on="b", how="outer").merge(base, on="b", how="outer").merge(use, on="b", how="outer")
    if df.empty:
        return df
    df = complete_only(df.sort_values("b").reset_index(drop=True), ctx)
    num = {c: _num(df[c]) for c in ("ok", "fail", "new", "churned", "first_a", "avg_a", "revenue")}
    df["net_adds"] = num["new"].fillna(0) - num["churned"].fillna(0)
    df["success_rate"] = ratio(num["ok"], num["ok"] + num["fail"])
    df["churn_rate"] = ratio(num["churned"], num["first_a"].fillna(0) + num["new"].fillna(0))
    df["arpu"] = ratio(num["revenue"], num["avg_a"])
    return df


def _num(s: pd.Series) -> pd.Series:
    """Any column (Int64, object with pd.NA, ...) -> plain float64; missing values become NaN."""
    return pd.to_numeric(s, errors="coerce").astype("float64")


def ratio(num, den) -> pd.Series:
    """num / den per row as float64. A missing or zero denominator gives NaN (no point), never an error.
    Needed on days at the edges of the data where one side is missing (e.g. usage starts before payments)."""
    n, d = _num(pd.Series(num)), _num(pd.Series(den))
    return (n / d.where(d != 0)).astype("float64")


def bucket_end(b: pd.Timestamp, gran: str) -> pd.Timestamp:
    b = pd.Timestamp(b)
    if gran == "week":
        return b + pd.Timedelta(days=6)
    if gran == "month":
        return b + pd.offsets.MonthEnd(0)
    if gran == "quarter":
        return b + pd.offsets.QuarterEnd(0)
    return b


def mark_partial(df: pd.DataFrame, ctx: Ctx, rng=None, col: str = "b", gran: str | None = None) -> pd.DataFrame:
    """Add a bool column `partial`: the bucket is only partly covered, because it sticks out of the selected
    range or out of the days where EVERY main dataset has data (e.g. usage starts 3 days before payments, or
    the last day has events but no snapshot yet). Those buckets would show a fake dip or spike."""
    if df.empty:
        return df.assign(partial=pd.Series(dtype=bool))
    gran = gran or ctx.gran
    lo, hi = (pd.Timestamp(x) for x in (rng or ctx.range))
    clo, chi = ctx.common if ctx.common and ctx.common[0] is not None else (None, None)
    if clo is not None and rng is None:
        lo, hi = max(lo, pd.Timestamp(clo)), min(hi, pd.Timestamp(chi))
    b = pd.to_datetime(df[col])
    ends = b.map(lambda x: bucket_end(x, gran))
    return df.assign(partial=((b < lo) | (ends > hi)).astype(bool).values)


def apply_partial(df: pd.DataFrame, ctx: Ctx, rng=None) -> pd.DataFrame:
    """Mark partial buckets, or drop them when 'Hide partial periods' is on."""
    df = mark_partial(df, ctx, rng)
    if ctx.state.get("hide_partial") and not df.empty:
        df = df[~df["partial"]].reset_index(drop=True)
    return df


def complete_only(df: pd.DataFrame, ctx: Ctx, rng=None, col: str = "b") -> pd.DataFrame:
    """Only the complete buckets (sparklines cannot draw a dotted segment, so they leave partial ones out)."""
    if df.empty:
        return df
    m = mark_partial(df, ctx, rng, col)
    return m[~m["partial"]].drop(columns="partial")


def trend(ctx: Ctx, dataset: str, measure_sql: str, rng=None, snapshot: bool = False, by: str | None = None,
          extra_where: str = "", partial: bool = False) -> pd.DataFrame:
    """One measure per time bucket (column b, value y; plus column `by` if given).
    snapshot=True: sum per day first, then take the LAST day of each bucket (stocks such as MRR, active base).
    measure_sql / by / extra_where are fixed strings from page code; filters come from the filter bar."""
    w, p, _ = ctx.where(dataset, date_range=rng)
    if extra_where:
        w = (w + " AND " if w else " WHERE ") + extra_where
    byc = f', CAST("{by}" AS VARCHAR) AS "{by}"' if by else ""
    byg = ", 2" if by else ""
    if snapshot:
        inner = f'SELECT CAST(date AS DATE) d{byc}, {measure_sql} y FROM "{dataset}"{w} GROUP BY 1{byg}'
        outer_by = f', "{by}"' if by else ""
        sql = f"SELECT {time_bucket('d', ctx.gran)} b{outer_by}, arg_max(y, d) y FROM ({inner}) GROUP BY 1{byg}"
    else:
        sql = f'SELECT {ctx.bucket("date")} b{byc}, {measure_sql} y FROM "{dataset}"{w} GROUP BY 1{byg}'
    df = ctx.q(sql + " ORDER BY 1", p)
    if snapshot or partial:          # a stock (value on the last day) has no fake dip; partial=True = raw buckets
        return df
    return apply_partial(df, ctx, rng)


def compare_trend(ctx: Ctx, dataset: str, measure_sql: str, snapshot: bool = False, extra_where: str = ""):
    """The comparison period's trend, shifted onto the current dates (None when Compare = None)."""
    rng = ctx.cmp_range
    if not rng:
        return None
    df = trend(ctx, dataset, measure_sql, rng=rng, snapshot=snapshot, extra_where=extra_where, partial=True)
    if df.empty:
        return df
    if not snapshot:
        df = complete_only(df, ctx, rng)
    shift = pd.Timestamp(ctx.range[0]) - pd.Timestamp(rng[0])
    df["b"] = pd.to_datetime(df["b"]) + shift
    return df


def insight(ctx: Ctx) -> str:
    """One auto-written sentence about revenue, e.g.
    'Revenue (TTV) +4.2% vs the previous period (13 weeks), mostly from Country EG (+$12.3k).'"""
    from lib.theme import fmt_value
    cur = summary(ctx, ctx.range).get("revenue")
    if cur is None:
        return ""
    dims = ["country", "plan_name", "method", "business_line", "device"]
    days = (ctx.range[1] - ctx.range[0]).days + 1
    span = f"{days} days" if days < 28 else (f"{round(days / 7)} weeks" if days < 120 else f"{round(days / 30.4)} months")
    cmp_rng = ctx.cmp_range
    if cmp_rng:
        prev = summary(ctx, cmp_rng).get("revenue")
        mv = movers(ctx, "SUM(ttv)", dims, "payments_daily", ctx.range, cmp_rng, top=20)
        if prev:
            pct = (cur - prev) / abs(prev)
            same_sign = mv[(mv["change"] > 0) == (pct > 0)] if not mv.empty else mv
            top = same_sign.iloc[0] if not same_sign.empty else None
            tail = (f", mostly from {top['dimension']} {top['value']} "
                    f"({'+' if top['change'] > 0 else '−'}{fmt_value(abs(top['change']), 'currency', ctx.cur)})"
                    if top is not None else "")
            word = "previous period" if ctx.state["compare"] == "previous" else "same period last year"
            return f"Revenue (TTV) {pct:+.1%} vs the {word} ({span}){tail}."
    w, p, _ = ctx.where("payments_daily")
    top = ctx.q(f'SELECT CAST(country AS VARCHAR) v, SUM(ttv) x FROM "payments_daily"{w} GROUP BY 1 '
                'ORDER BY 2 DESC LIMIT 1', p)
    share = ""
    if not top.empty and cur:
        share = f"; the largest share comes from country {top['v'].iloc[0]} ({float(top['x'].iloc[0]) / cur:.0%})"
    return (f"Revenue (TTV) {fmt_value(cur, 'currency', ctx.cur)} over {span}{share}. "
            "Pick a comparison to see what changed.")


def movers(ctx: Ctx, measure_sql: str, dims: list[str], dataset: str, cur, prev, top: int = 8) -> pd.DataFrame:
    """Biggest changes of one measure between two ranges, across several dimensions ('what changed')."""
    rows = []
    cols = ctx.cols(dataset)
    for d in dims:
        if d not in cols:
            continue
        frames = []
        for tag, rng in (("cur", cur), ("prev", prev)):
            w, p, _ = ctx.where(dataset, date_range=rng)
            f = ctx.q(f'SELECT CAST("{d}" AS VARCHAR) v, {measure_sql} x FROM "{dataset}"{w} GROUP BY 1', p)
            frames.append(f.rename(columns={"x": tag}))
        m = frames[0].merge(frames[1], on="v", how="outer").fillna(0)
        m["dimension"] = ctx.label(d)
        rows.append(m)
    if not rows:
        return pd.DataFrame(columns=["dimension", "v", "cur", "prev", "change", "change_pct"])
    df = pd.concat(rows, ignore_index=True)
    df["change"] = df["cur"] - df["prev"]
    df["change_pct"] = df["change"] / df["prev"].where(df["prev"] != 0)
    df = df.reindex(df["change"].abs().sort_values(ascending=False).index).head(top)
    return df[["dimension", "v", "prev", "cur", "change", "change_pct"]].rename(columns={"v": "value"})
