-- view acmeplus_kpi_{stage}.kpi_customer_value  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_customer_value AS
WITH
  per_user AS (
   SELECT
     user_key
   , MIN((CASE WHEN (status = 'SUCCESS') THEN paid_at END)) first_paid
   , MAX((CASE WHEN (status = 'SUCCESS') THEN paid_at END)) last_paid
   , COUNT_IF((status = 'SUCCESS')) payments
   , COUNT_IF((status = 'FAILED')) failures
   , SUM(ttv) ttv
   FROM
     acmeplus_kpi_{stage}.v_payment_money
   WHERE (user_key <> -1)
   GROUP BY user_key
) 
, pay AS (
   SELECT
     AVG(amount) avg_payment
   , approx_percentile(amount, 5E-1) median_payment
   FROM
     acmeplus_kpi_{stage}.v_payment_money
   WHERE (status = 'SUCCESS')
) 
, rates AS (
   SELECT
     AVG(r.arpu_ttv) arpu_month
   , AVG(s.churn_rate) churn_rate_month
   FROM
     (acmeplus_kpi_{stage}.kpi_revenue_monthly r
   INNER JOIN acmeplus_kpi_{stage}.kpi_subscriptions_monthly s ON ((r.year = s.year) AND (r.month = s.month)))
) 
SELECT
  COUNT_IF((u.payments > 0)) paying_users
, AVG((CASE WHEN (u.payments > 0) THEN CAST(u.payments AS double) END)) payments_per_paying_user
, AVG((CASE WHEN (u.payments > 0) THEN date_diff('day', u.first_paid, u.last_paid) END)) lifetime_days_avg
, COUNT_IF((u.failures >= 2)) users_with_2plus_failures
, MAX(p.avg_payment) avg_payment
, MAX(p.median_payment) median_payment
, MAX(rt.arpu_month) arpu_month
, MAX(rt.churn_rate_month) churn_rate_month
, (MAX(rt.arpu_month) / NULLIF(MAX(rt.churn_rate_month), 0)) clv_estimate
FROM
  ((per_user u
CROSS JOIN pay p)
CROSS JOIN rates rt)
