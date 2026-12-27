-- Every DQ check result of every run (long text cut to 300 characters).
SELECT
  CAST(executed_at AS date) AS date
, executed_at
, pipeline_run_id
, check_id
, check_name
, dimension
, severity
, table_name
, threshold
, status
, result_value
, duration_ms
, substr(COALESCE(error, ''), 1, 300) AS error
, substr(COALESCE(sample, ''), 1, 300) AS sample
FROM {dq_db}.dq_results
