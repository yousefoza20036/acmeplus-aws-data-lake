-- view acmeplus_kpi_{stage}.kpi_data_quality  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_data_quality AS
SELECT
  'usage rows excluded (no user)' check_name
, COUNT(*) value
FROM
  acmeplus_gold_{stage}.fact_usage_daily
WHERE (exclude_from_kpi = 1)
UNION ALL SELECT
  'usage events excluded (no user)'
, SUM(events)
FROM
  acmeplus_gold_{stage}.fact_usage_daily
WHERE (exclude_from_kpi = 1)
UNION ALL SELECT
  'subscription events with plan inferred'
, CAST(SUM(plan_inferred) AS bigint)
FROM
  acmeplus_gold_{stage}.fact_subscription_event
UNION ALL SELECT
  'subscription events still unknown plan'
, CAST(SUM(flag_unknown_plan) AS bigint)
FROM
  acmeplus_gold_{stage}.fact_subscription_event
UNION ALL SELECT
  'subscribes never activated (first payment failed)'
, CAST(SUM(is_never_activated) AS bigint)
FROM
  acmeplus_gold_{stage}.fact_subscription_event
UNION ALL SELECT
  'payments on unknown plan'
, COUNT(*)
FROM
  acmeplus_gold_{stage}.fact_payment
WHERE (plan_key = -1)
UNION ALL SELECT
  'quarantine: usage events'
, COUNT(*)
FROM
  acmeplus_silver_{stage}.quarantine_usage_events
UNION ALL SELECT
  'quarantine: subscription events'
, COUNT(*)
FROM
  acmeplus_silver_{stage}.quarantine_subscription_events
UNION ALL SELECT
  'quarantine: users'
, COUNT(*)
FROM
  acmeplus_silver_{stage}.quarantine_users
UNION ALL SELECT
  'late usage events (event date before folder date)'
, COUNT(*)
FROM
  acmeplus_silver_{stage}.usage_events
WHERE (CAST(event_time AS date) < CAST(dt AS date))
UNION ALL SELECT
  'refunds of FAILED payments'
, COUNT(*)
FROM
  (acmeplus_gold_{stage}.fact_payment r
INNER JOIN acmeplus_gold_{stage}.fact_payment o ON ((o.event_id = r.event_id) AND (o.status = 'FAILED')))
WHERE (r.status = 'REFUNDED')
UNION ALL SELECT
  'ref gap: payments whose country has no VAT row (expect 0)'
, COUNT(*)
FROM
  ((acmeplus_gold_{stage}.fact_payment p
INNER JOIN acmeplus_gold_{stage}.dim_user u ON (p.user_key = u.user_key))
LEFT JOIN acmeplus_kpi_{stage}.ref_vat_by_country v ON (u.country = v.country))
WHERE ((p.exclude_from_kpi = 0) AND (v.country IS NULL))
UNION ALL SELECT
  'ref gap: payments whose method has no partner row (expect 0)'
, COUNT(*)
FROM
  (acmeplus_gold_{stage}.fact_payment p
LEFT JOIN acmeplus_kpi_{stage}.ref_partner_share_by_method ps ON (p.method = ps.method))
WHERE ((p.exclude_from_kpi = 0) AND (ps.method IS NULL))
UNION ALL SELECT
  'ref gap: payments whose plan has no business-line row (expect 0)'
, COUNT(*)
FROM
  ((acmeplus_gold_{stage}.fact_payment p
INNER JOIN acmeplus_gold_{stage}.dim_plan pl ON (p.plan_key = pl.plan_key))
LEFT JOIN acmeplus_kpi_{stage}.ref_business_line_by_plan bl ON (pl.plan_id = bl.plan_id))
WHERE ((p.exclude_from_kpi = 0) AND (p.plan_key > 0) AND (bl.plan_id IS NULL))
