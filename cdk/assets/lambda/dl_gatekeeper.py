"""Data lake · Phase 13.3 · gatekeeper v2 (Python 3.12). Replaces the code of acmeplus-gatekeeper.

Same job as v1:  s3://BUCKET/landing/bronze/<dataset>/dt=YYYY-MM-DD/<file>
  good -> s3://BUCKET/bronze/<dataset>/dt=YYYY-MM-DD/<file>       + registry item (pending for the next run)
  bad  -> s3://BUCKET/quarantine/rejected/<reason>/bronze/...       + registry item (REJECTED) + SNS email

New in v2:
  rules come from DynamoDB dl_etl_config (gatekeeper#<dataset>, pipeline#settings), not from the code
  strict date (YYYY-MM-DD only), file extension, required columns (first line only, S3 Range read)
  duplicates blocked by a conditional put in dl_file_registry (first writer wins), plus the old bronze check

Checks in order: bad_path, unknown_dataset, bad_dt, bad_extension, empty_file, bad_header, duplicate
Environment variables: CLIENT, TOPIC_ARN, CONFIG_TABLE (default dl_etl_config), REGISTRY_TABLE (default dl_file_registry)
"""
import csv
import datetime
import io
import json
import os
import re
import time
import urllib.parse

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

s3 = boto3.client("s3")
sns = boto3.client("sns")
ddb = boto3.resource("dynamodb")

CLIENT = os.environ["CLIENT"]
TOPIC_ARN = os.environ.get("TOPIC_ARN")
CONFIG = ddb.Table(os.environ.get("CONFIG_TABLE", "dl_etl_config"))
REGISTRY = ddb.Table(os.environ.get("REGISTRY_TABLE", "dl_file_registry"))

PATTERN = re.compile(r"^landing/bronze/([^/]+)/dt=([^/]+)/([^/]+)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEADER_BYTES = 65535                    # read at most 64 KB to find the first line
CACHE_SECONDS = 300                     # config is re-read at most every 5 minutes per Lambda instance
_cache = {"at": 0, "settings": None, "rules": None}


def config():
    """settings + {dataset: gatekeeper rule} for this client, cached for CACHE_SECONDS."""
    if time.time() - _cache["at"] > CACHE_SECONDS:
        items = CONFIG.query(KeyConditionExpression=Key("client").eq(CLIENT))["Items"]
        _cache["settings"] = next(i for i in items if i["config_key"] == "pipeline#settings")
        _cache["rules"] = {i["dataset"]: i for i in items
                           if i["config_key"].startswith("gatekeeper#") and i.get("is_active")}
        _cache["at"] = time.time()
    return _cache["settings"], _cache["rules"]


def first_line(bucket, key):
    body = s3.get_object(Bucket=bucket, Key=key, Range=f"bytes=0-{HEADER_BYTES}")["Body"].read()
    return body.decode("utf-8-sig", errors="replace").splitlines()[0] if body else ""


def columns_of(line, fmt):
    if fmt == "csv":
        return {c.strip() for c in next(csv.reader(io.StringIO(line)))}
    return set(json.loads(line).keys())          # json lines: keys of the first record


def bronze_exists(bucket, key):
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def check(bucket, key, size):
    """Return (reason, dataset, dt, target). reason is None when the file is good."""
    m = PATTERN.match(key)
    if not m:
        return "bad_path", None, None, None
    dataset, dt, name = m.groups()
    settings, rules = config()
    rule = rules.get(dataset)
    if rule is None:
        return "unknown_dataset", dataset, dt, None
    try:
        if not DATE.match(dt):
            raise ValueError
        datetime.datetime.strptime(dt, "%Y-%m-%d")                    # real calendar day
    except ValueError:
        return "bad_dt", dataset, dt, None
    if not name.lower().endswith(rule["extension"]):
        return "bad_extension", dataset, dt, None
    if size == 0:
        return "empty_file", dataset, dt, None
    try:
        missing = set(rule["required_columns"]) - columns_of(first_line(bucket, key), rule["format"])
    except Exception:                                               # unreadable first line / not JSON
        missing = {"<unreadable>"}
    if missing:
        print(f"missing columns: {sorted(missing)}")
        return "bad_header", dataset, dt, None
    return None, dataset, dt, f"{settings['prefixes']['bronze']}{dataset}/dt={dt}/{name}"


def move(bucket, src, dst):
    s3.copy_object(Bucket=bucket, Key=dst, CopySource={"Bucket": bucket, "Key": src})
    s3.delete_object(Bucket=bucket, Key=src)


def lambda_handler(event, context):
    obj, bucket = event["detail"]["object"], event["detail"]["bucket"]["name"]
    key = urllib.parse.unquote_plus(obj["key"])
    size = int(obj.get("size", 0))
    settings, _ = config()
    now = datetime.datetime.now(datetime.timezone.utc)
    base = {"client": CLIENT, "size": size, "etag": obj.get("etag", ""),
            "received_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": int(now.timestamp()) + int(settings["registry_ttl_days"]) * 86400}

    reason, dataset, dt, target = check(bucket, key, size)

    if reason is None:
        item = dict(base, file_key=f"{bucket}/{target}", dataset=dataset, dt=dt,
                    status="ACCEPTED", source_key=key, pending_client=CLIENT)
        try:
            if bronze_exists(bucket, target):                       # loaded before the registry existed
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
            REGISTRY.put_item(Item=item, ConditionExpression="attribute_not_exists(file_key)")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            reason = "duplicate"
        else:
            try:
                move(bucket, key, target)
            except Exception:
                REGISTRY.delete_item(Key={"file_key": item["file_key"]})   # undo the claim, let a retry work
                raise
            print(f"ACCEPTED {key} -> {target}")
            return {"status": "accepted", "to": target}

    dst = f"{settings['prefixes']['rejected']}{reason}/{key[len('landing/'):]}"
    move(bucket, key, dst)
    REGISTRY.put_item(Item=dict(base, file_key=f"{bucket}/{dst}", dataset=dataset or "-", dt=dt or "-",
                                status="REJECTED", reason=reason, source_key=key))
    print(f"REJECTED {reason}: {key} -> {dst}")
    if TOPIC_ARN:
        sns.publish(TopicArn=TOPIC_ARN, Subject=f"{CLIENT}: file rejected ({reason})",
                    Message=f"File: s3://{bucket}/{key}\nReason: {reason}\nMoved to: s3://{bucket}/{dst}\n"
                            f"No pipeline run will pick up this file.")
    return {"status": "rejected", "reason": reason, "key": key}
