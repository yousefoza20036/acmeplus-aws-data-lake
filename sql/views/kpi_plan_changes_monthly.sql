-- view acmeplus_kpi_{stage}.kpi_plan_changes_monthly  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_plan_changes_monthly AS
WITH
  ev AS (
   SELECT
     f.event_id
   , f.user_key
   , f.event_type
   , f.event_time
   , f.date_key
   , f.plan_key
   , LAG(f.plan_key) OVER (PARTITION BY f.user_key ORDER BY f.event_time ASC, f.event_id ASC) prev_plan_key
   FROM
     acmeplus_gold_{stage}.fact_subscription_event f
   WHERE ((f.user_key <> -1) AND (f.exclude_from_kpi = 0) AND (f.is_never_activated = 0))
) 
, ch AS (
   SELECT
     d.year
   , d.month
   , ev.event_type
   , (CASE WHEN (p_new.billing_period_days = 365) THEN (p_new.price / 12) ELSE p_new.price END) new_mrr
   , (CASE WHEN (p_old.billing_period_days = 365) THEN (p_old.price / 12) ELSE p_old.price END) old_mrr
   FROM
     (((ev
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (d.date_key = ev.date_key))
   INNER JOIN acmeplus_gold_{stage}.dim_plan p_new ON (p_new.plan_key = ev.plan_key))
   LEFT JOIN acmeplus_gold_{stage}.dim_plan p_old ON (p_old.plan_key = ev.prev_plan_key))
   WHERE (ev.event_type IN ('upgrade', 'downgrade'))
) 
SELECT
  year
, month
, COUNT_IF((event_type = 'upgrade')) upgrades
, COUNT_IF((event_type = 'downgrade')) downgrades
, (COUNT_IF((event_type = 'upgrade')) - COUNT_IF((event_type = 'downgrade'))) net_plan_changes
, COUNT_IF(((old_mrr IS NULL) OR (new_mrr IS NULL))) unknown_previous_plan
, SUM((CASE WHEN (new_mrr > old_mrr) THEN (new_mrr - old_mrr) ELSE 0 END)) expansion_mrr
, SUM((CASE WHEN (new_mrr < old_mrr) THEN (new_mrr - old_mrr) ELSE 0 END)) contraction_mrr
, SUM((new_mrr - old_mrr)) net_change_mrr
, COUNT_IF(((event_type = 'upgrade') AND (new_mrr < old_mrr))) upgrades_lowering_mrr
, COUNT_IF(((event_type = 'downgrade') AND (new_mrr > old_mrr))) downgrades_raising_mrr
FROM
  ch
GROUP BY year, month
