-- view acmeplus_kpi_{stage}.kpi_revenue_breakdown_monthly  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_revenue_breakdown_monthly AS
SELECT
  year
, month
, business_line
, plan_name
, billing_cycle
, method
, partner_type
, country
, SUM(ttv) ttv_reported
, SUM(gross_revenue) gross_revenue
, SUM(platform_revenue) platform_revenue
, SUM(platform_keeps) platform_keeps
, SUM(amount_failed) revenue_at_risk
, COUNT_IF((status = 'SUCCESS')) successful_transactions
, COUNT_IF((status = 'FAILED')) failed_transactions
, COUNT_IF((status = 'REFUNDED')) refund_transactions
, COUNT(DISTINCT (CASE WHEN (status = 'SUCCESS') THEN user_key END)) paying_users
FROM
  acmeplus_kpi_{stage}.v_payment_money
GROUP BY year, month, business_line, plan_name, billing_cycle, method, partner_type, country
