import sys, datetime
from pyspark.conf import SparkConf
from pyspark.context import SparkContext
from awsglue.context import GlueContext
from awsglue.job import Job
from awsglue.utils import getResolvedOptions
from pyspark.sql import functions as F
from pyspark.sql.window import Window

def _opt(name, default):                                   # 14: optional job parameter, prod keeps the defaults
    flag = f"--{name}"
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default
BUCKET = "s3://" + _opt("lake_bucket", "acmeplus-lake-oza-2026")
DB_SUFFIX = _opt("db_suffix", "")                          # 14: "_dev" for the CDK dev copy
GOLD_DB, SILVER_DB, BRONZE_DB = f"acmeplus_gold{DB_SUFFIX}", f"acmeplus_silver{DB_SUFFIX}", f"acmeplus_bronze{DB_SUFFIX}"
GOLD, AUDIT = f"glue_catalog.{GOLD_DB}", f"glue_catalog.acmeplus_audit{DB_SUFFIX}"
# 9.7: INCREMENTAL. Only days touched by new silver folders are rebuilt in the 3 facts + 2 aggregates.
#      First run (no watermark) or job parameter --FULL_REFRESH true = full rebuild.
#      Facts are partitioned by date_key; small files compacted + old snapshots expired at the end.
# 9.4: stable surrogate keys for plan, promo, user (no substring / row_number / fixed list).
# 8.5: no hard-coded dates. START, END, PROMO_LAUNCH and the dim_date range are read from the data below.

# Iceberg: a Spark catalog called glue_catalog, files in S3 gold/, tables in the Glue Data Catalog
conf = SparkConf()
conf.set("spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions")
conf.set("spark.sql.catalog.glue_catalog", "org.apache.iceberg.spark.SparkCatalog")
conf.set("spark.sql.catalog.glue_catalog.warehouse", f"{BUCKET}/gold/")
conf.set("spark.sql.catalog.glue_catalog.catalog-impl", "org.apache.iceberg.aws.glue.GlueCatalog")
conf.set("spark.sql.catalog.glue_catalog.io-impl", "org.apache.iceberg.aws.s3.S3FileIO")

args = getResolvedOptions(sys.argv, ["JOB_NAME"])          # JOB_RUN_ID is reserved: Glue adds it itself
sc = SparkContext(conf=conf)
glue = GlueContext(sc)
spark = glue.spark_session
job = Job(glue)
job.init(args["JOB_NAME"], args)

FULL_REFRESH = "--FULL_REFRESH" in sys.argv and \
    sys.argv[sys.argv.index("--FULL_REFRESH") + 1].lower() == "true"            # 9.7: optional job parameter
WATERMARK = f"{AUDIT}.gold_watermark"                                         # 9.7: last silver dt already in gold

