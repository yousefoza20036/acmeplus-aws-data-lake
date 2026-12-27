-- view acmeplus_kpi_{stage}.kpi_promo_performance  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_promo_performance AS
WITH
  s AS (
   SELECT
     f.event_id
   , f.user_key
   , f.event_time
   , f.payment_status
   , pr.promo_code
   FROM
     (acmeplus_gold_{stage}.fact_subscription_event f
   INNER JOIN acmeplus_gold_{stage}.dim_promo pr ON (f.promo_key = pr.promo_key))
   WHERE ((f.event_type = 'subscribe') AND (f.promo_key >= 0) AND (f.user_key <> -1))
) 
, later_cancel AS (
   SELECT s.event_id
   FROM
     (s
   INNER JOIN acmeplus_gold_{stage}.fact_subscription_event c ON ((c.user_key = s.user_key) AND (c.event_type = 'cancel') AND (c.event_time > s.event_time)))
   GROUP BY s.event_id
) 
SELECT
  s.promo_code
, COUNT(*) acquisitions_attempted
, COUNT_IF((s.payment_status = 'SUCCESS')) billable_acquisitions
, (CAST(COUNT_IF((s.payment_status = 'SUCCESS')) AS double) / COUNT(*)) billable_rate
, COUNT_IF(((s.payment_status = 'SUCCESS') AND (lc.event_id IS NOT NULL))) churned_by_end
, (CAST(COUNT_IF(((s.payment_status = 'SUCCESS') AND (lc.event_id IS NOT NULL))) AS double) / NULLIF(COUNT_IF((s.payment_status = 'SUCCESS')), 0)) churned_share
FROM
  (s
LEFT JOIN later_cancel lc ON (lc.event_id = s.event_id))
GROUP BY s.promo_code
