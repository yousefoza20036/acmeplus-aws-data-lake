"""DEMO DATA: a small, realistic, synthetic dataset with exactly the same schema as the live data.

Used when no AWS profile / no synced data is available, and by the tests (no AWS needed).
It simulates a subscription service row by row (users, subscribe / renew / cancel / plan changes, payments with
failures and refunds, daily usage, app versions, a few data-quality problems), then derives every dataset in
lib/schema.py with DuckDB SQL that mirrors dashboard/queries/*.sql and sql/views/*.sql.
Dates end yesterday, so the date presets (Last 7/30/90 days...) always show data. Everything is fake.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from lib.schema import DATASETS, conform  # noqa: E402

REPO = HERE.parent
DEMO_DIR = HERE / "data" / "_demo"
DEMO_VERSION = 3
DAYS = 240
N_USERS = 3000

PLANS = [  # plan_key, plan_id, plan_name, price, billing_period_days
    (1, "P1", "Basic Monthly", 4.99, 30), (2, "P2", "Standard Monthly", 9.99, 30), (3, "P3", "Premium Monthly", 14.99, 30),
    (4, "P4", "Basic Yearly", 49.99, 365), (5, "P5", "Standard Yearly", 99.99, 365), (6, "P6", "Premium Yearly", 149.99, 365),
]
BUSINESS_LINE = {"P1": ("Partner services", 0.70), "P4": ("Partner services", 0.70), "P2": ("Own marketplace", 0.0),
                 "P5": ("Own marketplace", 0.0), "P3": ("Own games", 0.0), "P6": ("Own games", 0.0)}
PARTNER = {"carrier_billing": ("mobile operator", 0.40), "wallet": ("wallet provider", 0.10), "card": ("card processor", 0.03)}
VAT = {"EG": .14, "SA": .15, "AE": .05, "NG": .075, "KE": .16, "ZA": .15, "MA": .20, "DE": .19, "FR": .20, "GB": .20,
       "IN": .18, "US": 0.0, "Unknown": 0.0}
COUNTRIES = list(VAT)[:-1]
COUNTRY_W = np.array([18, 14, 10, 9, 6, 6, 5, 7, 6, 7, 8, 4], float)
DEVICES, DEVICE_W = ["android", "ios", "web", "smart_tv"], np.array([45, 30, 15, 10], float)
METHODS, METHOD_W = ["card", "wallet", "carrier_billing"], np.array([50, 22, 28], float)
FAIL = {"card": 0.04, "wallet": 0.06, "carrier_billing": 0.13}
PLAN_W = np.array([26, 24, 14, 12, 14, 10], float)
HOUR_W = np.array([2, 1, 1, 1, 1, 2, 3, 4, 5, 5, 5, 6, 6, 6, 6, 6, 7, 8, 9, 10, 10, 9, 6, 4], float)


def _pick(rng, items, w, n=None):
    return rng.choice(items, size=n, p=w / w.sum())


# ------------------------------------------------------------------ simulation (row level)
def simulate(end: dt.date, seed: int = 7) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    start = end - dt.timedelta(days=DAYS - 1)
    t0 = pd.Timestamp(start)
    promo_day = 60

    uk = np.arange(1, N_USERS + 1)
    is_test = rng.random(N_USERS) < 0.006
    users = pd.DataFrame({
        "user_key": uk,
        "user_id": [("TEST%06d" % k) if t else ("U%07d" % k) for k, t in zip(uk, is_test)],
        "country": np.where(rng.random(N_USERS) < 0.01, "Unknown", _pick(rng, COUNTRIES, COUNTRY_W, N_USERS)),
        "device": _pick(rng, DEVICES, DEVICE_W, N_USERS),
    })
    engage = rng.beta(2, 3, N_USERS)

    ev, pay, intervals = [], [], []
    eid = pid = 0

    def ts(day, hour=None):
        h = int(_pick(rng, np.arange(24), HOUR_W)) if hour is None else hour
        return t0 + pd.Timedelta(days=int(day), hours=h, minutes=int(rng.integers(0, 60)), seconds=int(rng.integers(0, 60)))

    def add_pay(event_id, user, plan_i, when, amount, method, status):
        nonlocal pid
        pid += 1
        fee = round(amount * 0.03, 2) if status == "SUCCESS" and when >= t0 + pd.Timedelta(days=70) else None
        pay.append((f"PAY{pid:08d}", event_id, when + pd.Timedelta(minutes=int(rng.integers(0, 30))), user, plan_i,
                    amount, fee, status, method))

    def add_ev(user, plan_i, etype, when, amount=None, reason=None, status=None, promo=None, **flags):
        nonlocal eid
        eid += 1
        ev.append(dict(event_id=f"EV{eid:09d}", user_key=user, plan_key=plan_i, event_type=etype, event_time=when,
                       amount=amount, reason=reason, channel=str(_pick(rng, DEVICES, DEVICE_W)), payment_status=status,
                       promo_code=promo, **flags))
        return ev[-1]["event_id"]

    subscribers = rng.random(N_USERS) < 0.72
    for u in np.flatnonzero(subscribers):
        user = int(uk[u])
        method = str(_pick(rng, METHODS, METHOD_W))
        day = int(rng.integers(0, DAYS)) if rng.random() < 0.8 else int(rng.integers(0, 20))
        cancelled_before = False
        for _attempt in range(2):                                         # a user can come back once
            if day >= DAYS:
                break
            plan_i = int(_pick(rng, np.arange(1, 7), PLAN_W))
            price, period = PLANS[plan_i - 1][3], PLANS[plan_i - 1][4]
            promo = None if day < promo_day else rng.choice([None, None, None, "SUMMER26", "WELCOME"])
            when = ts(day)
            ok = rng.random() >= FAIL[method] * 1.4
            e = add_ev(user, plan_i, "subscribe", when, price, None, "SUCCESS" if ok else "FAILED", promo,
                       is_reconnection=int(cancelled_before and ok))
            add_pay(e, user, plan_i, when, price, method, "SUCCESS" if ok else "FAILED")
            if not ok:                                                    # never activated
                break
            seg_start, cur = day, day
            ended = None
            churn_p = 0.05 + 0.08 * (1 - engage[u]) + (0.05 if promo else 0)
            while True:
                nxt = cur + period
                horizon = min(nxt, DAYS)
                if rng.random() < 0.012:                                  # instant churn (< 24 h)
                    c_when = when + pd.Timedelta(hours=int(rng.integers(1, 20)))
                    add_ev(user, plan_i, "cancel", c_when, None, "other", None, is_instant=1)
                    ended = int((c_when - t0).days)
                    break
                if rng.random() < (churn_p if period == 30 else churn_p * 3):
                    cday = int(rng.integers(cur + 1, cur + period))
                    if cday < DAYS:
                        add_ev(user, plan_i, "cancel", ts(cday), None,
                               str(rng.choice(["too_expensive", "not_using", "other"], p=[.45, .4, .15])), None)
                        ended = cday
                        break
                if rng.random() < 0.05 and horizon - cur > 2:            # plan change inside the period
                    cday = int(rng.integers(cur + 1, horizon))
                    up = plan_i % 3 != 0 and (rng.random() < 0.6 or plan_i % 3 == 1)
                    new_i = plan_i + 1 if up else plan_i - 1
                    if 1 <= new_i <= 6 and (new_i - 1) // 3 == (plan_i - 1) // 3:
                        intervals.append((user, plan_i, seg_start, cday))
                        c_when = ts(cday)
                        e = add_ev(user, new_i, "upgrade" if new_i > plan_i else "downgrade", c_when,
                                   PLANS[new_i - 1][3], None, "SUCCESS")
                        add_pay(e, user, new_i, c_when, PLANS[new_i - 1][3], method, "SUCCESS")
                        plan_i, price, seg_start = new_i, PLANS[new_i - 1][3], cday
                if nxt >= DAYS:
                    break
                r_when = ts(nxt)
                ok = rng.random() >= FAIL[method]
                e = add_ev(user, plan_i, "renew", r_when, price, None, "SUCCESS" if ok else "FAILED")
                add_pay(e, user, plan_i, r_when, price, method, "SUCCESS" if ok else "FAILED")
                if not ok:
                    add_ev(user, plan_i, "cancel", r_when + pd.Timedelta(hours=1), None, "payment_failed", None)
                    ended = nxt
                    break
                cur = nxt
            intervals.append((user, plan_i, seg_start, DAYS if ended is None else ended))
            if ended is None or rng.random() > 0.25:
                break
            cancelled_before = True
            day = ended + int(rng.integers(5, 60))
            method = str(_pick(rng, METHODS, METHOD_W))

    subs = pd.DataFrame(ev)
    for c in ("is_reconnection", "is_instant"):
        subs[c] = subs.get(c, pd.Series(0, index=subs.index)).fillna(0).astype(int)
    pays = pd.DataFrame(pay, columns=["payment_id", "event_id", "paid_at", "user_key", "plan_key", "amount", "fee",
                                      "status", "method"])
    # refunds (2% of successes) + a known generator bug: a few refunds of FAILED payments
    succ = pays[pays.status == "SUCCESS"].sample(frac=0.02, random_state=seed)
    failed = pays[pays.status == "FAILED"].sample(frac=0.03, random_state=seed)
    ref = pd.concat([succ, failed]).copy()
    ref["payment_id"] = [f"REF{i:08d}" for i in range(len(ref))]
    ref["amount"] = -ref["amount"]
    ref["fee"] = None
    ref["status"] = "REFUNDED"
    ref["paid_at"] = ref["paid_at"] + pd.Timedelta(days=2)
    pays = pd.concat([pays, ref], ignore_index=True)
    pays = pays[pays.paid_at < t0 + pd.Timedelta(days=DAYS)].reset_index(drop=True)
    pays["currency"] = "USD"
    # data-quality problems: unknown plan (0.6%) and inferred plan (1%)
    subs["flag_unknown_plan"] = (rng.random(len(subs)) < 0.006).astype(int)
    subs.loc[subs.flag_unknown_plan == 1, "plan_key"] = -1
    subs["plan_inferred"] = ((rng.random(len(subs)) < 0.01) & (subs.flag_unknown_plan == 0)).astype(int)
    subs["is_never_activated"] = ((subs.event_type == "subscribe") & (subs.payment_status == "FAILED")).astype(int)
    unknown_ev = set(subs.loc[subs.flag_unknown_plan == 1, "event_id"])
    pays.loc[pays.event_id.isin(unknown_ev), "plan_key"] = -1

    # active subscriptions per day x plan
    days = pd.date_range(start, periods=DAYS, freq="D")
    counts = np.zeros((7, DAYS + 1), int)
    for _u, p, a, b in intervals:
        if b > a:
            counts[p, max(a, 0)] += 1
            counts[p, min(b, DAYS)] -= 1
    counts = counts.cumsum(axis=1)[:, :DAYS]
    active = pd.DataFrame([(days[d], p, counts[p, d]) for p in range(1, 7) for d in range(DAYS) if counts[p, d] > 0],
                          columns=["date", "plan_key", "active_subscriptions"])

    # usage: active subscribers use the app on some days
    act = np.zeros((DAYS, N_USERS + 1), bool)
    for u, _p, a, b in intervals:
        act[max(a, 0):min(b, DAYS), u] = True
    weekend = np.array([d.weekday() >= 5 for d in days])[:, None]
    p_use = (0.06 + 0.62 * engage[None, :]) * np.where(weekend, 1.18, 1.0)
    used = act[:, 1:] & (rng.random((DAYS, N_USERS)) < p_use)
    di, ui = np.nonzero(used)
    n = len(di)
    events = rng.poisson(3 + 9 * engage[ui]) + 1
    plays = rng.binomial(events, 0.45)
    watch = plays * rng.integers(240, 1500, n)
    v_new = np.clip((di - 110) / 90, 0, 0.75)                              # 3.3.0 rolls out after ~day 110
    r = rng.random(n)
    version = np.where(r < 0.02, "1.0.9", np.where(r < 0.02 + v_new, "3.3.0", np.where(r < 0.5, "3.2.1", "3.2.0")))
    usage = pd.DataFrame({"date": days[di], "user_key": ui + 1, "events": events, "plays": plays,
                          "watch_seconds": watch, "app_version": version})
    usage["device"] = users.device.values[ui]

    subs["date"] = subs.event_time.dt.normalize()
    pays["date"] = pays.paid_at.dt.normalize()
    plans = pd.DataFrame(PLANS, columns=["plan_key", "plan_id", "plan_name", "price", "billing_period_days"])
    plans = pd.concat([plans, pd.DataFrame([{"plan_key": -1, "plan_id": "UNKNOWN", "plan_name": "Unknown plan",
                                             "price": None, "billing_period_days": None}])], ignore_index=True)
    refbl = pd.DataFrame([(k, v[0], v[1]) for k, v in BUSINESS_LINE.items()], columns=["plan_id", "business_line", "merchant_share"])
    refps = pd.DataFrame([(k, v[0], v[1]) for k, v in PARTNER.items()], columns=["method", "partner_type", "partner_share"])
    refvat = pd.DataFrame(list(VAT.items()), columns=["country", "vat_rate"])
    flag_pay = pd.concat([
        pays.loc[pays.plan_key == -1, ["payment_id", "event_id", "amount", "paid_at"]].assign(
            dq_flag_reason="payment plan not found (plan_key = -1)", failed_payment_id=None),
        pays.loc[pays.payment_id.isin(ref.loc[ref.index.isin(failed.index), "payment_id"]),
                 ["payment_id", "event_id", "amount", "paid_at"]].assign(
            dq_flag_reason="refund points to a FAILED payment", failed_payment_id="(failed charge)"),
    ], ignore_index=True)
    flag_ev = subs.loc[subs.flag_unknown_plan == 1, ["event_id", "event_type", "event_time", "amount"]].assign(
        dq_flag_reason="subscription event plan unknown")
    now = pd.Timestamp(end) + pd.Timedelta(hours=8)
    for f in (flag_pay, flag_ev):
        f["first_seen_at"] = now - pd.Timedelta(days=20)
        f["last_seen_at"] = now
    return dict(users=users, plans=plans, subs=subs, pays=pays, active=active, usage=usage, refbl=refbl,
                refps=refps, refvat=refvat, flag_pay=flag_pay, flag_ev=flag_ev, end=pd.DataFrame({"end": [now]}))


# ------------------------------------------------------------------ derived datasets (same logic as the SQL)
DERIVE = {
"vpm": """
CREATE OR REPLACE TEMP VIEW vpm_base AS
SELECT p.payment_id, p.event_id, CAST(p.date AS DATE) AS full_date, dayname(p.date) AS day_of_week, p.paid_at,
  p.user_key, u.country, u.device, u.user_id, p.plan_key, pl.plan_id, pl.plan_name,
  CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END AS billing_cycle,
  p.method, p.status, p.currency, p.amount, COALESCE(p.fee, 0) AS fee, COALESCE(v.vat_rate, 0) AS vat_rate,
  COALESCE(ps.partner_share, 0) AS partner_share, COALESCE(ps.partner_type, 'unknown') AS partner_type,
  COALESCE(bl.business_line, 'Unknown') AS business_line, COALESCE(bl.merchant_share, 0) AS merchant_share,
  CASE WHEN p.status IN ('SUCCESS', 'REFUNDED') THEN p.amount ELSE 0 END AS ttv,
  CASE WHEN p.status = 'FAILED' THEN p.amount ELSE 0 END AS amount_failed,
  CASE WHEN fl.payment_id IS NULL THEN 0 ELSE 1 END AS is_dq_flagged
