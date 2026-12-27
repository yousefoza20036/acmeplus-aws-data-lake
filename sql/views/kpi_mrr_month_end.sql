-- view acmeplus_kpi_{stage}.kpi_mrr_month_end  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_mrr_month_end AS
SELECT
  d.full_date
, d.year
, d.month
, pl.plan_name
, (CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END) billing_cycle
, s.active_subscriptions
, ((s.active_subscriptions * COALESCE(pl.price, 0)) * (CASE WHEN (pl.billing_period_days = 365) THEN (1E0 / 12) ELSE 1E0 END)) mrr
, ((s.active_subscriptions * COALESCE(pl.price, 0)) * (CASE WHEN (pl.billing_period_days = 365) THEN 1E0 ELSE 1.2E1 END)) arr
FROM
  ((acmeplus_gold_{stage}.fact_active_subscriptions_daily s
INNER JOIN acmeplus_gold_{stage}.dim_date d ON (s.date_key = d.date_key))
INNER JOIN acmeplus_gold_{stage}.dim_plan pl ON (s.plan_key = pl.plan_key))
WHERE ((d.is_month_end = 1) OR (s.date_key = (SELECT MAX(date_key)
FROM
  acmeplus_gold_{stage}.fact_active_subscriptions_daily
)))
