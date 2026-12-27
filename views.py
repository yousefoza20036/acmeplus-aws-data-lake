"""Create every KPI view FROM THE REPO's SQL files (no prod needed).

  sql/views/*.sql  ({stage} replaced) → Athena, workgroup acmeplus-<stage> → acmeplus_kpi_<stage>
Run after the first pipeline run (the views read the gold/silver tables).
CloudShell:  python3 views.py --stage dev          Safe to re-run (CREATE OR REPLACE).
"""
import argparse
import glob
import os
import time

import boto3

p = argparse.ArgumentParser()
p.add_argument("--stage", required=True)
STAGE = p.parse_args().stage
WG = f"acmeplus-{STAGE}"
HERE = os.path.dirname(os.path.abspath(__file__))
athena = boto3.client("athena", region_name="eu-north-1")


def run(sql):
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WG)["QueryExecutionId"]
    while (st := athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"])["State"] in ("QUEUED", "RUNNING"):
        time.sleep(1)
    return st["State"], st.get("StateChangeReason", "")


todo = []
for path in sorted(glob.glob(os.path.join(HERE, "sql", "views", "*.sql"))):
    with open(path) as f:
        sql = "\n".join(l for l in f.read().replace("{stage}", STAGE).splitlines() if not l.startswith("--"))
    todo.append((os.path.basename(path)[:-4], sql))
print(f"{len(todo)} view file(s) → acmeplus_kpi_{STAGE}")

# a view can read another view: retry the failed ones until a round makes no progress
while todo:
    failed = []
    for name, sql in todo:
        state, why = run(sql)
        print(f"   {name:34} {state}")
        if state != "SUCCEEDED":
            failed.append((name, sql, why))
    if len(failed) == len(todo):
        for name, _, why in failed:
            print(f"STOP {name}: {why[:300]}")
        break
    todo = [(n, s) for n, s, _ in failed]
print("DONE" if not todo else "some views failed: send me the lines above")
