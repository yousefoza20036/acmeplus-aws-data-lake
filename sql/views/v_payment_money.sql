-- view acmeplus_kpi_{stage}.v_payment_money  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.v_payment_money AS
WITH
  b AS (
   SELECT
     p.payment_id
   , p.event_id
   , p.date_key
   , d.full_date
   , d.year
   , d.month
   , d.day_of_week
   , p.paid_at
   , p.user_key
   , u.country
   , p.plan_key
   , pl.plan_id
   , pl.plan_name
   , (CASE pl.billing_period_days WHEN 365 THEN 'Yearly' WHEN 30 THEN 'Monthly' ELSE 'Unknown' END) billing_cycle
   , p.method
   , p.status
   , p.is_success
   , p.is_refund
   , p.amount
   , COALESCE(p.fee, 0) fee
   , COALESCE(v.vat_rate, 0E0) vat_rate
   , COALESCE(ps.partner_share, 0E0) partner_share
   , COALESCE(ps.partner_type, 'unknown') partner_type
   , COALESCE(bl.business_line, 'Unknown') business_line
   , COALESCE(bl.merchant_share, 0E0) merchant_share
   , (CASE WHEN (p.status IN ('SUCCESS', 'REFUNDED')) THEN p.amount ELSE 0E0 END) ttv
   , (CASE WHEN (p.status = 'FAILED') THEN p.amount ELSE 0E0 END) amount_failed
   FROM
     ((((((acmeplus_gold_{stage}.fact_payment p
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (p.date_key = d.date_key))
   INNER JOIN acmeplus_gold_{stage}.dim_user u ON (p.user_key = u.user_key))
   INNER JOIN acmeplus_gold_{stage}.dim_plan pl ON (p.plan_key = pl.plan_key))
   LEFT JOIN acmeplus_kpi_{stage}.ref_vat_by_country v ON (u.country = v.country))
   LEFT JOIN acmeplus_kpi_{stage}.ref_partner_share_by_method ps ON (p.method = ps.method))
   LEFT JOIN acmeplus_kpi_{stage}.ref_business_line_by_plan bl ON (pl.plan_id = bl.plan_id))
   WHERE (p.exclude_from_kpi = 0)
) 
SELECT
  b.*
, (b.ttv / (1 + b.vat_rate)) gross_revenue
, (b.ttv - (b.ttv / (1 + b.vat_rate))) vat_amount
, ((b.ttv / (1 + b.vat_rate)) * b.partner_share) partner_payout
, ((b.ttv / (1 + b.vat_rate)) * (1 - b.partner_share)) platform_revenue
, (((b.ttv / (1 + b.vat_rate)) * (1 - b.partner_share)) * b.merchant_share) merchant_payout
, (((b.ttv / (1 + b.vat_rate)) * (1 - b.partner_share)) * (1 - b.merchant_share)) platform_keeps
FROM
  b
