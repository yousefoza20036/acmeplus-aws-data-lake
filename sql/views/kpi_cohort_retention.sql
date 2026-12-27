-- view acmeplus_kpi_{stage}.kpi_cohort_retention  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_cohort_retention AS
WITH
  first_sub AS (
   SELECT
     user_key
   , MIN(event_time) start_time
   FROM
     acmeplus_gold_{stage}.fact_subscription_event
   WHERE ((event_type = 'subscribe') AND (payment_status = 'SUCCESS') AND (user_key <> -1))
   GROUP BY user_key
) 
, first_cancel AS (
   SELECT
     f.user_key
   , MIN(c.event_time) cancel_time
   FROM
     (first_sub f
   INNER JOIN acmeplus_gold_{stage}.fact_subscription_event c ON ((c.user_key = f.user_key) AND (c.event_type = 'cancel') AND (c.event_time > f.start_time)))
   GROUP BY f.user_key
) 
, last_day AS (
   SELECT MAX(event_time) l
   FROM
     acmeplus_gold_{stage}.fact_subscription_event
) 
SELECT
  CAST(date_trunc('month', f.start_time) AS date) cohort_month
, COUNT(*) cohort_size
, COUNT_IF(((f.start_time + INTERVAL  '30' DAY) <= ld.l)) eligible_30d
, COUNT_IF((((f.start_time + INTERVAL  '30' DAY) <= ld.l) AND ((fc.cancel_time IS NULL) OR (fc.cancel_time > (f.start_time + INTERVAL  '30' DAY))))) retained_30d
, COUNT_IF(((f.start_time + INTERVAL  '60' DAY) <= ld.l)) eligible_60d
, COUNT_IF((((f.start_time + INTERVAL  '60' DAY) <= ld.l) AND ((fc.cancel_time IS NULL) OR (fc.cancel_time > (f.start_time + INTERVAL  '60' DAY))))) retained_60d
FROM
  ((first_sub f
LEFT JOIN first_cancel fc ON (fc.user_key = f.user_key))
CROSS JOIN last_day ld)
GROUP BY CAST(date_trunc('month', f.start_time) AS date)
