"""Data lake · Phase 13.4 · ONE generic silver job for every dataset and client (Glue, PySpark).

Replaces acmeplus-silver-payments / -subscriptions / -usage / -users. Everything that was different
between them now lives in DynamoDB dl_etl_config (silver#<dataset>). No job bookmarks: the run gets
a MANIFEST (JSON in S3) that lists exactly which bronze files to process.

Job arguments
  --client    acmeplus
  --dataset   payments | subscription_events | usage_events | users
  --run_id    pipeline run id (written to the logs)
  --manifest  s3://<bucket>/pipeline/manifests/<client>/<run_id>/<dataset>.json  {"files": ["bronze/...", ...]}
  --mode      prod (default) = write the real silver tables
              test           = write <silver db>_test tables under test13/ (identity test, nothing real touched)

The 6 steps (same as the old jobs): read -> fix types -> map -> clean + mark (SQL) -> dedupe -> write good / quarantine
"""
import json
import sys
from urllib.parse import urlparse

import boto3
from awsglue.context import GlueContext
from awsglue.dynamicframe import DynamicFrame
from awsglue.job import Job
from awsglue.transforms import ApplyMapping, DropFields, Filter
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext

args = getResolvedOptions(sys.argv, ["JOB_NAME", "client", "dataset", "run_id", "manifest", "mode"])
CLIENT, DATASET, RUN_ID, MODE = args["client"], args["dataset"], args["run_id"], args["mode"]

sc = SparkContext.getOrCreate()
glue = GlueContext(sc)
spark = glue.spark_session
job = Job(glue)
job.init(args["JOB_NAME"], args)

# ---------- config (DynamoDB) ----------
CONFIG_TABLE = sys.argv[sys.argv.index("--config_table") + 1] if "--config_table" in sys.argv else "dl_etl_config"  # 14
table = boto3.resource("dynamodb").Table(CONFIG_TABLE)
settings = table.get_item(Key={"client": CLIENT, "config_key": "pipeline#settings"})["Item"]
cfg = table.get_item(Key={"client": CLIENT, "config_key": f"silver#{DATASET}"}).get("Item")
if not cfg or not cfg.get("is_active"):
    raise ValueError(f"no active config silver#{DATASET} for client {CLIENT}")
BUCKET = settings["bucket"]
src = cfg["source"]

# ---------- manifest: the exact files of this run ----------
u = urlparse(args["manifest"])
manifest = json.loads(boto3.client("s3").get_object(Bucket=u.netloc, Key=u.path.lstrip("/"))["Body"].read())
if isinstance(manifest, str):          # Step Functions writes the S3 Body as a JSON *string*: decode a second time
    manifest = json.loads(manifest)
files = manifest["files"]
keys = set(files)                                           # bronze/<dataset>/dt=.../<file>
dts = sorted({k.split("dt=")[1].split("/")[0] for k in files})
summary = {"client": CLIENT, "dataset": DATASET, "run_id": RUN_ID, "mode": MODE, "files": len(files), "dts": dts}


def write(df, target, ctx):
    """Append one frame to its silver/quarantine table (same sink as the old jobs)."""
    if df.limit(1).count() == 0:
        print(f"nothing to write for {target['table']}")
        return 0
    n = df.count()
    if cfg.get("repartition_by_partition") and target["partition_by"]:
        df = df.repartition(*target["partition_by"])
    frame = DynamicFrame.fromDF(df, glue, ctx)
    db, prefix = target["database"], ""
    if MODE == "test":
        db, prefix = f"{db}_test", "test13/"
    elif cfg.get("glue_dq_publish"):
        from awsgluedq.transforms import EvaluateDataQuality
        EvaluateDataQuality().process_rows(frame=frame, ruleset="Rules = [ ColumnCount > 0 ]",
            publishing_options={"dataQualityEvaluationContext": f"{DATASET}_{ctx}", "enableDataQualityResultsPublishing": True},
            additional_options={"dataQualityResultsPublishing.strategy": "BEST_EFFORT", "observations.scope": "ALL"})
    sink = glue.getSink(path=f"s3://{BUCKET}/{prefix}{target['path']}", connection_type="s3",
                        updateBehavior="UPDATE_IN_DATABASE", partitionKeys=list(target["partition_by"]),
                        enableUpdateCatalog=True, transformation_ctx=ctx)
    sink.setCatalogInfo(catalogDatabase=db, catalogTableName=target["table"])
    sink.setFormat("glueparquet", compression="snappy")
    sink.writeFrame(frame)
    return n


if not files:
    print("empty manifest: nothing to do")
else:
    # 1) read: same catalog table as the old job, only the dt folders of this run, plus the source file name
    predicate = "dt in (" + ",".join(f"'{d}'" for d in dts) + ")"
    dyf = glue.create_dynamic_frame.from_catalog(
        database=src["database"], table_name=src["table"], push_down_predicate=predicate,
        additional_options={"attachFilename": "_src_file"}, transformation_ctx=f"src_{DATASET}")
    if "_src_file" in [f.name for f in dyf.schema().fields]:
        marker = f"{BUCKET}/"                                       # s3://bucket/key -> key
        dyf = Filter.apply(frame=dyf, f=lambda r: (r["_src_file"] or "").split(marker, 1)[-1] in keys)
        dyf = DropFields.apply(frame=dyf, paths=["_src_file"])
    else:
        print("WARNING: file names not available, processing the whole dt folders")

    if len(dyf.toDF().take(1)) == 0:
        # 14.4: this used to print a note and SUCCEED, so the files were cleared as "done" and lost (prod lost 30 days
        # of subscriptions + usage: the crawler had not registered their dt partitions). Files listed but 0 rows read
        # is never normal (the gatekeeper already rejects empty files), so stop loudly: the files stay pending.
        raise RuntimeError(f"{len(files)} manifest file(s) for {DATASET} but 0 rows read (dts {dts[:3]}...). "
                           "Are their dt partitions in the catalog? Check the crawler.")
    else:
        # 2) fix mixed types, 3) map / rename
        if cfg.get("resolve_choice"):
            dyf = dyf.resolveChoice(specs=[tuple(x) for x in cfg["resolve_choice"]])
        if cfg.get("apply_mapping"):
            dyf = ApplyMapping.apply(frame=dyf, mappings=[tuple(m) for m in cfg["apply_mapping"]])
        # 4) clean + mark (SQL from config), 5) dedupe
        dyf.toDF().createOrReplaceTempView("src")
        out = spark.sql(cfg["select_sql"]).dropDuplicates(list(cfg["dedupe_keys"]))
        good = out.filter("check_result = 'ok'").drop(*cfg["drop_on_good"])
        bad = out.filter("check_result <> 'ok'")
        # 6) write
        summary["quarantine_rows"] = write(bad, cfg["quarantine"], f"{DATASET}_bad")
        summary["silver_rows"] = write(good, cfg["silver"], f"{DATASET}_good")

print("SILVER_RESULT " + json.dumps(summary))
job.commit()