FROM pays p JOIN users u USING (user_key) JOIN plans pl USING (plan_key)
LEFT JOIN refvat v ON v.country = u.country LEFT JOIN refps ps ON ps.method = p.method
LEFT JOIN refbl bl ON bl.plan_id = pl.plan_id
LEFT JOIN (SELECT DISTINCT payment_id FROM flag_pay) fl ON fl.payment_id = p.payment_id;
CREATE OR REPLACE TEMP VIEW vpm AS
SELECT *, ttv / (1 + vat_rate) AS gross_revenue, ttv - ttv / (1 + vat_rate) AS vat_amount,
  ttv / (1 + vat_rate) * partner_share AS partner_payout, ttv / (1 + vat_rate) * (1 - partner_share) AS platform_revenue,
  ttv / (1 + vat_rate) * (1 - partner_share) * merchant_share AS merchant_payout,
  ttv / (1 + vat_rate) * (1 - partner_share) * (1 - merchant_share) AS platform_keeps
FROM vpm_base;
CREATE OR REPLACE TEMP VIEW sev AS
SELECT s.*, u.country, u.device, u.user_id, pl.plan_name, pl.plan_id, pl.billing_period_days
FROM subs s JOIN users u USING (user_key) LEFT JOIN plans pl USING (plan_key);
CREATE OR REPLACE TEMP VIEW uday AS
SELECT x.date, x.user_key, SUM(x.events) AS events, SUM(x.plays) AS plays, SUM(x.watch_seconds) AS watch_seconds,
  u.country, u.device, u.user_id
