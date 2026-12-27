"""Fill a stage's rule tables + static files FROM THE REPO (no prod needed).

  config/<table>.json   → DynamoDB <table>_<stage>          ({stage} replaced)
  data/bronze/plans/... → s3://acmeplus-lake-oza-2026-<stage>/bronze/plans/...
Run after `npx cdk deploy --all`.   CloudShell:  python3 seed.py --stage dev
Safe to re-run: items with the same key are overwritten with the repo version (the repo is the master copy).
Runs validate_config.py first: if the config check fails, nothing is written.
"""
import argparse
import decimal
import glob
import json
import os
import sys

import boto3

import validate_config

p = argparse.ArgumentParser()
p.add_argument("--stage", required=True)
STAGE = p.parse_args().stage
R, BUCKET = "eu-north-1", f"acmeplus-lake-oza-2026-{STAGE}"
HERE = os.path.dirname(os.path.abspath(__file__))

if validate_config.run(os.path.join(HERE, "config"), os.path.join(HERE, "sql", "views")) != 0:
    sys.exit("seed.py stopped: the config check failed, so nothing was written to DynamoDB or S3.")


def fill(v):
    """{stage} → real stage, JSON numbers → Decimal (DynamoDB), tagged lists → sets."""
    if isinstance(v, dict):
        return set(fill(x) for x in v["__set__"]) if set(v) == {"__set__"} else {k: fill(x) for k, x in v.items()}
    if isinstance(v, list):
        return [fill(x) for x in v]
    if isinstance(v, str):
        return v.replace("{stage}", STAGE)
    return v


ddb = boto3.resource("dynamodb", region_name=R)
for path in sorted(glob.glob(os.path.join(HERE, "config", "*.json"))):
    name = os.path.basename(path)[:-5]
    with open(path) as f:
        items = json.load(f, parse_float=decimal.Decimal, parse_int=decimal.Decimal)
    with ddb.Table(f"{name}_{STAGE}").batch_writer() as w:
        for it in items:
            w.put_item(Item=fill(it))
    print(f"config/{name}.json → {name}_{STAGE:6} {len(items)} item(s)")

s3, n = boto3.client("s3", region_name=R), 0
data = os.path.join(HERE, "data")
for root, _, files in os.walk(data):
    for f in files:
        local = os.path.join(root, f)
        s3.upload_file(local, BUCKET, os.path.relpath(local, data).replace(os.sep, "/"))
        n += 1
print(f"data/ → s3://{BUCKET}/  {n} file(s)")
print("DONE")