RUN_ID = args.get("JOB_RUN_ID", "manual-" + datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S"))
started = datetime.datetime.utcnow()
loads = []                            # (table, rows_written, rows_excluded) for the audit

def read(table, db=SILVER_DB, pred=None):
    if pred:                                          # 9.7: partition pushdown, only matching dt= folders are read
        return glue.create_dynamic_frame.from_catalog(database=db, table_name=table,
                                                      push_down_predicate=pred).toDF()
    return glue.create_dynamic_frame.from_catalog(database=db, table_name=table).toDF()

def read_window(table, pred, schema_pred):
    """9.7 fix: when no dt= folder matches, Glue returns a frame with NO columns (same trap as 8.0).
    Then borrow the columns from one known folder and keep 0 rows."""
    df = read(table, pred=pred)
    if not df.columns:
        df = read(table, pred=schema_pred).limit(0)
    return df

def track(df, source):                # tracking columns on every gold row
    return (df.withColumn("_run_id", F.lit(RUN_ID))
              .withColumn("_source", F.lit(source))
              .withColumn("_loaded_at", F.current_timestamp()))

def date_key(col):                    # 2026-07-01 -> 20260701
    return F.date_format(col, "yyyyMMdd").cast("int")

def stable_keys(ids, natural, key, table, extra=()):
    """9.4: a row keeps the key it got in an earlier run; only new ids get max+1, max+2, ...
    Keys never shift, so facts and the MERGE table subscriptions_current stay correct."""
    cols = [natural, key, *extra]
    try:
        old = (spark.table(f"{GOLD}.{table}").filter(F.col(key) > 0).select(*cols)
               .withColumn("_rn", F.row_number().over(Window.partitionBy(natural).orderBy(key)))
               .filter("_rn = 1").drop("_rn").localCheckpoint())   # read BEFORE replace; one key per id
    except Exception:                                    # first run: the table does not exist yet
        old = ids.limit(0).select(natural).withColumn(key, F.lit(None).cast("int"))
        for c in extra:
            old = old.withColumn(c, F.lit(None).cast("string"))
    max_key = old.agg(F.max(key)).first()[0] or 0
    known = ids.join(old, natural, "left")
    new = (known.filter(F.col(key).isNull()).drop(key)
           .withColumn(key, (F.lit(max_key) + F.row_number().over(Window.orderBy(natural))).cast("int")))
    return known.filter(F.col(key).isNotNull()).unionByName(new)

def no_duplicate_keys(df, key, table):               # 9.4 guard: stop before a broken dimension is saved
    if df.groupBy(key).count().filter("count > 1").limit(1).count() > 0:
        raise Exception(f"9.4: duplicate {key} in {table}")

def audit_count(table, excluded):
    t = spark.table(f"{GOLD}.{table}")
    loads.append((table, t.count(), t.filter("exclude_from_kpi = 1").count() if excluded else 0))

def save(df, table, excluded=False):                  # dimensions: small, always fully rebuilt
    df.writeTo(f"{GOLD}.{table}").using("iceberg").createOrReplace()
    audit_count(table, excluded)

def save_window(df, table, excluded=False, keep_unknown_date=False):
    """9.7: full mode = rebuild the table (partitioned by date_key).
    Incremental = replace ONLY the rows of days >= WINDOW_KEY, in one atomic Iceberg commit.
    Every windowed table is partitioned by date_key, so the replaced rows are whole files (Iceberg requires it)."""
    if FULL:
        df.writeTo(f"{GOLD}.{table}").using("iceberg").partitionedBy(F.col("date_key")).createOrReplace()
    else:
        cond = F.col("date_key") >= F.lit(WINDOW_KEY)
        if keep_unknown_date:                         # rows with date_key -1 are recomputed too
            cond = cond | (F.col("date_key") == -1)
        df.filter(cond).writeTo(f"{GOLD}.{table}").overwrite(cond)
    audit_count(table, excluded)

def maintain(table):                                  # 9.7: compact small files, drop old snapshots
    older = (datetime.datetime.utcnow() - datetime.timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        spark.sql(f"""CALL glue_catalog.system.rewrite_data_files(table => '{GOLD_DB}.{table}',
                      options => map('min-input-files', '5'))""")
        spark.sql(f"""CALL glue_catalog.system.expire_snapshots(table => '{GOLD_DB}.{table}',
                      older_than => TIMESTAMP '{older}', retain_last => 5)""")
    except Exception as e:                            # housekeeping must never fail the load
        print(f"9.7 maintenance skipped for {table}: {str(e)[:200]}")

spark.sql(f"CREATE DATABASE IF NOT EXISTS {AUDIT}")
status, message = "SUCCEEDED", ""

try:
    subs_ok, subs_bad = read("subscription_events"), read("quarantine_subscription_events")
    use_bad = read("quarantine_usage_events")
    pay, users, plans = read("payments"), read("users"), read("plans", db=BRONZE_DB)

    # 8.5: the data decides the period (it grows with every new day)
    START, END = pay.agg(F.min("dt"), F.max("dt")).first()              # first / last data day, e.g. 2026-07-01 / 2026-09-29
    START, END = str(START)[:10], str(END)[:10]                         # 9.7: same type whether dt is text or date

    # ---------- 9.7: which days must be rebuilt? ----------
    try:
        LAST_DT = spark.table(WATERMARK).agg(F.max("last_dt")).first()[0]
    except Exception:
        LAST_DT = None                                                  # first 9.7 run: no watermark yet
    FULL = FULL_REFRESH or LAST_DT is None
    if FULL:
        use_ok = read("usage_events")
        WINDOW_START = None
        NEW_LAST_DT = max(END, str(use_ok.agg(F.max("dt")).first()[0])[:10])
    else:
        # the window starts at the EARLIEST event date found in the new folders (late events included)
        new_use = read_window("usage_events", f"dt > '{LAST_DT}'", f"dt = '{LAST_DT}'")   # may be empty
        firsts = [new_use.agg(F.min(F.to_date("event_time"))).first()[0],
                  pay.filter(F.col("dt") > LAST_DT).agg(F.min(F.to_date("paid_at"))).first()[0]]
        if "dt" in subs_ok.columns:
            firsts.append(subs_ok.filter(F.col("dt") > LAST_DT).agg(F.min(F.to_date("event_time"))).first()[0])
        firsts = [d for d in firsts if d is not None]
        last_new = new_use.agg(F.max("dt")).first()[0]
        last_new = str(last_new)[:10] if last_new else None
        NEW_LAST_DT = max([d for d in (LAST_DT, END, last_new) if d])
        # nothing new -> a window after the last day: the facts are left as they are
        WINDOW_START = min(firsts) if firsts else (datetime.date.fromisoformat(END) + datetime.timedelta(days=1))
        # events dated >= WINDOW_START sit in folders dt >= WINDOW_START - 1 (midnight spill)
        read_from = (WINDOW_START - datetime.timedelta(days=1)).isoformat()
        use_ok = read_window("usage_events", f"dt >= '{read_from}'", f"dt = '{LAST_DT}'")
        pay_window = pay.filter(F.col("dt") >= read_from)
    WINDOW_KEY = int(WINDOW_START.strftime("%Y%m%d")) if WINDOW_START else None
    print(f"9.7 mode={'FULL' if FULL else 'INCREMENTAL'} last_dt={LAST_DT} window_start={WINDOW_START} new_last_dt={NEW_LAST_DT}")
    promo_first = (subs_ok.filter(F.col("promo_code").isNotNull())
                   .agg(F.min(F.to_date("event_time"))).first()[0])     # first day a promo code appears (2026-08-30)
    PROMO_LAUNCH = promo_first.isoformat() if promo_first else "9999-12-31"

    # ---------- DIMENSIONS ----------
    # 8.5: calendar from 31 days before the first data day (late events) to 365 days after the last one
    dim_date = (spark.sql(f"SELECT explode(sequence(date_sub(to_date('{START}'), 31), date_add(to_date('{END}'), 365), interval 1 day)) AS full_date")
        .withColumn("date_key", date_key("full_date"))
        .withColumn("year", F.year("full_date"))
        .withColumn("month", F.month("full_date"))
        .withColumn("month_name", F.date_format("full_date", "MMMM"))
        .withColumn("day_of_week", F.date_format("full_date", "EEEE"))
        .withColumn("is_weekend", F.dayofweek("full_date").isin(1, 7).cast("int"))
        .withColumn("is_month_end", (F.last_day("full_date") == F.col("full_date")).cast("int"))
        .unionByName(spark.sql("SELECT -1 AS date_key"), allowMissingColumns=True))
    save(dim_date, "dim_date")

    # 9.4: was substring(plan_id, 2, 1) -> P10 would get key 1 (same as P1). Now stable keys.
    dim_plan = (stable_keys(plans, "plan_id", "plan_key", "dim_plan")
        .unionByName(spark.sql("SELECT -1 AS plan_key, 'UNKNOWN' AS plan_id, 'Unknown plan' AS plan_name"),
                     allowMissingColumns=True))
    no_duplicate_keys(dim_plan, "plan_key", "dim_plan")
    save(dim_plan, "dim_plan")

    # 9.4: promo codes come from the data (was a fixed list of 2 codes); known codes keep their key
    promo_src = subs_ok.select("promo_code")
    if "promo_code" in subs_bad.columns:
        promo_src = promo_src.unionByName(subs_bad.select("promo_code"))
    promo_codes = promo_src.filter(F.col("promo_code").isNotNull()).distinct()
    promo_real = (stable_keys(promo_codes, "promo_code", "promo_key", "dim_promo", extra=("promo_description",))
        .withColumn("promo_description",
                    F.coalesce("promo_description", F.concat(F.lit("Promo code "), F.col("promo_code")))))
    promo_special = spark.sql("""SELECT * FROM VALUES
        (-2, 'N/A',      'Not applicable: event before the promo launch'),
        (-1, 'UNKNOWN',  'Unknown promo code'),
        (0,  'NONE',     'No promo code used')
        AS t(promo_key, promo_code, promo_description)""")
    dim_promo = promo_special.unionByName(promo_real.select("promo_key", "promo_code", "promo_description"))
    no_duplicate_keys(dim_promo, "promo_key", "dim_promo")
    save(dim_promo, "dim_promo")

    # 9.4: was row_number() over all users -> a new user would shift every key after it. Now stable keys.
    if "dt" in users.columns:                         # 9.6: users arrive as daily deltas -> keep the LATEST version
        users_dedup = (users.withColumn("_rn", F.row_number().over(
                           Window.partitionBy("user_id").orderBy(F.col("dt").desc())))
                       .filter("_rn = 1").drop("_rn"))
    else:
        users_dedup = users.dropDuplicates(["user_id"])
    dim_user = (stable_keys(users_dedup, "user_id", "user_key", "dim_user")
        .select("user_key", "user_id", "signup_date",
                F.coalesce("country", F.lit("Unknown")).alias("country"), "device", "marketing_opt_in")
        .unionByName(spark.sql("SELECT -1 AS user_key, 'UNKNOWN' AS user_id, 'Unknown' AS country"),
                     allowMissingColumns=True))
    no_duplicate_keys(dim_user, "user_key", "dim_user")
    save(dim_user, "dim_user")

    user_map = spark.table(f"{GOLD}.dim_user").select("user_id", "user_key")
    plan_map = spark.table(f"{GOLD}.dim_plan").select("plan_id", "plan_key")
    promo_map = (spark.table(f"{GOLD}.dim_promo").filter("promo_key > 0")              # 9.4
        .select("promo_code", F.col("promo_key").alias("promo_key_map")))

    # 7c-4: payment outcome per subscription event (refunds share event_id, so keep only the charge)
    pay_status = (pay.filter(F.col("status").isin("SUCCESS", "FAILED"))
        .groupBy("event_id").agg(F.max("status").alias("payment_status")))

    # 7c-5: every plan has a unique price, so a missing plan can be read from the amount
    price_map = (spark.table(f"{GOLD}.dim_plan").filter("plan_key > 0")
        .select(F.round("price", 2).alias("price_r"), F.col("plan_key").alias("plan_key_by_price")))
    # 7c-5 fallback (cancel events have no amount): the user's last known plan before this event
    w_prev = (Window.partitionBy("user_id").orderBy("event_time", "event_id")
              .rowsBetween(Window.unboundedPreceding, -1))

    # ---------- FACT: subscription events (silver + quarantine, flagged) ----------
    subs_all = track(subs_ok, "silver").unionByName(track(subs_bad, "quarantine"), allowMissingColumns=True)
    fact_sub = (subs_all.join(user_map, "user_id", "left").join(plan_map, "plan_id", "left")
        .join(pay_status, "event_id", "left")                                         # 7c-4
        .join(F.broadcast(promo_map), "promo_code", "left")                           # 9.4
        .withColumn("price_r", F.round("amount", 2))                                  # 7c-5
        .join(F.broadcast(price_map), "price_r", "left")                              # 7c-5
        .withColumn("plan_key_prev", F.last("plan_key", ignorenulls=True).over(w_prev))  # 7c-5
        .withColumn("plan_inferred",                                                  # 7c-5
            (F.col("plan_key").isNull() &
             F.coalesce("plan_key_by_price", "plan_key_prev").isNotNull()).cast("int"))
        .withColumn("user_key", F.coalesce("user_key", F.lit(-1)))
        .withColumn("plan_key", F.coalesce("plan_key", "plan_key_by_price", "plan_key_prev", F.lit(-1)))  # 7c-5
        .withColumn("promo_key",
            F.when(F.col("event_time") < F.lit(PROMO_LAUNCH).cast("timestamp"), -2)
             .when(F.col("promo_code").isNull(), 0)
             .otherwise(F.coalesce("promo_key_map", F.lit(-1))))                       # 9.4: from dim_promo
        .withColumn("date_key", F.coalesce(date_key("event_time"), F.lit(-1)))
        .withColumn("flag_unknown_plan", (F.col("plan_key") == -1).cast("int"))
        .withColumn("is_never_activated",                                             # 7c-4
            ((F.col("event_type") == "subscribe") & (F.col("payment_status") == "FAILED")).cast("int"))
        .withColumn("exclude_from_kpi", F.lit(0))
        .select("event_id", "date_key", "user_key", "plan_key", "promo_key", "event_type", "event_time",
                "amount", "reason",
                F.col("source").alias("channel"),                                     # 7c-1
                "payment_status", "is_never_activated", "plan_inferred",              # 7c-4, 7c-5
                "flag_unknown_plan", "exclude_from_kpi", "_source", "_run_id", "_loaded_at"))
    save_window(fact_sub, "fact_subscription_event", excluded=True, keep_unknown_date=True)   # 9.7
    fact_sub = spark.table(f"{GOLD}.fact_subscription_event")

    # ---------- FACT: payments ----------
    fact_pay = (track(pay if FULL else pay_window, "silver")                         # 9.7
        .join(user_map, "user_id", "left")
        .join(fact_sub.select("event_id", "plan_key"), "event_id", "left")
        .withColumn("user_key", F.coalesce("user_key", F.lit(-1)))
        .withColumn("plan_key", F.coalesce("plan_key", F.lit(-1)))
        .withColumn("date_key", date_key("paid_at"))
        .withColumn("is_success", (F.col("status") == "SUCCESS").cast("int"))
        .withColumn("is_refund", (F.col("status") == "REFUNDED").cast("int"))
        .withColumn("exclude_from_kpi", F.lit(0))
        .select("payment_id", "event_id", "date_key",
                "paid_at",                                                            # 7c-2
                "user_key", "plan_key", "amount", "fee", "currency",
                "status", "method", "is_success", "is_refund", "exclude_from_kpi", "_source", "_run_id", "_loaded_at"))
    save_window(fact_pay, "fact_payment", excluded=True)                              # 9.7

    # ---------- FACT: usage per user per day (silver + quarantine, flagged) ----------
    use_all = track(use_ok, "silver").unionByName(track(use_bad, "quarantine"), allowMissingColumns=True)
    fact_use = (use_all.join(user_map, "user_id", "left")
        .withColumn("user_key", F.coalesce("user_key", F.lit(-1)))
        .withColumn("date_key", date_key("event_time"))
        .withColumn("exclude_from_kpi", (F.col("user_key") == -1).cast("int"))
        .groupBy("date_key", "user_key", "device", "exclude_from_kpi", "_run_id")
        .agg(F.count("*").alias("events"),
             F.sum(F.when(F.col("action") == "play", 1).otherwise(0)).alias("plays"),
             F.sum("watch_seconds").alias("watch_seconds"),
             F.max("_loaded_at").alias("_loaded_at"))
        .withColumn("_source", F.lit("silver+quarantine")))
    save_window(fact_use, "fact_usage_daily", excluded=True)                          # 9.7

    # 7c-3: app version adoption per day (small aggregate; fact_usage_daily keeps its grain)
    agg_app = (use_ok.join(user_map, "user_id", "left")
        .withColumn("date_key", date_key("event_time"))
        .groupBy("date_key", "app_version", "device")
        .agg(F.countDistinct("user_key").alias("users"),
             F.count("*").alias("events"),
             F.sum("watch_seconds").alias("watch_seconds")))
    save_window(track(agg_app, "silver"), "agg_usage_app_version_daily")   # 9.7

    # ---------- SNAPSHOT: active subscriptions at the end of each day ----------
    w = Window.partitionBy("user_key").orderBy("event_time", "event_id")
    snap = (fact_sub.filter("user_key <> -1 AND is_never_activated = 0")              # 7c-4
        .withColumn("event_date", F.to_date("event_time"))
        .withColumn("next_date", F.lead("event_date").over(w))
        .filter(F.col("event_type") != "cancel")
        .withColumn("start", F.greatest("event_date", F.lit(START).cast("date"),          # 9.7: only the window
                                        F.lit((WINDOW_START or datetime.date.fromisoformat(START)).isoformat()).cast("date")))
        .withColumn("end", F.least(F.coalesce(F.date_sub("next_date", 1), F.lit(END).cast("date")),
                                   F.lit(END).cast("date")))
        .filter(F.col("end") >= F.col("start"))
        .withColumn("snapshot_date", F.explode(F.sequence("start", "end")))
        .groupBy(date_key("snapshot_date").alias("date_key"), "plan_key")
        .agg(F.countDistinct("user_key").alias("active_subscriptions")))
    save_window(track(snap, "fact_subscription_event"), "fact_active_subscriptions_daily")  # 9.7

    # ---------- STATE: latest status per user, upserted with MERGE ----------
    wl = Window.partitionBy("user_key").orderBy(F.col("event_time").desc(), F.col("event_id").desc())
    latest = (fact_sub.filter("user_key <> -1")
        .withColumn("rn", F.row_number().over(wl)).filter("rn = 1")
        .select("user_key", "plan_key",
                F.when(F.col("event_type") == "cancel", "cancelled")
                 .when(F.col("is_never_activated") == 1, "never_activated")           # 7c-4
                 .otherwise("active").alias("status"),
                F.col("event_type").alias("last_event_type"), F.col("event_time").alias("last_event_time")))
    latest.createOrReplaceTempView("latest")
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {GOLD}.subscriptions_current (
        user_key int, plan_key int, status string, last_event_type string,
        last_event_time timestamp, _run_id string, _loaded_at timestamp) USING iceberg""")
    # 7c-4: also update when the status or plan changed for the same event (re-classification)
    spark.sql(f"""MERGE INTO {GOLD}.subscriptions_current t
        USING latest s ON t.user_key = s.user_key
        WHEN MATCHED AND (s.last_event_time > t.last_event_time
                          OR s.status <> t.status OR s.plan_key <> t.plan_key) THEN UPDATE SET
            plan_key = s.plan_key, status = s.status, last_event_type = s.last_event_type,
            last_event_time = s.last_event_time, _run_id = '{RUN_ID}', _loaded_at = current_timestamp()
        WHEN NOT MATCHED THEN INSERT (user_key, plan_key, status, last_event_type, last_event_time, _run_id, _loaded_at)
            VALUES (s.user_key, s.plan_key, s.status, s.last_event_type, s.last_event_time, '{RUN_ID}', current_timestamp())""")
    loads.append(("subscriptions_current", spark.table(f"{GOLD}.subscriptions_current").count(), 0))

    # ---------- 9.7: housekeeping + watermark (only reached when every write above succeeded) ----------
    for t in ["fact_subscription_event", "fact_payment", "fact_usage_daily", "agg_usage_app_version_daily",
              "fact_active_subscriptions_daily", "subscriptions_current"]:
        maintain(t)
    spark.createDataFrame([(NEW_LAST_DT, RUN_ID, datetime.datetime.utcnow())],
        "last_dt string, run_id string, updated_at timestamp").writeTo(WATERMARK).using("iceberg").createOrReplace()

except Exception as e:
    status, message = "FAILED", str(e)[:1000]

# ---------- AUDIT: always written, success or failure ----------
spark.sql(f"""CREATE TABLE IF NOT EXISTS {AUDIT}.load_run (run_id string, job_name string,
    started_at timestamp, finished_at timestamp, status string, message string) USING iceberg""")
spark.sql(f"""CREATE TABLE IF NOT EXISTS {AUDIT}.table_load (run_id string, table_name string,
    rows_written bigint, rows_excluded bigint) USING iceberg""")
spark.createDataFrame([(RUN_ID, args["JOB_NAME"], started, datetime.datetime.utcnow(), status, message)],
    "run_id string, job_name string, started_at timestamp, finished_at timestamp, status string, message string"
    ).writeTo(f"{AUDIT}.load_run").append()
if loads:
    spark.createDataFrame([(RUN_ID, t, n, x) for t, n, x in loads],
        "run_id string, table_name string, rows_written bigint, rows_excluded bigint"
        ).writeTo(f"{AUDIT}.table_load").append()

if status == "FAILED":
    raise Exception(message)          # the run shows FAILED, but the audit row is already saved
job.commit()
