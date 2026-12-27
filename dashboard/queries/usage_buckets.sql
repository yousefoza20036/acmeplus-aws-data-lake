-- Usage distribution: users per month by their total watch hours in that month.
WITH m AS (
  SELECT CAST(date_trunc('month', d.full_date) AS date) AS date, f.user_key, SUM(f.watch_seconds) / 3.6E3 AS h
  FROM {gold_db}.fact_usage_daily f
  JOIN {gold_db}.dim_date d ON d.date_key = f.date_key
  WHERE f.exclude_from_kpi = 0
  GROUP BY 1, 2
)
SELECT
  m.date
, COALESCE(u.country, 'Unknown') AS country
, COALESCE(u.device, 'unknown') AS device
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, CASE WHEN m.h < 1 THEN '0-1 h' WHEN m.h < 5 THEN '1-5 h' WHEN m.h < 10 THEN '5-10 h'
       WHEN m.h < 20 THEN '10-20 h' WHEN m.h < 50 THEN '20-50 h' ELSE '50+ h' END AS watch_bucket
, COUNT(*) AS users
FROM m JOIN {gold_db}.dim_user u ON u.user_key = m.user_key
GROUP BY 1, 2, 3, 4, 5
