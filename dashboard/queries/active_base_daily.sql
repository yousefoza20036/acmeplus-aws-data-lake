-- Active subscriptions + MRR / ARR per day and plan (same formula as kpi_mrr_month_end, for every day).
SELECT
  d.full_date AS date
, pl.plan_name
, CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END AS billing_cycle
, COALESCE(bl.business_line, 'Unknown') AS business_line
, CASE WHEN s.plan_key = -1 THEN 1 ELSE 0 END AS is_unknown_plan
, SUM(s.active_subscriptions) AS active_subscriptions
, SUM(s.active_subscriptions * COALESCE(pl.price, 0)
      * CASE WHEN pl.billing_period_days = 365 THEN 1E0 / 12 ELSE 1E0 END) AS mrr
, SUM(s.active_subscriptions * COALESCE(pl.price, 0)
      * CASE WHEN pl.billing_period_days = 365 THEN 1E0 ELSE 1.2E1 END) AS arr
FROM {gold_db}.fact_active_subscriptions_daily s
JOIN {gold_db}.dim_date d ON d.date_key = s.date_key
JOIN {gold_db}.dim_plan pl ON pl.plan_key = s.plan_key
LEFT JOIN {kpi_db}.ref_business_line_by_plan bl ON bl.plan_id = pl.plan_id
GROUP BY 1, 2, 3, 4, 5
