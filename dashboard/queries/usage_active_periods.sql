-- WAU and MAU: distinct users per week / month (a distinct count is recounted, never summed from days).
WITH uday AS (
  SELECT d.full_date, f.user_key, f.watch_seconds
  FROM {gold_db}.fact_usage_daily f
  JOIN {gold_db}.dim_date d ON d.date_key = f.date_key
  WHERE f.exclude_from_kpi = 0
)
SELECT 'week' AS period_type, CAST(date_trunc('week', x.full_date) AS date) AS date
, COALESCE(u.country, 'Unknown') AS country, COALESCE(u.device, 'unknown') AS device
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(DISTINCT x.user_key) AS active_users, SUM(x.watch_seconds) / 3.6E3 AS watch_hours
FROM uday x JOIN {gold_db}.dim_user u ON u.user_key = x.user_key
GROUP BY 1, 2, 3, 4, 5
UNION ALL
SELECT 'month' AS period_type, CAST(date_trunc('month', x.full_date) AS date) AS date
, COALESCE(u.country, 'Unknown') AS country, COALESCE(u.device, 'unknown') AS device
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(DISTINCT x.user_key) AS active_users, SUM(x.watch_seconds) / 3.6E3 AS watch_hours
FROM uday x JOIN {gold_db}.dim_user u ON u.user_key = x.user_key
GROUP BY 1, 2, 3, 4, 5
