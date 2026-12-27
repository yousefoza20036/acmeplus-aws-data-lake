-- Cohort retention in 30-day periods (0..12), per sign-up month x country x first plan.
-- Same definition as kpi_cohort_retention (first paid subscribe, first later cancel, only periods already reached).
WITH first_sub AS (
  SELECT user_key, MIN(event_time) AS start_time, min_by(plan_key, event_time) AS plan_key
  FROM {gold_db}.fact_subscription_event
  WHERE event_type = 'subscribe' AND payment_status = 'SUCCESS' AND user_key <> -1
  GROUP BY user_key
)
, first_cancel AS (
  SELECT fs.user_key, MIN(c.event_time) AS cancel_time
  FROM first_sub fs
  JOIN {gold_db}.fact_subscription_event c
    ON c.user_key = fs.user_key AND c.event_type = 'cancel' AND c.event_time > fs.start_time
  GROUP BY fs.user_key
)
, last_day AS (SELECT MAX(event_time) AS l FROM {gold_db}.fact_subscription_event)
, periods AS (SELECT p AS months_since FROM UNNEST(sequence(0, 12)) AS t(p))
SELECT
  CAST(date_trunc('month', fs.start_time) AS date) AS cohort_month
, COALESCE(u.country, 'Unknown') AS country
, COALESCE(pl.plan_name, 'Unknown plan') AS plan_name
, pr.months_since
, COUNT(*) AS cohort_size
, COUNT_IF(date_add('day', 30 * pr.months_since, fs.start_time) <= ld.l) AS eligible
, COUNT_IF(date_add('day', 30 * pr.months_since, fs.start_time) <= ld.l
           AND (fc.cancel_time IS NULL OR fc.cancel_time > date_add('day', 30 * pr.months_since, fs.start_time))) AS retained
FROM first_sub fs
LEFT JOIN first_cancel fc ON fc.user_key = fs.user_key
LEFT JOIN {gold_db}.dim_user u ON u.user_key = fs.user_key
LEFT JOIN {gold_db}.dim_plan pl ON pl.plan_key = fs.plan_key
CROSS JOIN last_day ld
CROSS JOIN periods pr
GROUP BY 1, 2, 3, 4
