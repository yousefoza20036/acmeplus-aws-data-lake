-- Payments per day x hour (UTC) for the time-of-day charts.
SELECT
  p.full_date AS date
, hour(p.paid_at) AS hour_utc
, p.day_of_week
, p.country
, p.method
, p.status
, CASE WHEN fl.payment_id IS NULL THEN 0 ELSE 1 END AS is_dq_flagged
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(*) AS transactions
, COUNT_IF(p.status = 'SUCCESS') AS successful_transactions
, COUNT_IF(p.status = 'FAILED') AS failed_transactions
, SUM(p.ttv) AS ttv
FROM {kpi_db}.v_payment_money p
JOIN {gold_db}.dim_user u ON u.user_key = p.user_key
LEFT JOIN (SELECT DISTINCT payment_id FROM {dq_db}.dq_flagged_payments) fl ON fl.payment_id = p.payment_id
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8