FROM usage x JOIN users u USING (user_key) GROUP BY ALL;
""",
"payments_daily": """
SELECT full_date AS date, country, device, plan_name, billing_cycle, business_line, method, partner_type, status, currency,
  is_dq_flagged, CASE WHEN plan_key = -1 THEN 1 ELSE 0 END AS is_unknown_plan,
  CASE WHEN user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user,
  COUNT(*) AS transactions, count_if(status = 'SUCCESS') AS successful_transactions,
  count_if(status = 'FAILED') AS failed_transactions, count_if(status = 'REFUNDED') AS refund_transactions,
  SUM(CASE WHEN status = 'SUCCESS' THEN amount ELSE 0 END) AS end_user_price,
  SUM(CASE WHEN status = 'REFUNDED' THEN amount ELSE 0 END) AS refunds, SUM(ttv) AS ttv, SUM(vat_amount) AS vat_amount,
  SUM(gross_revenue) AS gross_revenue, SUM(partner_payout) AS partner_payout, SUM(platform_revenue) AS platform_revenue,
  SUM(merchant_payout) AS merchant_payout, SUM(platform_keeps) AS platform_keeps,
  SUM(CASE WHEN status = 'SUCCESS' THEN fee ELSE 0 END) AS processing_fees, SUM(amount_failed) AS revenue_at_risk
