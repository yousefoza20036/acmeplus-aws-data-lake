-- Payments per day x every dimension that exists. Money logic = the base view v_payment_money (not repeated here).
SELECT
  p.full_date AS date
, p.country
, COALESCE(u.device, 'unknown') AS device
, p.plan_name
, p.billing_cycle
, p.business_line
, p.method
, p.partner_type
, p.status
, COALESCE(fp.currency, 'unknown') AS currency
, CASE WHEN fl.payment_id IS NULL THEN 0 ELSE 1 END AS is_dq_flagged
, CASE WHEN p.plan_key = -1 THEN 1 ELSE 0 END AS is_unknown_plan
, CASE WHEN u.user_id LIKE 'TEST%' THEN 1 ELSE 0 END AS is_test_user
, COUNT(*) AS transactions
, COUNT_IF(p.status = 'SUCCESS') AS successful_transactions
, COUNT_IF(p.status = 'FAILED') AS failed_transactions
, COUNT_IF(p.status = 'REFUNDED') AS refund_transactions
, SUM(CASE WHEN p.status = 'SUCCESS' THEN p.amount ELSE 0 END) AS end_user_price
, SUM(CASE WHEN p.status = 'REFUNDED' THEN p.amount ELSE 0 END) AS refunds
, SUM(p.ttv) AS ttv
, SUM(p.vat_amount) AS vat_amount
, SUM(p.gross_revenue) AS gross_revenue
, SUM(p.partner_payout) AS partner_payout
, SUM(p.platform_revenue) AS platform_revenue
, SUM(p.merchant_payout) AS merchant_payout
, SUM(p.platform_keeps) AS platform_keeps
, SUM(CASE WHEN p.status = 'SUCCESS' THEN p.fee ELSE 0 END) AS processing_fees
, SUM(p.amount_failed) AS revenue_at_risk
FROM {kpi_db}.v_payment_money p
JOIN {gold_db}.dim_user u ON u.user_key = p.user_key
LEFT JOIN (SELECT payment_id, MAX(currency) AS currency FROM {gold_db}.fact_payment GROUP BY payment_id) fp
  ON fp.payment_id = p.payment_id
LEFT JOIN (SELECT DISTINCT payment_id FROM {dq_db}.dq_flagged_payments) fl ON fl.payment_id = p.payment_id
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13
