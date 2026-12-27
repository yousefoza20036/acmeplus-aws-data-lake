-- view acmeplus_kpi_{stage}.kpi_app_version_daily  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_app_version_daily AS
WITH
  a AS (
   SELECT
     date_key
   , app_version
   , SUM(events) events
   , (SUM(watch_seconds) / 3.6E3) watch_hours
   FROM
     acmeplus_gold_{stage}.agg_usage_app_version_daily
   GROUP BY date_key, app_version
) 
SELECT
  d.full_date
, a.app_version
, a.events
, a.watch_hours
, (CAST(a.events AS double) / SUM(a.events) OVER (PARTITION BY a.date_key)) events_share
FROM
  (a
INNER JOIN acmeplus_gold_{stage}.dim_date d ON (a.date_key = d.date_key))
WHERE (a.date_key >= (SELECT MIN(date_key)
FROM
  acmeplus_gold_{stage}.fact_active_subscriptions_daily
))