FROM vpm GROUP BY ALL""",
"payments_hourly": """
SELECT full_date AS date, hour(paid_at) AS hour_utc, day_of_week, country, method, status, is_dq_flagged,
  CASE WHEN user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user, COUNT(*) AS transactions,
  count_if(status = 'SUCCESS') AS successful_transactions, count_if(status = 'FAILED') AS failed_transactions,
  SUM(ttv) AS ttv
FROM vpm GROUP BY ALL""",
"subscription_events_daily": """
SELECT CAST(s.date AS DATE) AS date, s.event_type, COALESCE(s.reason, 'none') AS reason, s.channel, s.country, s.device,
  COALESCE(s.plan_name, 'Unknown plan') AS plan_name,
  CASE s.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END AS billing_cycle,
  COALESCE(bl.business_line, 'Unknown') AS business_line,
  CASE WHEN s.date < (SELECT MIN(date) FROM subs) + INTERVAL 60 DAY THEN 'N/A' ELSE COALESCE(s.promo_code, 'NONE') END AS promo_code,
  COALESCE(s.payment_status, 'none') AS payment_status, s.is_never_activated, s.plan_inferred,
  s.flag_unknown_plan AS is_unknown_plan, CASE WHEN fl.event_id IS NULL THEN 0 ELSE 1 END AS is_dq_flagged,
  CASE WHEN s.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user,
  COUNT(*) AS events, count_if(s.event_type = 'subscribe') AS acquisitions_attempted,
  count_if(s.event_type = 'subscribe' AND s.payment_status = 'SUCCESS') AS billable_acquisitions,
  count_if(s.event_type = 'subscribe' AND s.is_never_activated = 1) AS never_activated,
  count_if(s.event_type = 'subscribe' AND s.promo_code IS NOT NULL) AS acquisitions_with_promo,
  count_if(s.event_type = 'renew') AS renewals_due,
  count_if(s.event_type = 'renew' AND s.payment_status = 'SUCCESS') AS renewals_paid,
  count_if(s.event_type = 'cancel') AS churn,
  count_if(s.event_type = 'cancel' AND s.reason <> 'payment_failed') AS voluntary_churn,
  count_if(s.event_type = 'cancel' AND s.reason = 'payment_failed') AS involuntary_churn,
  count_if(s.event_type = 'upgrade') AS upgrades, count_if(s.event_type = 'downgrade') AS downgrades,
  SUM(COALESCE(s.amount, 0)) AS amount
FROM sev s LEFT JOIN refbl bl ON bl.plan_id = s.plan_id
LEFT JOIN (SELECT DISTINCT event_id FROM flag_ev) fl ON fl.event_id = s.event_id
GROUP BY ALL""",
"active_base_daily": """
SELECT CAST(a.date AS DATE) AS date, pl.plan_name,
  CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END AS billing_cycle,
  COALESCE(bl.business_line, 'Unknown') AS business_line, 0 AS is_unknown_plan,
  SUM(a.active_subscriptions) AS active_subscriptions,
  SUM(a.active_subscriptions * pl.price * CASE WHEN pl.billing_period_days = 365 THEN 1.0 / 12 ELSE 1.0 END) AS mrr,
  SUM(a.active_subscriptions * pl.price * CASE WHEN pl.billing_period_days = 365 THEN 1.0 ELSE 12.0 END) AS arr
FROM active a JOIN plans pl USING (plan_key) LEFT JOIN refbl bl ON bl.plan_id = pl.plan_id GROUP BY ALL""",
"usage_daily": """
SELECT CAST(date AS DATE) AS date, dayname(date) AS day_of_week, country, device,
  CASE WHEN user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user, COUNT(DISTINCT user_key) AS dau,
  SUM(events) AS events, SUM(plays) AS plays, SUM(watch_seconds) / 3600.0 AS watch_hours
FROM uday GROUP BY ALL""",
"usage_active_periods": """
SELECT p.period_type, CAST(date_trunc(p.period_type, x.date) AS DATE) AS date, x.country, x.device,
  CASE WHEN x.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user,
  COUNT(DISTINCT x.user_key) AS active_users, SUM(x.watch_seconds) / 3600.0 AS watch_hours
FROM uday x CROSS JOIN (VALUES ('week'), ('month')) p(period_type) GROUP BY ALL""",
"usage_buckets": """
WITH m AS (SELECT CAST(date_trunc('month', date) AS DATE) AS date, user_key, country, device, user_id,
             SUM(watch_seconds) / 3600.0 AS h FROM uday GROUP BY ALL)
SELECT date, country, device, CASE WHEN user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user,
  CASE WHEN h < 1 THEN '0-1 h' WHEN h < 5 THEN '1-5 h' WHEN h < 10 THEN '5-10 h' WHEN h < 20 THEN '10-20 h'
       WHEN h < 50 THEN '20-50 h' ELSE '50+ h' END AS watch_bucket, COUNT(*) AS users
FROM m GROUP BY ALL""",
"app_version_daily": """
SELECT CAST(date AS DATE) AS date, app_version, device, COUNT(DISTINCT user_key) AS users, SUM(events) AS events,
  SUM(watch_seconds) / 3600.0 AS watch_hours
FROM usage GROUP BY ALL""",
"cohort_retention": """
WITH first_sub AS (SELECT user_key, MIN(event_time) AS start_time, arg_min(plan_key, event_time) AS plan_key FROM subs
                   WHERE event_type = 'subscribe' AND payment_status = 'SUCCESS' GROUP BY user_key),
