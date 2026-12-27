-- view acmeplus_kpi_{stage}.kpi_engagement_monthly  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_engagement_monthly AS
WITH
  mau AS (
   SELECT
     d.year
   , d.month
   , COUNT(DISTINCT f.user_key) mau
   , (SUM(f.watch_seconds) / 3.6E3) watch_hours
   FROM
     (acmeplus_gold_{stage}.fact_usage_daily f
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (f.date_key = d.date_key))
   WHERE ((f.exclude_from_kpi = 0) AND (f.date_key >= (SELECT MIN(date_key)
FROM
  acmeplus_gold_{stage}.fact_active_subscriptions_daily
)))
   GROUP BY d.year, d.month
) 
, dau AS (
   SELECT
     year(full_date) year
   , month(full_date) month
   , AVG(CAST(dau AS double)) avg_dau
   FROM
     acmeplus_kpi_{stage}.kpi_engagement_daily
   GROUP BY year(full_date), month(full_date)
) 
SELECT
  mau.year
, mau.month
, mau.mau
, dau.avg_dau
, (dau.avg_dau / NULLIF(mau.mau, 0)) stickiness_dau_mau
, mau.watch_hours
, (mau.watch_hours / NULLIF(mau.mau, 0)) watch_hours_per_mau
FROM
  (mau
INNER JOIN dau ON ((mau.year = dau.year) AND (mau.month = dau.month)))
