-- view acmeplus_kpi_{stage}.kpi_subscriptions_daily  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_subscriptions_daily AS
WITH
  e AS (
   SELECT
     f.*
   , d.full_date
   FROM
     (acmeplus_gold_{stage}.fact_subscription_event f
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (f.date_key = d.date_key))
   WHERE ((f.exclude_from_kpi = 0) AND (f.user_key <> -1))
) 
, paid AS (
   SELECT
     event_id
   , MIN(paid_at) paid_at
   FROM
     acmeplus_gold_{stage}.fact_payment
   WHERE (status = 'SUCCESS')
   GROUP BY event_id
) 
, subs AS (
   SELECT
     user_key
   , event_time
   FROM
     e
   WHERE ((event_type = 'subscribe') AND (is_never_activated = 0))
) 
, cancel_start AS (
   SELECT
     c.event_id
   , MAX(s.event_time) started_at
   FROM
     (e c
   INNER JOIN subs s ON ((s.user_key = c.user_key) AND (s.event_time <= c.event_time)))
   WHERE (c.event_type = 'cancel')
   GROUP BY c.event_id
) 
, came_back AS (
   SELECT s.event_id
   FROM
     (e s
   INNER JOIN e c ON ((c.user_key = s.user_key) AND (c.event_type = 'cancel') AND (c.event_time < s.event_time)))
   WHERE (s.event_type = 'subscribe')
   GROUP BY s.event_id
) 
, base AS (
   SELECT
     date_key
   , SUM(active_subscriptions) active_base
   FROM
     acmeplus_gold_{stage}.fact_active_subscriptions_daily
   GROUP BY date_key
) 
, agg AS (
   SELECT
     e.full_date
   , e.date_key
   , COUNT_IF((e.event_type = 'subscribe')) acquisitions_attempted
   , COUNT_IF(((e.event_type = 'subscribe') AND (e.payment_status = 'SUCCESS'))) billable_acquisitions
   , COUNT_IF(((e.event_type = 'subscribe') AND (e.payment_status = 'SUCCESS') AND (CAST(p.paid_at AS date) = CAST(e.event_time AS date)))) instant_paid_acquisitions
   , COUNT_IF(((e.event_type = 'subscribe') AND (e.is_never_activated = 1))) never_activated
   , COUNT_IF(((e.event_type = 'subscribe') AND (e.promo_key IN (1, 2)))) acquisitions_with_promo
   , COUNT_IF(((e.event_type = 'subscribe') AND (e.payment_status = 'SUCCESS') AND (cb.event_id IS NOT NULL))) reconnections
   , COUNT_IF((e.event_type = 'renew')) renewals_due
   , COUNT_IF(((e.event_type = 'renew') AND (e.payment_status = 'SUCCESS'))) renewals_paid
   , COUNT_IF((e.event_type = 'cancel')) churn
   , COUNT_IF(((e.event_type = 'cancel') AND (e.reason <> 'payment_failed'))) voluntary_churn
   , COUNT_IF(((e.event_type = 'cancel') AND (e.reason = 'payment_failed'))) involuntary_churn
   , COUNT_IF(((e.event_type = 'cancel') AND (date_diff('hour', cs.started_at, e.event_time) < 24))) instant_churns
   , COUNT_IF((e.event_type = 'upgrade')) upgrades
   , COUNT_IF((e.event_type = 'downgrade')) downgrades
   , MAX(b.active_base) active_base
   FROM
     ((((e
   LEFT JOIN paid p ON (p.event_id = e.event_id))
   LEFT JOIN cancel_start cs ON (cs.event_id = e.event_id))
   LEFT JOIN came_back cb ON (cb.event_id = e.event_id))
   LEFT JOIN base b ON (b.date_key = e.date_key))
   GROUP BY e.full_date, e.date_key
) 
SELECT
  agg.*
, (billable_acquisitions - churn) net_adds
, (CAST(churn AS double) / NULLIF((active_base + churn), 0)) churn_rate
, (CAST(renewals_paid AS double) / NULLIF(renewals_due, 0)) renewal_success_rate
, (CAST(instant_churns AS double) / NULLIF(billable_acquisitions, 0)) instant_churn_pct
, (CAST(billable_acquisitions AS double) / NULLIF(acquisitions_attempted, 0)) billable_rate
FROM
  agg