first_cancel AS (SELECT fs.user_key, MIN(c.event_time) AS cancel_time FROM first_sub fs
                 JOIN subs c ON c.user_key = fs.user_key AND c.event_type = 'cancel' AND c.event_time > fs.start_time
                 GROUP BY fs.user_key),
ld AS (SELECT MAX(event_time) AS l FROM subs),
pr AS (SELECT range AS months_since FROM range(0, 13))
SELECT CAST(date_trunc('month', fs.start_time) AS DATE) AS cohort_month, u.country,
  COALESCE(pl.plan_name, 'Unknown plan') AS plan_name, pr.months_since, COUNT(*) AS cohort_size,
  count_if(fs.start_time + to_days(CAST(30 * pr.months_since AS INTEGER)) <= ld.l) AS eligible,
  count_if(fs.start_time + to_days(CAST(30 * pr.months_since AS INTEGER)) <= ld.l AND (fc.cancel_time IS NULL
           OR fc.cancel_time > fs.start_time + to_days(CAST(30 * pr.months_since AS INTEGER)))) AS retained
FROM first_sub fs LEFT JOIN first_cancel fc USING (user_key) JOIN users u USING (user_key)
LEFT JOIN plans pl ON pl.plan_key = fs.plan_key CROSS JOIN ld CROSS JOIN pr GROUP BY ALL""",
"plan_changes_monthly": """
WITH ev AS (SELECT *, LAG(plan_key) OVER (PARTITION BY user_key ORDER BY event_time, event_id) AS prev_plan_key
            FROM sev WHERE is_never_activated = 0)
SELECT CAST(date_trunc('month', ev.date) AS DATE) AS date, ev.event_type,
  COALESCE(po.plan_name, 'Unknown plan') AS from_plan, COALESCE(pn.plan_name, 'Unknown plan') AS to_plan, ev.country,
  COUNT(*) AS changes,
  SUM(COALESCE((CASE WHEN pn.billing_period_days = 365 THEN pn.price / 12 ELSE pn.price END)
              - (CASE WHEN po.billing_period_days = 365 THEN po.price / 12 ELSE po.price END), 0)) AS mrr_delta
FROM ev LEFT JOIN plans pn ON pn.plan_key = ev.plan_key LEFT JOIN plans po ON po.plan_key = ev.prev_plan_key
WHERE ev.event_type IN ('upgrade', 'downgrade') GROUP BY ALL""",
"dq_flagged_payments": "SELECT * FROM flag_pay",
"dq_flagged_subscription_events": "SELECT * FROM flag_ev",
# ---------- KPI views
"kpi_revenue_monthly": """
WITH m AS (SELECT year(full_date) AS year, month(full_date) AS month,
  SUM(CASE WHEN status = 'SUCCESS' THEN amount ELSE 0 END) AS end_user_price,
  SUM(CASE WHEN status = 'REFUNDED' THEN amount ELSE 0 END) AS refunds, SUM(ttv) AS ttv_reported,
  SUM(vat_amount) AS vat_amount, SUM(gross_revenue) AS gross_revenue, SUM(partner_payout) AS partner_payout,
  SUM(platform_revenue) AS platform_revenue, SUM(merchant_payout) AS merchant_payout, SUM(platform_keeps) AS platform_keeps,
  SUM(CASE WHEN business_line = 'Partner services' THEN platform_keeps ELSE 0 END) AS commission_partner_services,
  SUM(CASE WHEN status = 'SUCCESS' THEN fee ELSE 0 END) AS processing_fees, SUM(amount_failed) AS revenue_at_risk,
  count_if(status = 'SUCCESS') AS successful_transactions, count_if(status = 'FAILED') AS failed_transactions,
  count_if(status = 'REFUNDED') AS refund_transactions,
  COUNT(DISTINCT CASE WHEN status = 'SUCCESS' THEN user_key END) AS paying_subscription_base
  FROM vpm GROUP BY ALL),
b AS (SELECT year(date) AS year, month(date) AS month, AVG(a) AS avg_subscription_base
      FROM (SELECT date, SUM(active_subscriptions) AS a FROM active GROUP BY date) GROUP BY ALL)
SELECT m.*, b.avg_subscription_base,
  successful_transactions / NULLIF(successful_transactions + failed_transactions, 0) AS success_rate,
  failed_transactions / NULLIF(successful_transactions + failed_transactions, 0) AS failure_rate,
  refund_transactions / NULLIF(successful_transactions, 0) AS refund_rate,
  ttv_reported / NULLIF(paying_subscription_base, 0) AS arppu_ttv, ttv_reported / NULLIF(avg_subscription_base, 0) AS arpu_ttv,
  ttv_reported / NULLIF(successful_transactions, 0) AS arpt_ttv, platform_keeps / NULLIF(ttv_reported, 0) AS keep_share
FROM m LEFT JOIN b USING (year, month)""",
"kpi_revenue_breakdown_monthly": """
SELECT year(full_date) AS year, month(full_date) AS month, business_line, plan_name, billing_cycle, method, partner_type,
  country, SUM(ttv) AS ttv_reported, SUM(gross_revenue) AS gross_revenue, SUM(platform_revenue) AS platform_revenue,
  SUM(platform_keeps) AS platform_keeps, SUM(amount_failed) AS revenue_at_risk,
  count_if(status = 'SUCCESS') AS successful_transactions, count_if(status = 'FAILED') AS failed_transactions,
  count_if(status = 'REFUNDED') AS refund_transactions,
  COUNT(DISTINCT CASE WHEN status = 'SUCCESS' THEN user_key END) AS paying_users
FROM vpm GROUP BY ALL""",
"kpi_margin_by_plan_method": """
SELECT plan_name, business_line, method, count_if(status = 'SUCCESS') AS successful_transactions, SUM(ttv) AS ttv_reported,
  SUM(vat_amount) AS vat_amount, SUM(partner_payout) AS partner_payout, SUM(merchant_payout) AS merchant_payout,
  SUM(platform_keeps) AS platform_keeps, SUM(platform_keeps) / NULLIF(SUM(ttv), 0) AS keep_share
