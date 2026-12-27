"""Data lake · Phase 13.5 · DQ engine (Glue Python Shell). Rules in DynamoDB, results in Iceberg (Athena).

Config-driven data quality checks on Athena/Iceberg:
  checks are configuration, not code (dl_dq_checks, dl_dq_flag_queries) - adding a check = adding an item
  Phase 1  detection : each check_query runs; returns rows -> FAIL, no rows -> PASS, exception -> ERROR
                       one row per check per run APPENDED to <dq_db>.dq_results (the scoreboard)
  Phase 2  capture   : each select_query keeps the offending rows in <dq_db>.dq_flagged_* (the evidence),
                       a LIVE SNAPSHOT: new -> insert, still open -> last_seen_at, resolved -> delete
                       set-based: one MERGE + one DELETE per flag, whatever the row count
  Summary  (prod)    : dl_pipeline_state[pipeline=client, run_id].dq -> the state machine alerts (SNS)

Additions: client in every key, DQ dimension per check, optional accepted_bad_rows (known issue = ACCEPTED).

Job arguments: --client acmeplus  --run_id <pipeline run id>  --mode prod|test (test = no summary write)
"""
import datetime
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
from awsglue.utils import getResolvedOptions
from boto3.dynamodb.conditions import Key

args = getResolvedOptions(sys.argv, ["client", "run_id", "mode"])
TABLE_SUFFIX = sys.argv[sys.argv.index("--table_suffix") + 1] if "--table_suffix" in sys.argv else ""  # 14: "_dev" in the CDK copy
T = lambda name: name + TABLE_SUFFIX
CLIENT, RUN_ID, MODE = args["client"], args["run_id"], args["mode"]

ddb = boto3.resource("dynamodb")
athena = boto3.client("athena")
settings = ddb.Table(T("dl_etl_config")).get_item(Key={"client": CLIENT, "config_key": "pipeline#settings"})["Item"]
DQDB, WG, BUCKET = settings["athena"]["dq_database"], settings["athena"]["workgroup"], settings["bucket"]
NOW = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
TS = f"TIMESTAMP '{NOW}'"
SEVERITY_ORDER = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
TYPES = {"varchar": "string", "char": "string", "integer": "int", "bigint": "bigint", "smallint": "int",
         "tinyint": "int", "double": "double", "real": "float", "boolean": "boolean", "date": "date",
         "timestamp": "timestamp", "timestamp with time zone": "timestamp"}


