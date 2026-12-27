-- App version adoption per day and device.
SELECT
  d.full_date AS date
, COALESCE(a.app_version, 'unknown') AS app_version
, COALESCE(a.device, 'unknown') AS device
, SUM(a.users) AS users
, SUM(a.events) AS events
, SUM(a.watch_seconds) / 3.6E3 AS watch_hours
FROM {gold_db}.agg_usage_app_version_daily a
JOIN {gold_db}.dim_date d ON d.date_key = a.date_key
GROUP BY 1, 2, 3