FROM vpm WHERE plan_key <> -1 GROUP BY ALL""",
"kpi_mrr_month_end": """
SELECT date AS full_date, year(date) AS year, month(date) AS month, plan_name, billing_cycle, active_subscriptions, mrr, arr
FROM ds_active_base_daily WHERE date = last_day(date) OR date = (SELECT MAX(date) FROM ds_active_base_daily)""",
"kpi_subscriptions_daily": """
WITH a AS (SELECT CAST(date AS DATE) AS full_date, count_if(event_type = 'subscribe') AS acquisitions_attempted,
  count_if(event_type = 'subscribe' AND payment_status = 'SUCCESS') AS billable_acquisitions,
  count_if(event_type = 'subscribe' AND payment_status = 'SUCCESS') AS instant_paid_acquisitions,
  count_if(event_type = 'subscribe' AND is_never_activated = 1) AS never_activated,
  count_if(event_type = 'subscribe' AND promo_code IS NOT NULL) AS acquisitions_with_promo,
  count_if(event_type = 'subscribe' AND is_reconnection = 1) AS reconnections,
  count_if(event_type = 'renew') AS renewals_due, count_if(event_type = 'renew' AND payment_status = 'SUCCESS') AS renewals_paid,
  count_if(event_type = 'cancel') AS churn, count_if(event_type = 'cancel' AND reason <> 'payment_failed') AS voluntary_churn,
  count_if(event_type = 'cancel' AND reason = 'payment_failed') AS involuntary_churn,
  count_if(event_type = 'cancel' AND is_instant = 1) AS instant_churns,
  count_if(event_type = 'upgrade') AS upgrades, count_if(event_type = 'downgrade') AS downgrades
  FROM subs GROUP BY ALL),
b AS (SELECT CAST(date AS DATE) AS full_date, SUM(active_subscriptions) AS active_base FROM active GROUP BY ALL)
SELECT a.full_date, CAST(strftime(a.full_date, '%Y%m%d') AS INTEGER) AS date_key, a.* EXCLUDE (full_date), b.active_base,
  billable_acquisitions - churn AS net_adds, churn / NULLIF(active_base + churn, 0) AS churn_rate,
  renewals_paid / NULLIF(renewals_due, 0) AS renewal_success_rate,
  instant_churns / NULLIF(billable_acquisitions, 0) AS instant_churn_pct,
  billable_acquisitions / NULLIF(acquisitions_attempted, 0) AS billable_rate
FROM a LEFT JOIN b USING (full_date)""",
"kpi_subscriptions_monthly": """
WITH m AS (SELECT year(full_date) AS year, month(full_date) AS month,
  SUM(acquisitions_attempted) AS acquisitions_attempted, SUM(billable_acquisitions) AS billable_acquisitions,
  SUM(instant_paid_acquisitions) AS instant_paid_acquisitions, SUM(never_activated) AS never_activated,
  SUM(acquisitions_with_promo) AS acquisitions_with_promo, SUM(reconnections) AS reconnections,
  SUM(renewals_due) AS renewals_due, SUM(renewals_paid) AS renewals_paid, SUM(churn) AS churn,
  SUM(voluntary_churn) AS voluntary_churn, SUM(involuntary_churn) AS involuntary_churn, SUM(instant_churns) AS instant_churns,
  SUM(upgrades) AS upgrades, SUM(downgrades) AS downgrades, arg_min(active_base, full_date) AS base_start,
  arg_max(active_base, full_date) AS base_end, COUNT(*) AS days
  FROM ds_kpi_subscriptions_daily WHERE active_base IS NOT NULL GROUP BY ALL)
SELECT *, billable_acquisitions - churn AS net_adds, churn / NULLIF(base_start + billable_acquisitions, 0) AS churn_rate,
  renewals_paid / NULLIF(renewals_due, 0) AS renewal_success_rate,
  instant_churns / NULLIF(billable_acquisitions, 0) AS instant_churn_pct, voluntary_churn / NULLIF(churn, 0) AS voluntary_share
FROM m""",
"kpi_plan_changes_monthly": """
SELECT year(date) AS year, month(date) AS month, SUM(changes) FILTER (event_type = 'upgrade') AS upgrades,
  SUM(changes) FILTER (event_type = 'downgrade') AS downgrades,
  COALESCE(SUM(changes) FILTER (event_type = 'upgrade'), 0) - COALESCE(SUM(changes) FILTER (event_type = 'downgrade'), 0) AS net_plan_changes,
  SUM(changes) FILTER (from_plan = 'Unknown plan' OR to_plan = 'Unknown plan') AS unknown_previous_plan,
  SUM(mrr_delta) FILTER (mrr_delta > 0) AS expansion_mrr, SUM(mrr_delta) FILTER (mrr_delta < 0) AS contraction_mrr,
  SUM(mrr_delta) AS net_change_mrr, 0 AS upgrades_lowering_mrr, 0 AS downgrades_raising_mrr
FROM ds_plan_changes_monthly GROUP BY ALL""",
"kpi_dormant_subscribers": """
WITH cur AS (SELECT user_key, arg_max(plan_key, event_time) AS plan_key, arg_max(event_type, event_time) AS last_type,
             arg_max(is_never_activated, event_time) AS na FROM subs GROUP BY user_key),
recent AS (SELECT DISTINCT user_key FROM usage WHERE date > (SELECT MAX(date) FROM usage) - INTERVAL 7 DAY)
SELECT pl.plan_name, COUNT(*) AS active_subscribers, COUNT(r.user_key) AS used_last_7_days,
  COUNT(*) - COUNT(r.user_key) AS dormant_subscribers, 1 - COUNT(r.user_key) / COUNT(*) AS dormant_share
