-- view acmeplus_kpi_{stage}.kpi_subscriptions_monthly  (exported from the dev catalog)
CREATE OR REPLACE VIEW acmeplus_kpi_{stage}.kpi_subscriptions_monthly AS
WITH
  m AS (
   SELECT
     year(full_date) year
   , month(full_date) month
   , SUM(acquisitions_attempted) acquisitions_attempted
   , SUM(billable_acquisitions) billable_acquisitions
   , SUM(instant_paid_acquisitions) instant_paid_acquisitions
   , SUM(never_activated) never_activated
   , SUM(acquisitions_with_promo) acquisitions_with_promo
   , SUM(reconnections) reconnections
   , SUM(renewals_due) renewals_due
   , SUM(renewals_paid) renewals_paid
   , SUM(churn) churn
   , SUM(voluntary_churn) voluntary_churn
   , SUM(involuntary_churn) involuntary_churn
   , SUM(instant_churns) instant_churns
   , SUM(upgrades) upgrades
   , SUM(downgrades) downgrades
   , min_by(active_base, full_date) base_start
   , max_by(active_base, full_date) base_end
   , COUNT(*) days
   FROM
     acmeplus_kpi_{stage}.kpi_subscriptions_daily
   WHERE (active_base IS NOT NULL)
   GROUP BY year(full_date), month(full_date)
) 
SELECT
  m.*
, (billable_acquisitions - churn) net_adds
, (CAST(churn AS double) / NULLIF((base_start + billable_acquisitions), 0)) churn_rate
, (CAST(renewals_paid AS double) / NULLIF(renewals_due, 0)) renewal_success_rate
, (CAST(instant_churns AS double) / NULLIF(billable_acquisitions, 0)) instant_churn_pct
, (CAST(voluntary_churn AS double) / NULLIF(churn, 0)) voluntary_share
FROM
  m
