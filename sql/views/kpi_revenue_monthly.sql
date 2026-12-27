-- view acmeplus_kpi_{stage}.kpi_revenue_monthly  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_revenue_monthly AS
WITH
  m AS (
   SELECT
     year
   , month
   , SUM((CASE WHEN (status = 'SUCCESS') THEN amount ELSE 0 END)) end_user_price
   , SUM((CASE WHEN (status = 'REFUNDED') THEN amount ELSE 0 END)) refunds
   , SUM(ttv) ttv_reported
   , SUM(vat_amount) vat_amount
   , SUM(gross_revenue) gross_revenue
   , SUM(partner_payout) partner_payout
   , SUM(platform_revenue) platform_revenue
   , SUM(merchant_payout) merchant_payout
   , SUM(platform_keeps) platform_keeps
   , SUM((CASE WHEN (business_line = 'Partner services') THEN platform_keeps ELSE 0 END)) commission_partner_services
   , SUM((CASE WHEN (status = 'SUCCESS') THEN fee ELSE 0 END)) processing_fees
   , SUM(amount_failed) revenue_at_risk
   , COUNT_IF((status = 'SUCCESS')) successful_transactions
   , COUNT_IF((status = 'FAILED')) failed_transactions
   , COUNT_IF((status = 'REFUNDED')) refund_transactions
   , COUNT(DISTINCT (CASE WHEN (status = 'SUCCESS') THEN user_key END)) paying_subscription_base
   FROM
     acmeplus_kpi_{stage}.v_payment_money
   GROUP BY year, month
) 
, base AS (
   SELECT
     d.year
   , d.month
   , AVG(CAST(s.active AS double)) avg_subscription_base
   FROM
     ((
      SELECT
        date_key
      , SUM(active_subscriptions) active
      FROM
        acmeplus_gold_{stage}.fact_active_subscriptions_daily
      GROUP BY date_key
   )  s
   INNER JOIN acmeplus_gold_{stage}.dim_date d ON (s.date_key = d.date_key))
   GROUP BY d.year, d.month
) 
SELECT
  m.*
, b.avg_subscription_base
, (CAST(m.successful_transactions AS double) / NULLIF((m.successful_transactions + m.failed_transactions), 0)) success_rate
, (CAST(m.failed_transactions AS double) / NULLIF((m.successful_transactions + m.failed_transactions), 0)) failure_rate
, (CAST(m.refund_transactions AS double) / NULLIF(m.successful_transactions, 0)) refund_rate
, (m.ttv_reported / NULLIF(m.paying_subscription_base, 0)) arppu_ttv
, (m.ttv_reported / NULLIF(b.avg_subscription_base, 0)) arpu_ttv
, (m.ttv_reported / NULLIF(m.successful_transactions, 0)) arpt_ttv
, (m.platform_keeps / NULLIF(m.ttv_reported, 0)) keep_share
FROM
  (m
LEFT JOIN base b ON ((m.year = b.year) AND (m.month = b.month)))