FROM cur JOIN plans pl USING (plan_key) LEFT JOIN recent r USING (user_key)
WHERE last_type <> 'cancel' AND na = 0 GROUP BY ALL""",
"kpi_cohort_retention": """
SELECT cohort_month, SUM(cohort_size) FILTER (months_since = 0) AS cohort_size,
  SUM(eligible) FILTER (months_since = 1) AS eligible_30d, SUM(retained) FILTER (months_since = 1) AS retained_30d,
  SUM(eligible) FILTER (months_since = 2) AS eligible_60d, SUM(retained) FILTER (months_since = 2) AS retained_60d
FROM ds_cohort_retention GROUP BY ALL""",
"kpi_customer_value": """
WITH pu AS (SELECT user_key, MIN(paid_at) FILTER (status = 'SUCCESS') AS f, MAX(paid_at) FILTER (status = 'SUCCESS') AS l,
            count_if(status = 'SUCCESS') AS payments, count_if(status = 'FAILED') AS failures FROM vpm GROUP BY user_key),
p AS (SELECT AVG(amount) AS avg_payment, MEDIAN(amount) AS median_payment FROM vpm WHERE status = 'SUCCESS'),
r AS (SELECT AVG(r.arpu_ttv) AS arpu_month, AVG(s.churn_rate) AS churn_rate_month
      FROM ds_kpi_revenue_monthly r JOIN ds_kpi_subscriptions_monthly s USING (year, month))
SELECT count_if(payments > 0) AS paying_users, AVG(payments) FILTER (payments > 0) AS payments_per_paying_user,
  AVG(date_diff('day', f, l)) FILTER (payments > 0) AS lifetime_days_avg, count_if(failures >= 2) AS users_with_2plus_failures,
  MAX(p.avg_payment) AS avg_payment, MAX(p.median_payment) AS median_payment, MAX(r.arpu_month) AS arpu_month,
  MAX(r.churn_rate_month) AS churn_rate_month, MAX(r.arpu_month) / NULLIF(MAX(r.churn_rate_month), 0) AS clv_estimate
FROM pu CROSS JOIN p CROSS JOIN r""",
"kpi_payments_time": """
SELECT day_of_week, hour_utc, SUM(successful_transactions) AS successful_transactions,
  SUM(failed_transactions) AS failed_transactions, SUM(ttv) AS ttv_reported,
  SUM(successful_transactions) / NULLIF(SUM(successful_transactions) + SUM(failed_transactions), 0) AS success_rate
FROM ds_payments_hourly GROUP BY ALL""",
"kpi_engagement_daily": """
WITH u AS (SELECT date, dayname(date) AS day_of_week, COUNT(DISTINCT user_key) AS dau, SUM(events) AS events,
           SUM(plays) AS plays, SUM(watch_seconds) / 3600.0 AS watch_hours FROM uday GROUP BY ALL),
b AS (SELECT date, SUM(active_subscriptions) AS active_base FROM active GROUP BY ALL)
SELECT CAST(u.date AS DATE) AS full_date, day_of_week, dau, events, plays, watch_hours, watch_hours / NULLIF(dau, 0) AS watch_hours_per_user,
  plays / NULLIF(events, 0) AS play_share, active_base, dau / NULLIF(active_base, 0) AS engaged_share_of_base
FROM u JOIN b USING (date)""",
"kpi_engagement_monthly": """
WITH m AS (SELECT year(date) AS year, month(date) AS month, COUNT(DISTINCT user_key) AS mau,
           SUM(watch_seconds) / 3600.0 AS watch_hours FROM uday GROUP BY ALL),
d AS (SELECT year(full_date) AS year, month(full_date) AS month, AVG(dau) AS avg_dau FROM ds_kpi_engagement_daily GROUP BY ALL)
SELECT year, month, mau, avg_dau, avg_dau / NULLIF(mau, 0) AS stickiness_dau_mau, watch_hours,
  watch_hours / NULLIF(mau, 0) AS watch_hours_per_mau
FROM m JOIN d USING (year, month)""",
"kpi_app_version_daily": """
SELECT date AS full_date, app_version, SUM(events) AS events, SUM(watch_hours) AS watch_hours,
  SUM(events) / SUM(SUM(events)) OVER (PARTITION BY date) AS events_share
FROM ds_app_version_daily GROUP BY date, app_version""",
"kpi_promo_performance": """
WITH s AS (SELECT * FROM subs WHERE event_type = 'subscribe' AND promo_code IS NOT NULL),
lc AS (SELECT DISTINCT s.event_id FROM s JOIN subs c ON c.user_key = s.user_key AND c.event_type = 'cancel'
       AND c.event_time > s.event_time)
SELECT s.promo_code, COUNT(*) AS acquisitions_attempted, count_if(payment_status = 'SUCCESS') AS billable_acquisitions,
  count_if(payment_status = 'SUCCESS') / COUNT(*) AS billable_rate,
  count_if(payment_status = 'SUCCESS' AND lc.event_id IS NOT NULL) AS churned_by_end,
  count_if(payment_status = 'SUCCESS' AND lc.event_id IS NOT NULL) / NULLIF(count_if(payment_status = 'SUCCESS'), 0) AS churned_share
