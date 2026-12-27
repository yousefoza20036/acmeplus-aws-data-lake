"""The dataset contract: every Parquet file the dashboard reads, with its columns and types.

`sync.py` (live, from Athena) and `demo_data.py` (synthetic) must both produce exactly these columns,
so every page works the same in DEMO and LIVE mode. Types: date, ts, str, int, float.

kind:
  fact  = small aggregate pulled with our own SELECT (dashboard/queries/<name>.sql); the global filters apply
  kpi   = an Athena KPI view copied as is (SELECT * FROM <kpi_db>.<name>)
  dq    = a data-quality table copied from <dq_db>
date_col: the column the date filter uses (monthly views get a `date` = first day of the month in DuckDB)
"""
from __future__ import annotations

import pandas as pd

S, I, F, D, T = "str", "int", "float", "date", "ts"


def _cols(spec: str) -> dict[str, str]:
    """'a:str b:int' -> {'a': 'str', 'b': 'int'}"""
    out = {}
    for part in spec.split():
        name, typ = part.split(":")
        out[name] = typ
    return out


DATASETS: dict[str, dict] = {
    # ---------- facts (filterable) ----------
    "payments_daily": dict(kind="fact", date_col="date", grain="day", label="Payments per day", columns=_cols(
        "date:date country:str device:str plan_name:str billing_cycle:str business_line:str method:str "
        "partner_type:str status:str currency:str is_dq_flagged:int is_unknown_plan:int is_test_user:int "
        "transactions:int successful_transactions:int failed_transactions:int refund_transactions:int "
        "end_user_price:float refunds:float ttv:float vat_amount:float gross_revenue:float partner_payout:float "
        "platform_revenue:float merchant_payout:float platform_keeps:float processing_fees:float revenue_at_risk:float")),
    "payments_hourly": dict(kind="fact", date_col="date", grain="day", label="Payments per hour", columns=_cols(
        "date:date hour_utc:int day_of_week:str country:str method:str status:str is_dq_flagged:int "
        "is_test_user:int transactions:int successful_transactions:int failed_transactions:int ttv:float")),
    "subscription_events_daily": dict(kind="fact", date_col="date", grain="day", label="Subscription events per day",
        columns=_cols(
        "date:date event_type:str reason:str channel:str country:str device:str plan_name:str billing_cycle:str "
        "business_line:str promo_code:str payment_status:str is_never_activated:int plan_inferred:int "
        "is_unknown_plan:int is_dq_flagged:int is_test_user:int events:int acquisitions_attempted:int "
        "billable_acquisitions:int never_activated:int acquisitions_with_promo:int renewals_due:int "
        "renewals_paid:int churn:int voluntary_churn:int involuntary_churn:int upgrades:int downgrades:int "
        "amount:float")),
    "active_base_daily": dict(kind="fact", date_col="date", grain="day", label="Active subscriptions + MRR per day",
        columns=_cols("date:date plan_name:str billing_cycle:str business_line:str is_unknown_plan:int "
                      "active_subscriptions:int mrr:float arr:float")),
    "usage_daily": dict(kind="fact", date_col="date", grain="day", label="Usage per day", columns=_cols(
        "date:date day_of_week:str country:str device:str is_test_user:int dau:int events:int plays:int "
        "watch_hours:float")),
    "usage_active_periods": dict(kind="fact", date_col="date", grain="period", label="Weekly / monthly active users",
        columns=_cols("period_type:str date:date country:str device:str is_test_user:int active_users:int "
                      "watch_hours:float")),
    "usage_buckets": dict(kind="fact", date_col="date", grain="month", label="Users by monthly watch hours",
        columns=_cols("date:date country:str device:str is_test_user:int watch_bucket:str users:int")),
    "app_version_daily": dict(kind="fact", date_col="date", grain="day", label="App versions per day", columns=_cols(
        "date:date app_version:str device:str users:int events:int watch_hours:float")),
    "cohort_retention": dict(kind="fact", date_col="cohort_month", grain="month", label="Cohort retention (30-day periods)",
        columns=_cols("cohort_month:date country:str plan_name:str months_since:int cohort_size:int "
                      "eligible:int retained:int")),
    "plan_changes_monthly": dict(kind="fact", date_col="date", grain="month", label="Plan changes per month",
        columns=_cols("date:date event_type:str from_plan:str to_plan:str country:str changes:int mrr_delta:float")),
    # ---------- data quality ----------
    "dq_results": dict(kind="dq", date_col="date", grain="day", label="DQ check results", columns=_cols(
        "date:date executed_at:ts pipeline_run_id:str check_id:str check_name:str dimension:str severity:str "
        "table_name:str threshold:str status:str result_value:int duration_ms:int error:str sample:str")),
    "dq_flagged_payments": dict(kind="dq", date_col=None, grain=None, label="Flagged payments", columns=_cols(
        "dq_flag_reason:str first_seen_at:ts last_seen_at:ts payment_id:str event_id:str amount:float "
        "paid_at:ts failed_payment_id:str")),
    "dq_flagged_subscription_events": dict(kind="dq", date_col=None, grain=None, label="Flagged subscription events",
        columns=_cols("dq_flag_reason:str first_seen_at:ts last_seen_at:ts event_id:str event_type:str "
                      "event_time:ts amount:float")),
    # ---------- KPI views (copied as they are) ----------
    "kpi_revenue_monthly": dict(kind="kpi", date_col="date", grain="month", label="Revenue per month", columns=_cols(
        "year:int month:int end_user_price:float refunds:float ttv_reported:float vat_amount:float "
        "gross_revenue:float partner_payout:float platform_revenue:float merchant_payout:float platform_keeps:float "
        "commission_partner_services:float processing_fees:float revenue_at_risk:float successful_transactions:int "
        "failed_transactions:int refund_transactions:int paying_subscription_base:int avg_subscription_base:float "
        "success_rate:float failure_rate:float refund_rate:float arppu_ttv:float arpu_ttv:float arpt_ttv:float "
        "keep_share:float")),
    "kpi_revenue_breakdown_monthly": dict(kind="kpi", date_col="date", grain="month", label="Revenue breakdown per month",
        columns=_cols(
        "year:int month:int business_line:str plan_name:str billing_cycle:str method:str partner_type:str "
        "country:str ttv_reported:float gross_revenue:float platform_revenue:float platform_keeps:float "
        "revenue_at_risk:float successful_transactions:int failed_transactions:int refund_transactions:int "
        "paying_users:int")),
    "kpi_margin_by_plan_method": dict(kind="kpi", date_col=None, grain=None, label="Margin by plan x method",
        columns=_cols(
        "plan_name:str business_line:str method:str successful_transactions:int ttv_reported:float "
        "vat_amount:float partner_payout:float merchant_payout:float platform_keeps:float keep_share:float")),
    "kpi_mrr_month_end": dict(kind="kpi", date_col="date", grain="month", label="MRR at month end", columns=_cols(
        "full_date:date year:int month:int plan_name:str billing_cycle:str active_subscriptions:int mrr:float "
        "arr:float")),
    "kpi_subscriptions_daily": dict(kind="kpi", date_col="date", grain="day", label="Subscriptions per day",
        columns=_cols(
        "full_date:date date_key:int acquisitions_attempted:int billable_acquisitions:int "
        "instant_paid_acquisitions:int never_activated:int acquisitions_with_promo:int reconnections:int "
        "renewals_due:int renewals_paid:int churn:int voluntary_churn:int involuntary_churn:int instant_churns:int "
        "upgrades:int downgrades:int active_base:int net_adds:int churn_rate:float renewal_success_rate:float "
        "instant_churn_pct:float billable_rate:float")),
    "kpi_subscriptions_monthly": dict(kind="kpi", date_col="date", grain="month", label="Subscriptions per month",
        columns=_cols(
        "year:int month:int acquisitions_attempted:int billable_acquisitions:int instant_paid_acquisitions:int "
        "never_activated:int acquisitions_with_promo:int reconnections:int renewals_due:int renewals_paid:int "
        "churn:int voluntary_churn:int involuntary_churn:int instant_churns:int upgrades:int downgrades:int "
        "base_start:int base_end:int days:int net_adds:int churn_rate:float renewal_success_rate:float "
        "instant_churn_pct:float voluntary_share:float")),
    "kpi_plan_changes_monthly": dict(kind="kpi", date_col="date", grain="month", label="Plan changes (KPI view)",
        columns=_cols(
        "year:int month:int upgrades:int downgrades:int net_plan_changes:int unknown_previous_plan:int "
        "expansion_mrr:float contraction_mrr:float net_change_mrr:float upgrades_lowering_mrr:int "
        "downgrades_raising_mrr:int")),
    "kpi_dormant_subscribers": dict(kind="kpi", date_col=None, grain=None, label="Dormant subscribers", columns=_cols(
        "plan_name:str active_subscribers:int used_last_7_days:int dormant_subscribers:int dormant_share:float")),
    "kpi_cohort_retention": dict(kind="kpi", date_col="cohort_month", grain="month", label="Cohort retention 30/60 d",
        columns=_cols("cohort_month:date cohort_size:int eligible_30d:int retained_30d:int eligible_60d:int "
                      "retained_60d:int")),
    "kpi_customer_value": dict(kind="kpi", date_col=None, grain=None, label="Customer value", columns=_cols(
        "paying_users:int payments_per_paying_user:float lifetime_days_avg:float users_with_2plus_failures:int "
        "avg_payment:float median_payment:float arpu_month:float churn_rate_month:float clv_estimate:float")),
    "kpi_payments_time": dict(kind="kpi", date_col=None, grain=None, label="Payments by weekday x hour", columns=_cols(
        "day_of_week:str hour_utc:int successful_transactions:int failed_transactions:int ttv_reported:float "
        "success_rate:float")),
    "kpi_engagement_daily": dict(kind="kpi", date_col="date", grain="day", label="Engagement per day", columns=_cols(
        "full_date:date day_of_week:str dau:int events:int plays:int watch_hours:float watch_hours_per_user:float "
        "play_share:float active_base:int engaged_share_of_base:float")),
    "kpi_engagement_monthly": dict(kind="kpi", date_col="date", grain="month", label="Engagement per month",
        columns=_cols("year:int month:int mau:int avg_dau:float stickiness_dau_mau:float watch_hours:float "
                      "watch_hours_per_mau:float")),
    "kpi_app_version_daily": dict(kind="kpi", date_col="date", grain="day", label="App versions (KPI view)",
        columns=_cols("full_date:date app_version:str events:int watch_hours:float events_share:float")),
    "kpi_promo_performance": dict(kind="kpi", date_col=None, grain=None, label="Promo performance", columns=_cols(
        "promo_code:str acquisitions_attempted:int billable_acquisitions:int billable_rate:float churned_by_end:int "
        "churned_share:float")),
    "kpi_data_quality": dict(kind="kpi", date_col=None, grain=None, label="Data-quality counts", columns=_cols(
        "check_name:str value:int")),
    "kpi_dictionary": dict(kind="kpi", date_col=None, grain=None, label="KPI dictionary", columns=_cols(
        "kpi_group:str kpi_name:str definition:str formula:str kpi_type:str view_name:str")),
}

_PANDAS = {S: "string", I: "Int64", F: "Float64"}


def conform(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Return df with exactly the contract columns, in order, with the contract types.
    Raises ValueError when a column is missing (a view changed: better loud than wrong)."""
    cols = DATASETS[name]["columns"]
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"{name}: columns missing from the source: {missing}")
    out = pd.DataFrame(index=range(len(df)))
    src = df.reset_index(drop=True)
    for c, typ in cols.items():
        s = src[c]
        if typ == D:
            out[c] = pd.to_datetime(s, errors="coerce").dt.normalize().astype("datetime64[ms]")
        elif typ == T:
            ts = pd.to_datetime(s, errors="coerce", utc=True)
            out[c] = ts.dt.tz_localize(None).astype("datetime64[ms]")
        elif typ == I:
            out[c] = pd.to_numeric(s, errors="coerce").round().astype("Int64")
        elif typ == F:
            out[c] = pd.to_numeric(s, errors="coerce").astype("Float64")
        else:
            out[c] = s.astype("string")
    return out


def date_columns(name: str) -> list[str]:
    return [c for c, t in DATASETS[name]["columns"].items() if t in (D, T)]
