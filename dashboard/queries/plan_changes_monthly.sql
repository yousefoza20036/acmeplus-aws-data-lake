-- Plan changes per month: from plan -> to plan (Sankey); MRR change by monthly value (as kpi_plan_changes_monthly).
WITH ev AS (
  SELECT f.event_id, f.user_key, f.event_type, f.date_key, f.plan_key
  , LAG(f.plan_key) OVER (PARTITION BY f.user_key ORDER BY f.event_time ASC, f.event_id ASC) AS prev_plan_key
  FROM {gold_db}.fact_subscription_event f
  WHERE f.user_key <> -1 AND f.exclude_from_kpi = 0 AND f.is_never_activated = 0
)
SELECT
  CAST(date_trunc('month', d.full_date) AS date) AS date
, ev.event_type
, COALESCE(p_old.plan_name, 'Unknown plan') AS from_plan
, COALESCE(p_new.plan_name, 'Unknown plan') AS to_plan
, COALESCE(u.country, 'Unknown') AS country
, COUNT(*) AS changes
, SUM(COALESCE((CASE WHEN p_new.billing_period_days = 365 THEN p_new.price / 12 ELSE p_new.price END)
             - (CASE WHEN p_old.billing_period_days = 365 THEN p_old.price / 12 ELSE p_old.price END), 0)) AS mrr_delta
FROM ev
JOIN {gold_db}.dim_date d ON d.date_key = ev.date_key
LEFT JOIN {gold_db}.dim_plan p_new ON p_new.plan_key = ev.plan_key
LEFT JOIN {gold_db}.dim_plan p_old ON p_old.plan_key = ev.prev_plan_key
LEFT JOIN {gold_db}.dim_user u ON u.user_key = ev.user_key
WHERE ev.event_type IN ('upgrade', 'downgrade')
GROUP BY 1, 2, 3, 4, 5