FROM s LEFT JOIN lc USING (event_id) GROUP BY ALL""",
"kpi_data_quality": """
SELECT * FROM (VALUES
  ('subscription events with plan inferred', (SELECT SUM(plan_inferred) FROM subs)),
  ('subscription events still unknown plan', (SELECT SUM(flag_unknown_plan) FROM subs)),
  ('subscribes never activated (first payment failed)', (SELECT SUM(is_never_activated) FROM subs)),
  ('payments on unknown plan', (SELECT COUNT(*) FROM pays WHERE plan_key = -1)),
  ('refunds of FAILED payments', (SELECT count_if(dq_flag_reason LIKE 'refund%') FROM flag_pay)),
  ('ref gap: payments whose country has no VAT row (expect 0)', 0),
  ('ref gap: payments whose method has no partner row (expect 0)', 0),
  ('ref gap: payments whose plan has no business-line row (expect 0)', 0)
) t(check_name, value)""",
}


def _dq_checks() -> list[dict]:
    p = REPO / "config" / "dl_dq_checks.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
        return [{k: r.get(k) for k in ("check_id", "check_name", "dimension", "severity", "target_table", "threshold")}
                for r in rows if r.get("is_active", True)]
    except (OSError, ValueError):
        return [{"check_id": "duplicate_payment_id", "check_name": "A payment_id appears only once", "dimension": "uniqueness",
                 "severity": "CRITICAL", "target_table": "gold.fact_payment", "threshold": "0 rows"}]


def _dq_results(end: dt.date, flagged: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    checks, rows = _dq_checks(), []
    n_ref = int((flagged.dq_flag_reason.str.startswith("refund")).sum())
    n_unk = int((flagged.dq_flag_reason.str.startswith("payment plan")).sum())
    for i in range(60, -1, -1):
        day = end - dt.timedelta(days=i)
        run = f"demo-{day:%Y%m%d}-1000"
        ts0 = pd.Timestamp(day) + pd.Timedelta(hours=8, minutes=int(rng.integers(5, 40)))
        for j, c in enumerate(checks):
            cid = c["check_id"]
            if cid == "refund_of_failed_payment":
                val, st = max(1, n_ref - i // 10), "FAIL"
            elif cid == "payment_unknown_plan":
                val, st = max(1, n_unk - i // 12), "FAIL"
            elif rng.random() < 0.025:
                val, st = int(rng.integers(1, 40)), "FAIL"
            else:
                val, st = 0, "PASS"
            table = str(c.get("target_table") or "").split(".")[-1]
            rows.append(dict(date=day, executed_at=ts0 + pd.Timedelta(seconds=7 * j), pipeline_run_id=run, check_id=cid,
                             check_name=c.get("check_name"), dimension=c.get("dimension") or "other",
                             severity=c.get("severity"), table_name=table, threshold=c.get("threshold"), status=st,
                             result_value=val, duration_ms=int(rng.integers(900, 6000)), error="",
                             sample="" if st == "PASS" else f"{val} row(s), e.g. key=DEMO{j:04d}"))
    return pd.DataFrame(rows)


def _kpi_dictionary() -> pd.DataFrame:
    """Read the real KPI list from sql/views/kpi_dictionary.sql (so the catalog matches the repo)."""
    p = REPO / "sql" / "views" / "kpi_dictionary.sql"
    rows = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if "ROW (" not in line:
                continue
            vals = []
            for m in re.finditer(r"(U&)?'((?:[^']|'')*)'", line):
                s = m.group(2).replace("''", "'")
                if m.group(1):
                    s = re.sub(r"\\([0-9A-Fa-f]{4})", lambda x: chr(int(x.group(1), 16)), s)
                vals.append(s)
            if len(vals) == 6:
                rows.append(vals)
    except OSError:
        pass
    if not rows:
        rows = [["Revenue", "TTV reported", "End user price after refunds", "SUM(amount) WHERE SUCCESS or REFUNDED",
                 "flow", "kpi_revenue_monthly"]]
    return pd.DataFrame(rows, columns=["kpi_group", "kpi_name", "definition", "formula", "kpi_type", "view_name"])


ORDER = ["payments_daily", "payments_hourly", "subscription_events_daily", "active_base_daily", "usage_daily",
         "usage_active_periods", "usage_buckets", "app_version_daily", "cohort_retention", "plan_changes_monthly",
         "dq_flagged_payments", "dq_flagged_subscription_events", "kpi_revenue_monthly", "kpi_revenue_breakdown_monthly",
         "kpi_margin_by_plan_method", "kpi_mrr_month_end", "kpi_subscriptions_daily", "kpi_subscriptions_monthly",
         "kpi_plan_changes_monthly", "kpi_dormant_subscribers", "kpi_cohort_retention", "kpi_customer_value",
         "kpi_payments_time", "kpi_engagement_daily", "kpi_engagement_monthly", "kpi_app_version_daily",
         "kpi_promo_performance", "kpi_data_quality"]


def build(end: dt.date | None = None) -> dict[str, pd.DataFrame]:
    """Every dataset of the contract, as conformed DataFrames."""
    end = end or (dt.date.today() - dt.timedelta(days=1))
    world = simulate(end)
    con = duckdb.connect()
    for k, v in world.items():
        con.register(k, v)
    con.execute(DERIVE["vpm"])
    out: dict[str, pd.DataFrame] = {}
    for name in ORDER:
        df = con.execute(DERIVE[name]).df()
        out[name] = conform(df, name)
        con.register(f"ds_{name}", out[name])
    out["dq_results"] = conform(_dq_results(end, world["flag_pay"], np.random.default_rng(11)), "dq_results")
    out["kpi_dictionary"] = conform(_kpi_dictionary(), "kpi_dictionary")
    con.close()
    missing = set(DATASETS) - set(out)
    if missing:
        raise RuntimeError(f"demo data does not build: {sorted(missing)}")
    return out


def ensure_demo(force: bool = False) -> Path:
    """Write the demo Parquet files once per day (cheap to call: returns at once when they exist)."""
    end = dt.date.today() - dt.timedelta(days=1)
    mpath = DEMO_DIR / "manifest.json"
    if not force and mpath.exists():
        try:
            m = json.loads(mpath.read_text(encoding="utf-8"))
            if m.get("demo_end") == end.isoformat() and m.get("version") == DEMO_VERSION and \
                    all((DEMO_DIR / f"{n}.parquet").exists() for n in DATASETS):
                return DEMO_DIR
        except (OSError, ValueError):
            pass
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    data = build(end)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    manifest = {"client": "demo", "mode": "demo", "version": DEMO_VERSION, "demo_end": end.isoformat(),
                "refreshed_at": now, "last_bytes_scanned": 0, "datasets": {}}
    for name, df in data.items():
        df.to_parquet(DEMO_DIR / f"{name}.parquet", index=False)
        manifest["datasets"][name] = {"status": "ok", "rows": len(df), "bytes_scanned": 0, "refreshed_at": now}
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return DEMO_DIR


if __name__ == "__main__":
    import time
    t = time.time()
    d = ensure_demo(force=True)
    print(f"demo data written to {d} in {time.time() - t:.1f}s")
