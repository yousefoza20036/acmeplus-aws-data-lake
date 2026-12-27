-- view acmeplus_kpi_{stage}.kpi_dormant_subscribers  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_dormant_subscribers AS
WITH
  last_day AS (
   SELECT MAX(d.full_date) l
   FROM
     (acmeplus_gold_{stage}.fact_active_subscriptions_daily s
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (s.date_key = d.date_key))
) 
, recent AS (
   SELECT DISTINCT f.user_key
   FROM
     ((acmeplus_gold_{stage}.fact_usage_daily f
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (f.date_key = d.date_key))
   CROSS JOIN last_day)
   WHERE ((f.exclude_from_kpi = 0) AND (d.full_date BETWEEN date_add('day', -6, last_day.l) AND last_day.l))
) 
SELECT
  pl.plan_name
, COUNT(*) active_subscribers
, COUNT(r.user_key) used_last_7_days
, (COUNT(*) - COUNT(r.user_key)) dormant_subscribers
, (1 - (CAST(COUNT(r.user_key) AS double) / COUNT(*))) dormant_share
FROM
  ((acmeplus_gold_{stage}.subscriptions_current c
INNER JOIN acmeplus_gold_{stage}.dim_plan pl ON (c.plan_key = pl.plan_key))
LEFT JOIN recent r ON (r.user_key = c.user_key))
WHERE (c.status = 'active')
GROUP BY pl.plan_name