def q(sql):
    """Run one Athena statement, return (rows, columns). Raises on failure."""
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WG)["QueryExecutionId"]
    while True:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(1)
    if st["State"] != "SUCCEEDED":
        raise RuntimeError(st.get("StateChangeReason", st["State"]))
    res = athena.get_query_results(QueryExecutionId=qid)
    cols = res["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
    rows = [[c.get("VarCharValue") for c in r["Data"]] for r in res["ResultSet"]["Rows"][1:]]
    return rows, cols


def ice_type(c):
    """Athena result column -> Iceberg DDL type."""
    if c["Type"] == "decimal":
        return f"decimal({c['Precision']},{c['Scale']})"
    return TYPES.get(c["Type"], "string")


def lit(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


def load(table, required):
    """Active items of this client; items missing required fields are skipped with a warning."""
    items, kw = [], {"KeyConditionExpression": Key("client").eq(CLIENT)}
    while True:
        page = ddb.Table(table).query(**kw)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    good = []
    for it in items:
        if not it.get("is_active"):
            continue
        missing = [f for f in required if not it.get(f)]
        if missing:
            print(f"WARNING: {table} item {it.get('check_id') or it.get('flag_id')} skipped, missing {missing}")
        else:
            good.append(it)
    return good


def run_check(c):
    t0 = time.time()
    r = {"result_value": None, "sample": None, "error": None}
    try:
        r["result_value"] = int(q(f"SELECT COUNT(*) FROM ({c['check_query']})")[0][0][0])
        if r["result_value"]:
            rows, cols = q(f"SELECT * FROM ({c['check_query']}) LIMIT 3")
            r["sample"] = json.dumps([dict(zip([x["Name"] for x in cols], row)) for row in rows])
        accepted = c.get("accepted_bad_rows")
        if r["result_value"] == 0:
            r["status"] = "PASS"
        elif accepted is not None and r["result_value"] <= int(accepted):
            r["status"] = "ACCEPTED"
        else:
            r["status"] = "FAIL"
    except Exception as e:
        r["status"], r["error"] = "ERROR", str(e)[:500]
    r["duration_ms"] = int((time.time() - t0) * 1000)
    return dict(c, **r)


def run_flag(f):
    """Live snapshot of the offending rows in the quarantine table (several flags may share one table)."""
    table, reason, keys = f["target_table"], f.get("flag_reason", f["flag_id"]), list(f["key_columns"])
    _, cols = q(f"SELECT * FROM ({f['select_query']}) LIMIT 0")
    if f.get("all_columns"):                          # optional: the columns, in order (checked, not trusted)
        names = list(f["all_columns"])
        unknown = set(names) - {c["Name"] for c in cols}
        if unknown:
            raise ValueError(f"all_columns not returned by select_query: {sorted(unknown)}")
        cols = [next(c for c in cols if c["Name"] == n) for n in names]
    names = [c["Name"] for c in cols]
    if not set(keys) <= set(names):
        raise ValueError(f"key_columns {keys} must be among the returned columns {names}")
    payload = ", ".join(f"`{c['Name']}` {ice_type(c)}" for c in cols)
    q(f"CREATE TABLE IF NOT EXISTS {table} (dq_flag_reason string, pipeline_run_id string, first_seen_at timestamp, "
      f"last_seen_at timestamp, {payload}) LOCATION 's3://{BUCKET}/dq/{table.split('.')[-1]}/' "
      f"TBLPROPERTIES ('table_type'='ICEBERG')")
    col_list = ", ".join(f'"{n}"' for n in names)
    src = (f"SELECT {col_list} FROM (SELECT x.*, row_number() OVER (PARTITION BY {', '.join(keys)}) AS rn__ "
           f"FROM ({f['select_query']}) x) WHERE rn__ = 1")         # the source query runs once
    on = " AND ".join([f't."{k}" = s."{k}"' for k in keys] + [f"t.dq_flag_reason = {lit(reason)}"])
    upd = ", ".join([f'"{n}" = s."{n}"' for n in names if n not in keys] +
                    [f"last_seen_at = {TS}", f"pipeline_run_id = {lit(RUN_ID)}"])
    q(f"MERGE INTO {table} t USING ({src}) s ON ({on}) "
      f"WHEN MATCHED THEN UPDATE SET {upd} "                                   # still open
      f"WHEN NOT MATCHED THEN INSERT (dq_flag_reason, pipeline_run_id, first_seen_at, last_seen_at, {col_list}) "
      f"VALUES ({lit(reason)}, {lit(RUN_ID)}, {TS}, {TS}, " + ", ".join(f's."{n}"' for n in names) + ")")  # new
    q(f"DELETE FROM {table} WHERE dq_flag_reason = {lit(reason)} AND pipeline_run_id <> {lit(RUN_ID)}")  # resolved
    n = int(q(f"SELECT COUNT(*) FROM {table} WHERE dq_flag_reason = {lit(reason)}")[0][0][0])
    return {"flag_id": f["flag_id"], "table": table, "open_rows": n}


# ---------- load rules ----------
checks = sorted(load(T("dl_dq_checks"), ["check_id", "check_query", "severity"]),
                key=lambda c: (SEVERITY_ORDER.get(c["severity"], 9), c["check_id"]))
flags = load(T("dl_dq_flag_queries"), ["flag_id", "target_table", "select_query", "key_columns"])
print(f"{len(checks)} checks, {len(flags)} flag queries for {CLIENT}, run {RUN_ID}")

# ---------- Phase 1: detection -> scoreboard ----------
q(f"""CREATE TABLE IF NOT EXISTS {DQDB}.dq_results (pipeline_run_id string, client string, check_id string,
  check_name string, dimension string, severity string, schema_name string, table_name string, check_query string,
  threshold string, result_value bigint, status string, sample string, error string, executed_at timestamp,
  duration_ms bigint) LOCATION 's3://{BUCKET}/dq/dq_results/' TBLPROPERTIES ('table_type'='ICEBERG')""")
with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(run_check, checks))


def row(r):
    schema, _, name = (r.get("target_table") or ".").partition(".")
    return (f"({lit(RUN_ID)}, {lit(CLIENT)}, {lit(r['check_id'])}, {lit(r.get('check_name'))}, {lit(r.get('dimension'))}, "
            f"{lit(r['severity'])}, {lit(schema)}, {lit(name)}, {lit(r['check_query'])}, {lit(r.get('threshold'))}, "
            f"{'NULL' if r['result_value'] is None else r['result_value']}, {lit(r['status'])}, {lit(r['sample'])}, "
            f"{lit(r['error'])}, {TS}, {r['duration_ms']})")


q(f"INSERT INTO {DQDB}.dq_results VALUES " + ",\n".join(row(r) for r in results))
for r in results:
    print(f"{r['status']:8} {r['severity']:8} {r.get('dimension', '-'):13} {r['check_id']:32} "
          f"rows={r['result_value']} {r['error'] or ''}")

# ---------- Phase 2: capture -> evidence ----------
flag_results = []
for f in flags:
    try:
        flag_results.append(run_flag(f))
    except Exception as e:
        flag_results.append({"flag_id": f["flag_id"], "error": str(e)[:300]})
print("flags:", json.dumps(flag_results))

# ---------- summary ----------
count = lambda s: sum(1 for r in results if r["status"] == s)
by_dim = {}
for r in results:
    d = by_dim.setdefault(r.get("dimension", "other"), {"pass": 0, "not_pass": 0})
    d["pass" if r["status"] in ("PASS", "ACCEPTED") else "not_pass"] += 1
summary = {"pass": count("PASS"), "fail": count("FAIL"), "accepted": count("ACCEPTED"), "error": count("ERROR"),
           "critical_failed": [r["check_id"] for r in results
                               if r["severity"] == "CRITICAL" and r["status"] in ("FAIL", "ERROR")],
           "failed": [{"check_id": r["check_id"], "severity": r["severity"], "rows": r["result_value"],
                       "sample": r["sample"]} for r in results if r["status"] in ("FAIL", "ERROR")],
           "by_dimension": by_dim, "flags": flag_results, "executed_at": NOW}
print("DQ_SUMMARY " + json.dumps(summary))

# ---------- plain-text report (the e-mail body the state machine sends) ----------
lines = [f"Data quality report  client={CLIENT}  run={RUN_ID}  at={NOW[:19]} UTC",
         f"PASS {summary['pass']}  FAIL {summary['fail']}  ACCEPTED {summary['accepted']}  ERROR {summary['error']}",
         "", "By dimension:"]
lines += [f"  {d:13} pass {v['pass']}  not pass {v['not_pass']}" for d, v in sorted(by_dim.items())]
bad = [r for r in results if r["status"] in ("FAIL", "ERROR")]
if bad:
    lines += ["", "Failed checks:"]
    for r in bad:
        lines.append(f"  [{r['severity']}] {r['check_id']} ({r.get('dimension', '-')}): {r['status']} rows={r['result_value']}"
                     f"  - {r.get('check_name', '')}")
        if r["error"]:
            lines.append(f"      error: {r['error'][:200]}")
        elif r["sample"]:
            lines.append(f"      sample: {r['sample'][:300]}")
lines += ["", "Rows requiring review (dq_flagged_* tables):"]
lines += [f"  {f['flag_id']}: {f.get('open_rows', 'ERROR ' + f.get('error', ''))} open rows in {f.get('table', '-')}"
          for f in flag_results]
lines += ["", f"Details: SELECT * FROM {DQDB}.dq_results WHERE pipeline_run_id = '{RUN_ID}'"]
report = "\n".join(lines)
print(report)

if MODE == "prod":
    ddb.Table(T("dl_pipeline_state")).update_item(
        Key={"pipeline": CLIENT, "run_id": RUN_ID},
        UpdateExpression="SET dq = :d, dq_critical_failed = :n, dq_not_passed = :b, dq_report = :r",
        ExpressionAttributeValues={":d": json.loads(json.dumps(summary)), ":n": len(summary["critical_failed"]),
                                   ":b": len(bad), ":r": report[:20000]})
