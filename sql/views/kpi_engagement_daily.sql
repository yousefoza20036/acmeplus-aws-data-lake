-- view acmeplus_kpi_{stage}.kpi_engagement_daily  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_engagement_daily AS
WITH
  u AS (
   SELECT
     date_key
   , COUNT(DISTINCT user_key) dau
   , SUM(events) events
   , SUM(plays) plays
   , (SUM(watch_seconds) / 3.6E3) watch_hours
   FROM
     acmeplus_gold_{stage}.fact_usage_daily
   WHERE (exclude_from_kpi = 0)
   GROUP BY date_key
) 
, b AS (
   SELECT
     date_key
   , SUM(active_subscriptions) active_base
   FROM
     acmeplus_gold_{stage}.fact_active_subscriptions_daily
   GROUP BY date_key
) 
SELECT
  d.full_date
, d.day_of_week
, u.dau
, u.events
, u.plays
, u.watch_hours
, (u.watch_hours / NULLIF(u.dau, 0)) watch_hours_per_user
, (CAST(u.plays AS double) / NULLIF(u.events, 0)) play_share
, b.active_base
, (CAST(u.dau AS double) / NULLIF(b.active_base, 0)) engaged_share_of_base
FROM
  ((u
INNER JOIN acmeplus_gold_{stage}.dim_date d ON (u.date_key = d.date_key))
INNER JOIN b ON (b.date_key = u.date_key))
