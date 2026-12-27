-- Subscription events per day x every dimension. Counters follow kpi_subscriptions_daily.
SELECT
  d.full_date AS date
, f.event_type
, COALESCE(f.reason, 'none') AS reason
, COALESCE(f.channel, 'unknown') AS channel
, COALESCE(u.country, 'Unknown') AS country
, COALESCE(u.device, 'unknown') AS device
, COALESCE(pl.plan_name, 'Unknown plan') AS plan_name
, CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END AS billing_cycle
, COALESCE(bl.business_line, 'Unknown') AS business_line
, CASE WHEN f.promo_key = -2 THEN 'N/A' WHEN f.promo_key = 0 THEN 'NONE'
       ELSE COALESCE(pr.promo_code, 'UNKNOWN') END AS promo_code
, COALESCE(f.payment_status, 'none') AS payment_status
, f.is_never_activated
, f.plan_inferred
, f.flag_unknown_plan AS is_unknown_plan
, CASE WHEN fl.event_id IS NULL THEN 0 ELSE 1 END AS is_dq_flagged
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(*) AS events
, COUNT_IF(f.event_type = 'subscribe') AS acquisitions_attempted
, COUNT_IF(f.event_type = 'subscribe' AND f.payment_status = 'SUCCESS') AS billable_acquisitions
, COUNT_IF(f.event_type = 'subscribe' AND f.is_never_activated = 1) AS never_activated
, COUNT_IF(f.event_type = 'subscribe' AND f.promo_key > 0) AS acquisitions_with_promo
, COUNT_IF(f.event_type = 'renew') AS renewals_due
, COUNT_IF(f.event_type = 'renew' AND f.payment_status = 'SUCCESS') AS renewals_paid
, COUNT_IF(f.event_type = 'cancel') AS churn
, COUNT_IF(f.event_type = 'cancel' AND f.reason <> 'payment_failed') AS voluntary_churn
, COUNT_IF(f.event_type = 'cancel' AND f.reason = 'payment_failed') AS involuntary_churn
, COUNT_IF(f.event_type = 'upgrade') AS upgrades
, COUNT_IF(f.event_type = 'downgrade') AS downgrades
, SUM(COALESCE(f.amount, 0)) AS amount
FROM {gold_db}.fact_subscription_event f
JOIN {gold_db}.dim_date d ON d.date_key = f.date_key
LEFT JOIN {gold_db}.dim_user u ON u.user_key = f.user_key
LEFT JOIN {gold_db}.dim_plan pl ON pl.plan_key = f.plan_key
LEFT JOIN {kpi_db}.ref_business_line_by_plan bl ON bl.plan_id = pl.plan_id
LEFT JOIN {gold_db}.dim_promo pr ON pr.promo_key = f.promo_key
LEFT JOIN (SELECT DISTINCT event_id FROM {dq_db}.dq_flagged_subscription_events) fl ON fl.event_id = f.event_id
WHERE f.exclude_from_kpi = 0 AND f.user_key <> -1
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16
