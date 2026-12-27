-- view acmeplus_kpi_{stage}.kpi_payments_time  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_payments_time AS
SELECT
  day_of_week
, hour(paid_at) hour_utc
, COUNT_IF((status = 'SUCCESS')) successful_transactions
, COUNT_IF((status = 'FAILED')) failed_transactions
, SUM(ttv) ttv_reported
, (CAST(COUNT_IF((status = 'SUCCESS')) AS double) / NULLIF(COUNT_IF((status IN ('SUCCESS', 'FAILED'))), 0)) success_rate
FROM
  acmeplus_kpi_{stage}.v_payment_money
GROUP BY day_of_week, hour(paid_at)
