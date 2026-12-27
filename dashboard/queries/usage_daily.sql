-- Daily usage per country x device (each user has one country and one device in dim_user, so DAU adds up).
SELECT
  d.full_date AS date
, d.day_of_week
, COALESCE(u.country, 'Unknown') AS country
, COALESCE(u.device, 'unknown') AS device
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(DISTINCT f.user_key) AS dau
, SUM(f.events) AS events
, SUM(f.plays) AS plays
, SUM(f.watch_seconds) / 3.6E3 AS watch_hours
FROM {gold_db}.fact_usage_daily f
JOIN {gold_db}.dim_date d ON d.date_key = f.date_key
JOIN {gold_db}.dim_user u ON u.user_key = f.user_key
WHERE f.exclude_from_kpi = 0
GROUP BY 1, 2, 3, 4, 5
