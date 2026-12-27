-- view acmeplus_kpi_{stage}.kpi_margin_by_plan_method  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_margin_by_plan_method AS
SELECT
  plan_name
, business_line
, method
, COUNT_IF((status = 'SUCCESS')) successful_transactions
, SUM(ttv) ttv_reported
, SUM(vat_amount) vat_amount
, SUM(partner_payout) partner_payout
, SUM(merchant_payout) merchant_payout
, SUM(platform_keeps) platform_keeps
, (SUM(platform_keeps) / NULLIF(SUM(ttv), 0)) keep_share
FROM
  acmeplus_kpi_{stage}.v_payment_money
WHERE (plan_key <> -1)
GROUP BY plan_name, business_line, method
