-- Payments currently flagged by the DQ engine (a live snapshot: resolved rows disappear).
SELECT dq_flag_reason, first_seen_at, last_seen_at, payment_id, event_id, amount, paid_at, failed_payment_id
FROM {dq_db}.dq_flagged_payments
