-- Subscription events currently flagged by the DQ engine.
SELECT dq_flag_reason, first_seen_at, last_seen_at, event_id, event_type, event_time, amount
FROM {dq_db}.dq_flagged_subscription_events
