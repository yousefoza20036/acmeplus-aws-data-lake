# Acme Plus data lake

A complete, config-driven data lake on AWS for **Acme Plus**, a fake subscription streaming service.
Fake daily files (JSON and CSV) land in S3 → a gatekeeper checks them → Glue cleans them (silver) → builds a star schema (gold, Iceberg)
→ 19 data-quality checks run → Athena KPI views → Power BI dashboard. Everything is built with **AWS CDK (TypeScript)**
and runs by itself every day at **10:00 Cairo**.

![Architecture: nine steps from raw files to dashboards](docs/architecture.png)

## The dashboard

14 pages in Streamlit + DuckDB. The numbers come from the lake itself: **$25.6M revenue, 297k active subscriptions and
12.7M usage events, all generated** (1 July 2026 to 11 March 2027). No real customers, no real money.

![Overview page of the web dashboard](docs/screenshots/overview.png)

<details>
<summary><b>See the other 13 pages</b></summary>

<table>
<tr>
<td width="33%" valign="top"><a href="docs/screenshots/revenue.png"><img src="docs/screenshots/revenue.png" alt="Revenue page"></a><br><b>Revenue</b><br>Where does the money come from?</td>
<td width="33%" valign="top"><a href="docs/screenshots/subscribers.png"><img src="docs/screenshots/subscribers.png" alt="Subscribers page"></a><br><b>Subscribers</b><br>Who joins, who leaves, and why?</td>
<td width="33%" valign="top"><a href="docs/screenshots/retention.png"><img src="docs/screenshots/retention.png" alt="Retention page"></a><br><b>Retention</b><br>How many are still here after N months?</td>
</tr>
<tr>
<td width="33%" valign="top"><a href="docs/screenshots/engagement.png"><img src="docs/screenshots/engagement.png" alt="Engagement page"></a><br><b>Engagement</b><br>Do subscribers use the app?</td>
<td width="33%" valign="top"><a href="docs/screenshots/payments.png"><img src="docs/screenshots/payments.png" alt="Payments page"></a><br><b>Payments</b><br>Which charges fail, and when?</td>
<td width="33%" valign="top"><a href="docs/screenshots/promotions.png"><img src="docs/screenshots/promotions.png" alt="Promotions & value page"></a><br><b>Promotions & value</b><br>Do promo codes bring people who stay?</td>
</tr>
<tr>
<td width="33%" valign="top"><a href="docs/screenshots/app-versions.png"><img src="docs/screenshots/app-versions.png" alt="App versions page"></a><br><b>App versions</b><br>Who is on which version?</td>
<td width="33%" valign="top"><a href="docs/screenshots/data-quality.png"><img src="docs/screenshots/data-quality.png" alt="Data quality page"></a><br><b>Data quality</b><br>Can the numbers be trusted?</td>
<td width="33%" valign="top"><a href="docs/screenshots/kpi-catalog.png"><img src="docs/screenshots/kpi-catalog.png" alt="KPI catalog page"></a><br><b>KPI catalog</b><br>What does each KPI mean?</td>
</tr>
<tr>
<td width="33%" valign="top"><a href="docs/screenshots/explorer.png"><img src="docs/screenshots/explorer.png" alt="Explorer page"></a><br><b>Explorer</b><br>Build any chart</td>
<td width="33%" valign="top"><a href="docs/screenshots/my-board.png"><img src="docs/screenshots/my-board.png" alt="My board page"></a><br><b>My board</b><br>Your pinned charts</td>
<td width="33%" valign="top"><a href="docs/screenshots/targets.png"><img src="docs/screenshots/targets.png" alt="Targets page"></a><br><b>Targets</b><br>Goals with progress</td>
</tr>
<tr>
<td width="33%" valign="top"><a href="docs/screenshots/watch-rules.png"><img src="docs/screenshots/watch-rules.png" alt="Watch rules page"></a><br><b>Watch rules</b><br>Alerts when a KPI crosses a line</td>
</tr>
</table>

</details>

The targets, watch rules and pinned charts in the pictures are examples. How it works: [section 13](#13-web-dashboard).

## The project in short

- Region `eu-north-1` · stage `dev` (every name ends with `-dev` / `_dev`)
- All data is fake. Amounts in USD, times in UTC (the web dashboard shows them in your own time zone).
- **55 KPIs in 18 Athena views**: [sql/views/](sql/views/), with every definition and formula in [kpi_dictionary.sql](sql/views/kpi_dictionary.sql).

---

## Contents

1. [The big picture](#1-the-big-picture)
2. [One run, step by step](#2-one-run-step-by-step)
3. [Every file in this repo](#3-every-file-in-this-repo)
4. [What CDK builds in AWS](#4-what-cdk-builds-in-aws)
5. [Rules, checks and views (data, not infrastructure)](#5-rules-checks-and-views)
6. [Build everything from zero](#6-build-everything-from-zero)
7. [Everyday changes](#7-everyday-changes) · [7.1 Run the pipeline from GitHub](#71-run-the-pipeline-from-github)
8. [Power BI](#8-power-bi)
9. [Things done by hand](#9-things-done-by-hand)
10. [How the project got here (phases)](#10-how-the-project-got-here)
11. [Known limits and decisions](#11-known-limits-and-decisions)
12. [CI/CD (GitHub Actions)](#12-cicd-github-actions)
13. [Web dashboard](#13-web-dashboard)
14. [Live dashboard on AWS](#14-live-dashboard-on-aws)

---

## 1. The big picture

```
generate_acmeplus_v1_5.py
        │  daily CSV + JSON files
        ▼
s3://acmeplus-lake-oza-2026-dev/
  landing/ ──► Gatekeeper Lambda ──► bronze/        (raw, accepted)      Glue DB acmeplus_bronze_dev
                    │                quarantine/    (rejected files)
                    └─► DynamoDB dl_file_registry_dev  (every file = "pending")
                                        │
        EventBridge Scheduler 10:00 Cairo
                                        ▼
                 Step Functions  dl-pipeline-dev
                   ├─ 3 crawlers         bronze tables + partitions
                   ├─ silver (1 generic Glue job × 4 datasets)   → acmeplus_silver_dev
                   ├─ gold   (star schema, Iceberg)              → acmeplus_gold_dev
                   ├─ DQ     (19 checks, Athena)                 → acmeplus_dq_dev + e-mail
                   └─ SNS e-mail on problems or failure
                                        ▼
                 Athena views  acmeplus_kpi_dev (KPIs)  ──ODBC──►  Power BI
```

| Layer | Database | What is in it |
|---|---|---|
| Landing | — (S3 `landing/`) | Files exactly as the generator wrote them |
| Bronze | `acmeplus_bronze_dev` | Accepted raw files, partitioned by `dt` (plans, payments, users = CSV; subscription_events, usage_events = JSON) |
| Silver | `acmeplus_silver_dev` | Clean, typed, de-duplicated tables + quarantine tables for bad rows |
| Gold | `acmeplus_gold_dev` | Star schema (Iceberg): `dim_date`, `dim_user`, `dim_plan`, `dim_promo`, `fact_payment`, `fact_subscription_event`, `fact_usage_daily`, `fact_active_subscriptions_daily`, `agg_usage_app_version_daily` |
| DQ | `acmeplus_dq_dev` | Check results + flagged rows (`dq_flagged_payments`, `dq_flagged_subscription_events`) |
| KPI | `acmeplus_kpi_dev` | 18 views + 3 reference tables (VAT, partner share, business line) |
| Audit | `acmeplus_audit_dev` | Reserved for run audit tables |

**Analogy:** a restaurant. Landing is the delivery door, the gatekeeper is the person checking each box, bronze is the fridge,
silver is the prep table, gold is the plated dish, DQ is the taster, KPIs are the menu, Power BI is the dining room.

---

## 2. One run, step by step

The state machine `dl-pipeline-dev` (`cdk/assets/dl_pipeline.asl.json`):

| # | State | What happens |
|---|---|---|
| 1 | `Init` → `LoadSettings` | Reads `pipeline#settings` from `dl_etl_config_dev` (jobs, crawlers, `max_files_per_run` = 1300…) |
| 2 | `CheckHealth` → `Paused` | Circuit breaker: after 3 failed runs in a row the pipeline pauses itself |
| 3 | `ListPendingFiles` | Oldest pending files from the registry (sparse index `pending`), at most `max_files_per_run` |
| 4 | `AnyPendingFiles` | None → `NothingToDo` (end, costs nothing) |
| 5 | `AcquireLock` | Writes a LOCK item; if a run is already going → `AlreadyRunning` |
| 6 | `RecordRun` | Saves the run (`run_id` = time + execution id) in `dl_pipeline_state_dev` |
| 7 | `Crawlers` (Map) | Starts the 3 crawlers and waits: new `dt` partitions become visible |
| 8 | `Silver` (Map, per dataset) | `SilverConfig` → `WriteManifest` (list of files) → `RunSilver` (Glue) → `ClearPending` (files done) |
| 9 | `Gold` | Rebuilds / merges the star schema (retried once) |
| 10 | `DataQuality` → `ReadDQ` | Runs the 19 checks; writes results |
| 11 | `DQProblems` → `SendDQReport` | E-mail with failed checks and sample rows, only if something failed |
| 12 | `MarkDone` → `ReleaseLock` → `ResetFailures` → `Done` | Clean finish |
| ✖ | `MarkFailed` → `ReleaseLockAfterFailure` → `CountFailure` → `AlertFailure` | Any error: release the lock, count the failure, e-mail. Files stay pending, so the next run retries them |

Every AWS call retries transient errors (throttling, timeouts) 6 times with back-off.

---

## 3. Every file in this repo

```
phase14/
├─ README.md                  this file
├─ .gitignore · .dockerignore (allow-list for the dashboard image)
├─ .github/workflows/         CI/CD: pr.yml · deploy-dev.yml · dashboard.yml · run-pipeline.yml (section 12)
├─ .github/scripts/           run_pipeline.py (helper of run-pipeline.yml) + its tests
├─ cdk/                       INFRASTRUCTURE (applied by `npx cdk deploy`)
│  ├─ bin/acmeplus.ts
│  ├─ lib/stateful-stack.ts
│  ├─ lib/pipeline-stack.ts
│  ├─ lib/dashboard-stack.ts   only with -c dashboard=open (section 14)
│  ├─ test/dashboard-checks.ts · test/pipeline-run-checks.ts
│  ├─ assets/                 code + data that run INSIDE AWS
│  │  ├─ dl_pipeline.asl.json
│  │  ├─ lambda/dl_gatekeeper.py
│  │  ├─ scripts/dl_silver_generic.py · acmeplus_gold_star.py · dl_dq_engine.py
│  │  └─ reference/ref_vat_by_country/… · ref_partner_share_by_method/… · ref_business_line_by_plan/…
│  ├─ cdk.json · package.json · package-lock.json · tsconfig.json · .gitignore
├─ config/                    RULES (applied by `seed.py`)
│  ├─ dl_etl_config.json · dl_dq_checks.json · dl_dq_flag_queries.json
├─ data/bronze/plans/plans.csv   static plan list (applied by `seed.py`)
├─ sql/views/*.sql            KPI VIEWS (applied by `views.py`)
├─ generate_acmeplus_v1_5.py  fake data
├─ seed.py · views.py · step2.sh
```

### 3.1 `cdk/` — infrastructure

| File | Purpose | You edit it when… |
|---|---|---|
| `cdk.json` | Tells CDK how to start the app (`npx ts-node --prefer-ts-exts bin/acmeplus.ts`) + settings: `stage` = dev, `scheduleEnabled` = true/false | you switch the daily run on/off |
| `bin/acmeplus.ts` | **The App**: reads the stage, builds the names, creates the 2 stacks (+ the dashboard stack only with `-c dashboard=open`), tags every resource (`project`, `stage`, `managed_by`) | you add a stack or a tag |
| `lib/stateful-stack.ts` | **Stack 1, the data box** (changes rarely): `names()` helper, our L3 construct `DlTable`, S3 bucket, 6 Glue databases, reference files + 3 tables, Athena workgroup, SNS topic, 5 DynamoDB tables | you change storage, tables, Athena, alerts |
| `lib/pipeline-stack.ts` | **Stack 2, the logic box** (changes often): gatekeeper Lambda + its S3 event rule, Glue role, CSV classifier, 3 crawlers, 3 Glue jobs, state machine, 10:00 schedule, job-failure alert | you change jobs, workers, crawlers, schedule, flow |
| `lib/dashboard-stack.ts` | **Stack 3, the hosted web dashboard** (section 14): VPC without NAT, load balancer, Fargate service, read-only task role. Built only with `-c dashboard=open`; imports the lake **by name** (no link to the 2 stacks) | you change the hosted dashboard |
| `test/dashboard-checks.ts` | Checks two synth outputs: the 2 stacks unchanged by the flag, no NAT, the task reachable only from the load balancer, no fixed names, health check (run in `pr.yml`) | you change the dashboard stack |
| `assets/dl_pipeline.asl.json` | The Step Functions definition (section 2). CDK swaps prod names for `_dev` names when it deploys | you change the run steps |
| `assets/lambda/dl_gatekeeper.py` | Checks every file arriving in `landing/` (dataset, path, extension, header — rules from DynamoDB), moves it to `bronze/` or `quarantine/`, registers it as pending | you change file rules logic |
| `assets/scripts/dl_silver_generic.py` | **One** silver job for all datasets: reads the files in the manifest, casts, de-duplicates, writes silver + quarantine. **Fails loudly** if files gave 0 rows | you change cleaning logic |
| `assets/scripts/acmeplus_gold_star.py` | Builds the star schema (Iceberg): dims with stable keys, facts, daily active subscriptions, plan inference | you change the model |
| `assets/scripts/dl_dq_engine.py` | Runs every active check from `dl_dq_checks_dev` in Athena, writes results, flags bad rows, prepares the e-mail report | you change how checks run |
| `assets/reference/*/*.csv` | VAT by country, partner share by payment method, business line + merchant share by plan (made-up rates) | rates change |
| `package.json` | The tools: aws-cdk-lib, constructs, typescript 5, ts-node, aws-cdk CLI | you upgrade CDK |
| `package-lock.json` | **Written by npm**: exact versions of every package. Never edit; always commit | never |
| `tsconfig.json` | TypeScript compiler settings | rarely |
| `.gitignore` | Keeps `node_modules/` and `cdk.out/` out of Git | — |

Not in the repo (generated): `cdk/node_modules/` (by `npm ci`), `cdk/cdk.out/` (by every synth/diff/deploy).

### 3.2 `config/` + `data/` — rules (DynamoDB) and static data

Every name inside uses `{stage}`; `seed.py --stage dev` turns it into `_dev` / `-dev`.

| File | DynamoDB table | Holds |
|---|---|---|
| `config/dl_etl_config.json` | `dl_etl_config_dev` | `pipeline#settings` (bucket, job names, 3 crawlers, `max_files_per_run`, circuit breaker, lock timeout…) · `gatekeeper#<dataset>` (file rules) · `silver#<dataset>` (format, dedupe keys, partitions, columns) |
| `config/dl_dq_checks.json` | `dl_dq_checks_dev` | 19 checks (section 5) |
| `config/dl_dq_flag_queries.json` | `dl_dq_flag_queries_dev` | 3 queries that copy bad rows into the DQ flagged tables |
| `data/bronze/plans/plans.csv` | S3 `bronze/plans/` | The 6 plans (a static list, not a daily file) |

### 3.3 `sql/views/` — KPI views

18 files, one view each, created in `acmeplus_kpi_dev` by `views.py`. Definitions and formulas in **[kpi_dictionary.sql](sql/views/kpi_dictionary.sql)**.

| View | Answers |
|---|---|
| `v_payment_money` | Base view: every payment with VAT, partner, merchant and what the platform keeps |
| `kpi_revenue_monthly` | Revenue, TTV, keeps, ARPU/ARPPU/ARPT, success / refund rate, revenue at risk per month |
| `kpi_revenue_breakdown_monthly` | Same money split by business line, plan, method, partner, country |
| `kpi_margin_by_plan_method` | Keep share per plan × payment method |
| `kpi_mrr_month_end` | MRR / ARR per plan at each month end |
| `kpi_subscriptions_daily` / `kpi_subscriptions_monthly` | Acquisition funnel, churn split, base, net adds, renewals |
| `kpi_plan_changes_monthly` | Upgrades, downgrades, expansion / contraction MRR |
| `kpi_dormant_subscribers` | Active subscribers with no usage in 7 days |
| `kpi_cohort_retention` | 30 / 60-day retention per sign-up month |
| `kpi_customer_value` | Lifetime, CLV, average / median payment, users with 2+ failures |
| `kpi_payments_time` | Payments and success rate per weekday × hour |
| `kpi_engagement_daily` / `kpi_engagement_monthly` | DAU, MAU, stickiness, watch hours, engaged share |
| `kpi_app_version_daily` | App version adoption |
| `kpi_promo_performance` | Billable rate and churn per promo code |
| `kpi_data_quality` | Data-health counts shown on the Quality page |
| `kpi_dictionary` | The KPI list as a table (55 rows) |

### 3.4 Scripts (run in CloudShell, from `~/phase14`)

| File | Does | Command |
|---|---|---|
| `generate_acmeplus_v1_5.py` | Creates realistic fake daily files (plans, users, payments, subscription and usage events) with deliberate quality problems; remembers where it stopped (checkpoint) | used by `step2.sh` and `run-pipeline.yml` |
| `validate_config.py` | Checks `config/*.json` + `sql/views/*.sql` before they reach AWS (section 5.1). No AWS needed | `python3 validate_config.py` |
| `seed.py` | `config/*.json` → the 3 rule tables; `data/` → the bucket. Overwrites items with the same key (the repo is the master copy). Runs the config check first and writes nothing if it fails | `python3 seed.py --stage dev` |
| `views.py` | `sql/views/*.sql` → Athena views (retries views that depend on other views) | `python3 views.py --stage dev` |
| `step2.sh` | Generates day(s) into `landing/`, waits 60 s for the gatekeeper, starts the pipeline for a client (4th argument, default `acmeplus`), waits, prints the result | `bash step2.sh 170 175 dev` |

---

## 4. What CDK builds in AWS

**Stack `AcmePlus-dev-Stateful`** (data — would be protected in prod)

| Resource | Name | CDK level |
|---|---|---|
| S3 bucket (SSE-S3, HTTPS only, no public access, EventBridge on, `athena-results/` deleted after 7 days) | `acmeplus-lake-oza-2026-dev` | L2 |
| 6 Glue databases | `acmeplus_{bronze,silver,gold,dq,kpi,audit}_dev` | L2 |
| Reference files + 3 Glue tables | `acmeplus_kpi_dev.ref_*` | L3 `BucketDeployment` + L2 `S3Table` |
| Athena workgroup (results forced to the bucket, encrypted) | `acmeplus-dev` | L1 |
| SNS topic (+ e-mail subscription if `-c alertEmail=…`) | `acmeplus-alerts-dev` | L2 |
| 5 DynamoDB tables (on-demand, point-in-time recovery) | `dl_etl_config_dev`, `dl_dq_checks_dev`, `dl_dq_flag_queries_dev`, `dl_file_registry_dev` (TTL + `pending` index), `dl_pipeline_state_dev` | our L3 `DlTable` |

**Stack `AcmePlus-dev-Pipeline`** (logic)

| Resource | Name | CDK level |
|---|---|---|
| Gatekeeper Lambda (Python 3.12, 30 s, 128 MB, logs 2 months) + EventBridge rule on `landing/` | `acmeplus-gatekeeper-dev` | L2 |
| Glue role (least privilege via grants) | — | L2 |
| CSV header classifier | — | L1 |
| 3 crawlers: CSV (plans, payments), JSON (subscription_events, usage_events), users | `acmeplus-bronze-crawler-dev`, `acmeplus-bronze-json-crawler-dev`, `acmeplus-bronze-users-crawler-dev` | L1 |
| Silver job (Glue 6.0 Spark, 2 × G.1X, up to 8 parallel, 60 min timeout) | `dl-silver-generic-dev` | L2 |
| Gold job (Glue 5.1 Spark, 10 × G.1X, Iceberg, 40 min timeout) | `acmeplus-gold-star-dev` | L2 |
| DQ job (Python shell, 1/16 DPU) | `dl-dq-engine-dev` | L2 |
| State machine (Standard, error logs 2 months). Its failure and DQ e-mails end with an **Open the run** console link | `dl-pipeline-dev` | L2 |
| Schedule `cron(0 10 * * ? *)` Africa/Cairo (on/off from `cdk.json`) | `dl-pipeline-acmeplus-dev` | L2 |
| Rule: any of the 3 Glue jobs fails → SNS (the e-mail has an **Open the run** link to the Glue job run) | — | L2 |

CDK words: **L1** = raw CloudFormation (`Cfn…`), **L2** = smart construct with defaults and `grant…()` helpers,
**L3** = several resources in one reusable piece. Lessons: `Acme_Plus_CDK_Lessons.pptx`.

---

## 5. Rules, checks and views

These live as **data**, not infrastructure: change the file, re-run the script, no deploy.

**The 19 data-quality checks** (`config/dl_dq_checks.json`)

| Severity | Checks |
|---|---|
| CRITICAL (11) | duplicate_event_id · duplicate_payment_id · gold_behind_silver · payment_required_null · payment_status_invalid · ref_gap_business_line · ref_gap_partner · ref_gap_vat · refund_of_failed_payment · silver_days_missing_subscriptions · silver_days_missing_usage |
| WARNING (8) | late_usage_share · payment_fee_rate · payment_unknown_plan · payment_unknown_user · payments_volume_drop · plan_inferred_high · status_wrong_case · subscription_unknown_plan |

Dimensions covered: uniqueness, completeness, validity, consistency, accuracy, timeliness.
Expected FAILs on fake data: `refund_of_failed_payment` (a generator bug kept visible) and `payment_unknown_plan`.

### 5.1 Config check

`validate_config.py` checks the rule files **before** they reach AWS: run `python3 validate_config.py` after every edit
in `config/` or `sql/views/`. Exit 0 = all good; exit 1 = a list of problems (file, item, what is wrong). No AWS needed.

| Checks | Rule |
|---|---|
| Format | every `config/*.json` is valid JSON and a list of objects |
| Keys | required keys per file; no duplicate `client` + `config_key` / `check_id` / `flag_id` |
| Values | `is_active` is `true`/`false` (not text); `severity` is `CRITICAL` or `WARNING` |
| Gatekeeper | each `gatekeeper#<dataset>` row has `dataset`, `extension`, `format` and a non-empty `required_columns` |
| Settings | every dataset in `pipeline#settings` has a `gatekeeper#` and a `silver#` row, and the reverse; `max_files_per_run`, `lock_timeout_minutes`, `max_consecutive_failures` are whole numbers above 0 |
| SQL | every query and view is read-only: no DROP / DELETE / INSERT / UPDATE / ALTER / TRUNCATE / MERGE (views may use `CREATE OR REPLACE VIEW`) |
| Names | databases and tables use `{stage}`, never a fixed `_dev` / `_prod` name; flag `key_columns` are inside `all_columns` |
| Secrets | no 12-digit AWS account IDs and no `hooks.slack.com` in `config/` or `sql/` |

The rules work for any client. `seed.py` and both GitHub workflows run it first.
To test a change without touching the real files: `python3 validate_config.py --config-dir <copy>/config --sql-dir <copy>/views`.

---

## 6. Build everything from zero

Needs: an AWS account, CloudShell (or Node 20+ and Python 3 with boto3), this folder uploaded as `~/phase14`.

```bash
cd ~/phase14/cdk && npm ci                                         # 1 exact tools
npx cdk bootstrap                                                  # 2 once per account + region
npx cdk deploy --all --require-approval never -c alertEmail=you@example.com   # 3 both stacks (~5–8 min)
cd ~/phase14 && python3 seed.py --stage dev                        # 4 rules + plans
bash step2.sh 1 30 dev                                             # 5 30 days of data + first run
python3 views.py --stage dev                                       # 6 KPI views (after gold exists)
```
Then: click **Confirm** in the SNS e-mail · set up Power BI (section 8).
If more files are pending than `max_files_per_run`, start the pipeline again (or wait for 10:00).

Delete everything: `cd ~/phase14/cdk && npx cdk destroy --all` (bucket and data are deleted too).

---

## 7. Everyday changes

| I want to… | Edit | Then run | Deploy? |
|---|---|---|:-:|
| Add days of data (from GitHub, no CloudShell) | — | `gh workflow run run-pipeline.yml -f generate_days=30` | ❌ |
| Process what is pending now (from GitHub) | — | `gh workflow run run-pipeline.yml` | ❌ |
| Add days of data (CloudShell) | — | `bash step2.sh 170 175 dev` | ❌ |
| Stop / start the daily run | `cdk/cdk.json` → `scheduleEnabled` | `npx cdk deploy AcmePlus-dev-Pipeline` | ✅ |
| Change the run time | `lib/pipeline-stack.ts` (cron) | same | ✅ |
| Change workers, Glue version, Lambda, crawlers | `lib/pipeline-stack.ts` | `npx cdk diff` → `npx cdk deploy AcmePlus-dev-Pipeline` | ✅ |
| Change silver / gold / DQ / gatekeeper logic | `cdk/assets/…` | same | ✅ |
| Change the run steps | `cdk/assets/dl_pipeline.asl.json` | same | ✅ |
| Change storage, tables, Athena, SNS | `lib/stateful-stack.ts` | `npx cdk deploy AcmePlus-dev-Stateful` (read the diff: data!) | ✅ |
| Change VAT / partner / business-line rates | `cdk/assets/reference/…csv` | `npx cdk deploy AcmePlus-dev-Stateful` | ✅ |
| Change a setting or a DQ check | `config/*.json` | `python3 seed.py --stage dev` | ❌ |
| Change or add a KPI | `sql/views/*.sql` (+ `kpi_dictionary.sql`) | `python3 views.py --stage dev` → refresh Power BI | ❌ |

Always: **edit → `npx cdk diff` → read it → deploy one stack.** Edit the repo, not the AWS console, so the repo stays the truth.

### 7.1 Run the pipeline from GitHub

`run-pipeline.yml` does what `step2.sh` does, without CloudShell. It starts by hand only:

```
gh workflow run run-pipeline.yml                         # process the files that are pending now
gh workflow run run-pipeline.yml -f generate_days=30     # 30 new days of fake data (after the checkpoint day), then process them
gh workflow run run-pipeline.yml -f generate_days=5 -f first_day=200   # choose the first day (must be after the checkpoint day)
gh workflow run run-pipeline.yml -f client=<client>      # run the pipeline for another client (no data generation)
```

| Input | Default | Rule |
|---|---|---|
| `generate_days` | `0` (no new data) | 0 to 90; more than 0 only for `acmeplus` (the generator makes Acme Plus data only) |
| `first_day` | checkpoint day + 1 | must be after the checkpoint day: days up to it were already loaded, so they are refused |
| `client` | `acmeplus` | lowercase letters, digits and `-`, at most 30 characters |

Steps: check the inputs → log in as `acmeplus-github-run-dev` → (generate the days into `landing/`, wait 60 s) → start
`dl-pipeline-dev` with `{"client":"<client>"}` → check every 60 s → job summary: days loaded, run name, status, how the
run ended, duration. Only one run of this workflow at a time (the next one waits).

| The run ended | Job |
|---|---|
| full run (crawlers, silver, gold, data quality) | ✅ |
| nothing to do (fewer pending files than `min_pending_files`) | ✅ with "files may still be pending" |
| lock held by another run: the output can't tell this apart from a full run whose expired lock was taken over, and the summary says so | ✅ with "files may still be pending" |
| **paused** by the circuit breaker (3 failed runs in a row) | ❌ "pipeline paused after repeated failures — reset the HEALTH counter (README)": see below |
| failed at the start because the client has no settings | ❌ "no config for client <x> — add it to config/ and run seed.py first" |
| failed, timed out, aborted | ❌ with the error |

**Reset the HEALTH counter** (after a pause, once the cause is fixed). The circuit breaker counts failed runs in a row in
the `HEALTH` item; delete it and the next run starts normally. In CloudShell:

```
aws dynamodb delete-item --table-name dl_pipeline_state_dev --key '{"pipeline":{"S":"acmeplus"},"run_id":{"S":"HEALTH"}}'
```

**The generator's checkpoint** is kept in `s3://acmeplus-lake-oza-2026-dev/pipeline/generator/state.pkl`. `step2.sh` in
CloudShell reads its **local** copy (`~/.acmeplus_checkpoint/`) first. After using the GitHub workflow that copy is out of
date, so delete it before the next `step2.sh` (it then takes the S3 copy):

```
rm -rf ~/.acmeplus_checkpoint
```

---

## 8. Power BI

The report is the PBIP folder `AcmePlus_KPI_dev/` (kept next to this repo). It imports the `acmeplus_kpi_dev` views over ODBC.

| Page | Question |
|---|---|
| Overview | KPI overview + live findings |
| Revenue | Where does each USD go? (money chain) |
| Mix | Who pays, and how? |
| Growth | Is the base growing? |
| Churn | Why do subscribers leave? |
| MRR | Where does recurring revenue sit? |
| Usage | Do subscribers use the app? |
| Payments | When and why do payments fail? |
| Quality | Can we trust the numbers? |
| KPIs | The 55-KPI dictionary |

Setup: Amazon Athena ODBC driver (64-bit) → DSN **`AcmePlusAthena`** (region `eu-north-1`, catalog `AwsDataCatalog`,
database `acmeplus_kpi_dev`, workgroup `acmeplus-dev`, IAM credentials of the Power BI user) → open `AcmePlus_KPI.pbip` → **Refresh**.
Every sentence on the pages is computed by DAX (`Notes` table), so nothing goes stale. Measures only SUM / DIVIDE; the logic stays in SQL.

---

## 9. Things done by hand

| Item | Why it is not in code |
|---|---|
| `npx cdk bootstrap` | Once per account + region |
| SNS **Confirm** click | AWS requires a human |
| Alert e-mail | Passed as `-c alertEmail=…` on the Stateful deploy |
| Power BI IAM user + read policy (Athena workgroup, Glue catalog, dev bucket) | Created in the IAM console; access keys never go in Git |
| ODBC DSN `AcmePlusAthena` + driver | Windows setup on the PC |

---

## 10. How the project got here

| Phase | What was built |
|---|---|
| 0 | Setup: a safe, private bucket and account for the lake |
| 1 | ~1 GB of fake raw data landed in bronze (generator) |
| 2 | Crawlers make tables, Athena reads them |
| 3 | Notebook exploration: every problem measured → 12 silver cleaning rules |
| 4 | Silver payments with a visual Glue job + quarantine exit |
| 5 | Silver events with PySpark script jobs + job bookmarks |
| 6 | Data quality (DQDL): same rules before and after cleaning, row reconciliation |
| 7 | Gold star schema in Iceberg (dims with Unknown members, facts, MERGE current table, audit) |
| 7c | KPI layer: 55 KPIs in 18 Athena views (see [sql/views/](sql/views/)) |
| 8 | Automated: file lands → gatekeeper Lambda → Glue workflow → gold; e-mail alerts; landing zone |
| 9 | Fast + cheap: incremental gold with guards, stable keys, daily users, auto scaling |
| 10 | Locked down: encrypted results, HTTPS only, least-privilege role |
| 11 | In use: 10-page Power BI dashboard, built from code |
| 12 | Proven + cheap: a whole month in one run, 0 rejected |
| 13 | **Config-driven**: 5 DynamoDB tables, gatekeeper v2, 1 generic silver job, DQ engine, Step Functions with lock, saga, circuit breaker, retries; parallel run proved old = new |
| 14 | **CDK**: the whole lake as code (2 stacks), deployed as a fresh `dev` copy; 4 hidden bugs found and fixed (256 KB payload limit, new crawler without history, CSV classifier reading JSON, batch order); silent data loss made impossible (silver fails on 0 rows + 2 completeness checks); repo made independent of prod (`seed.py`, `views.py`) |
| next | 14.6 GitHub + GitHub Actions (OIDC, PR → diff, main → deploy) · Orca Plus (second client on the same code) |

Decks: Progress Reviews 1–3, `Acme_Plus_CDK_Lessons.pptx`; map of files: `Acme Plus · project files map.docx`.

---

## 11. Known limits and decisions

| Topic | Decision |
|---|---|
| Physical names | Fixed names (`-dev`) on purpose, so scripts and Power BI can find them; changing a name replaces the resource |
| Removal policy | Dev can be destroyed (bucket auto-emptied, tables deleted). Prod would RETAIN + deletion protection |
| Batch size | `max_files_per_run` keeps the Step Functions payload under 256 KB; extra files wait for the next run |
| Crawlers | CSV and JSON folders crawled separately (a CSV classifier on JSON creates junk tables) |
| Zero rows | Silver fails if listed files give 0 rows; 2 DQ checks catch missing days |
| Refunds of failed payments | A known generator bug; the check stays CRITICAL and visible |
| Prod | Built by hand in phases 0–13 and kept as is; dev is the future lake |

**Never edit:** `cdk/node_modules/`, `cdk/cdk.out/`, `cdk/package-lock.json`.

---

## 12. CI/CD (GitHub Actions)

This is a public copy of the project (GitHub Actions is off here; `123456789012` stands in for the AWS account ID). In the working repo, the workflows in `.github/workflows/` build, deploy and
run **dev only**. They log in to AWS with **OIDC**: no AWS keys exist in GitHub or in this repo.

| When | Workflow | What it does | Deploys? |
|---|---|---|:-:|
| Pull request to `main` | `pr.yml` | Python syntax check (all `.py`) → **config check** (`validate_config.py`) → **dashboard tests** (`pytest dashboard/tests`, demo data, no AWS) → run-pipeline helper tests → **workflow lint** (actionlint) → `npm ci` → `cdk synth` → `cdk diff` against the live dev stacks → posts the diff as a PR comment · **synth with dashboard** (the hosted dashboard stack, checked, never deployed) · job `image`: builds + starts the dashboard container when its files change | ❌ |
| Push / merge to `main`, or **Run workflow** by hand | `deploy-dev.yml` | **config check** (`validate_config.py`) → `npm ci` → `cdk deploy --all --require-approval never` to **dev** (GitHub environment `dev`, one deploy at a time) | ✅ dev |
| By hand (`action=open` / `close`), and every day 18:00 UTC (close) | `dashboard.yml` | opens or closes **only** the hosted dashboard stack `AcmePlus-dev-Dashboard` (section 14) | ✅ dashboard only |
| By hand: `gh workflow run run-pipeline.yml` (`-f generate_days=30`) | `run-pipeline.yml` | optionally generates fake days into `landing/`, then runs `dl-pipeline-dev` and waits for the result (section 7.1). Own role `acmeplus-github-run-dev` | ❌ (runs the pipeline) |

`pr.yml` and `deploy-dev.yml` stop **before** synth / deploy if the config check fails (section 5.1).

**Everyday flow:** branch → edit → push → open a PR → **read the diff comment** → merge → `deploy-dev.yml` deploys.
A diff that shows `[-]` (delete) or "replace" on a Stateful resource means data can be lost: stop and check first.

**Settings** (GitHub → Settings → Secrets and variables → Actions → *Variables*; nothing here is a secret):

| Variable | Value | Used for |
|---|---|---|
| `AWS_ROLE_ARN` | `arn:aws:iam::123456789012:role/acmeplus-github-deploy-dev` | the role the workflows assume |
| `AWS_REGION` | `eu-north-1` | AWS region |
| `ALERT_EMAIL` | the alert address | always passed as `-c alertEmail=…`. Without it the SNS e-mail subscription is removed, so `deploy-dev.yml` stops if it is empty |
| `DASHBOARD_ALLOWED_CIDRS` | your public IP, e.g. `203.0.113.10/32` (comma-separated for more) | who may open the hosted dashboard (section 14) |
| `DASHBOARD_KEEP_OPEN` | `true` / unset | `true` skips the daily 18:00 UTC auto-close of the hosted dashboard |
| `DASHBOARD_HTTPS` | unset / `false` | `false` = the hosted dashboard without CloudFront (plain http to the load balancer, first version) |

**The OIDC role** `acmeplus-github-deploy-dev`, created by hand, see [docs/oidc-setup.md](docs/oidc-setup.md):
- Trusted only for this repo: branch `main`, pull requests, environment `dev`, in both GitHub subject formats.
- It may **only** assume the CDK bootstrap roles `cdk-hnb659fds-*`. CDK and CloudFormation do the actual work through those roles.
- GitHub environment `dev` accepts deployments from the `main` branch only.

**The run role** `acmeplus-github-run-dev`, made by CDK (`cdk/lib/pipeline-stack.ts`, part D), used only by `run-pipeline.yml`:
- Trusted only from the GitHub environment `dev` (both subject formats, `githubRunSubjects` in `cdk/cdk.json`), through the
  same OIDC provider (imported, not created).
- Exactly 4 permissions: start `dl-pipeline-dev`, read its runs, put files into `landing/`, read + write the generator
  checkpoint `pipeline/generator/*`. It cannot deploy or touch anything else. Checked on every PR (`test/pipeline-run-checks.ts`).
- Its ARN is not a variable: the workflow takes `AWS_ROLE_ARN` and swaps the role name.

**Rollback:** revert the bad commit on `main` (`git revert <sha>` → PR → merge, or **Revert** on the merged PR in GitHub).
The revert is deployed like any other change. Data that a deploy deleted (a table, a bucket) does **not** come back, so read the PR diff.

**Prod is not deployed by CI.** The workflows only use stage `dev` (`cdk/cdk.json`). Prod stays as built in phases 0–13.

**Manual deploys** (section 6/7) still work, but `main` is the truth: commit the change too, or the next CI deploy will undo it.
Always pass `-c alertEmail=…` by hand as well.

**Turn CI off:** GitHub → Actions → disable a workflow, or delete the role (`docs/oidc-setup.md`, section 2).

---

## 13. Web dashboard

A reactive web dashboard in `dashboard/` (Streamlit + DuckDB + Plotly) with every KPI of the Power BI report,
richer charts and many more filters. It runs **on your PC**; nothing is deployed and nothing under `config/` changes.
An optional copy on AWS that you open and close on demand is described in section 14.

**How it works.** The button **Refresh data from Athena** (or `dashboard\.venv\Scripts\python.exe dashboard\sync.py`) is the
**only** part that talks to AWS: it runs read-only `SELECT`s in the workgroup `acmeplus-dev` on `acmeplus_kpi_dev`,
`acmeplus_gold_dev` and `acmeplus_dq_dev`, and saves small Parquet files plus a `manifest.json` (rows, refreshed at,
bytes scanned) in `dashboard/data/acmeplus/` (not in Git). Every click after that is answered by **DuckDB** on those files,
on your PC, instantly and for free. With no AWS profile or no synced data, the dashboard shows **DEMO DATA**: a small
synthetic dataset with exactly the same columns (labelled DEMO DATA on every page).

**Smart refresh.** Before asking Athena anything, the button first checks **"anything new?"** in about a second, without
Athena: one `glue:GetTables` per database (each Iceberg table's current metadata file, each view's change time) and one
S3 listing per plain folder (`silver/usage_events`, the quarantine and reference folders). Each dataset remembers what it
was built from (its tables, views and SQL) in `manifest.json`.

| The check finds | What happens |
|---|---|
| nothing new | no Athena, nothing copied, no 30-minute wait: *"Already up to date — latest data 10 Jan 2027, last pipeline change 30 Nov 16:47 (your time, Africa/Cairo) · checked in 0.8 s"* |
| some tables / views / queries changed | Athena runs **only** for the datasets that read them; the new files replace the old ones together at the end; the others are kept |
| a dataset failed last time, or its file is missing | that dataset is refreshed again |
| the check itself fails (permission, network) | a **full** refresh, as before, and the message says why |

From the command line: `dashboard\.venv\Scripts\python.exe dashboard\sync.py` (smart) · `… sync.py --full` (everything,
skips the check) · `… sync.py --only usage_daily` (just those datasets).

**The refresh runs in the background** (since v1.3.6). The button only starts it: one job for the whole dashboard,
owned by no browser tab. You can **reload, change page or close the tab**: it keeps going. While it runs, every viewer
sees *"Refreshing… 12 of 30 (40%)"* (the box updates itself every 5 s) and the button waits. At the end the new files
replace the old ones together and everyone sees *"Refreshed 12 of 30 datasets · 17:52 (your time, …)"*; if it fails,
the old data stays and the reason is shown. A refresh with **no progress for 20 minutes** is marked failed and the
button works again (`DASHBOARD_REFRESH_STALL`, in seconds); if it finishes later anyway, it throws its files away.

**Theme: Light / Dark / System** (sidebar switch, since v1.3.6). The choice is in the link (`?theme=light` or
`?theme=dark`, next to Streamlit's own `embed_options=light_theme`, which draws the page in that theme from the first
moment), so **a reload, another page, a saved view and a shared link keep it**. No `?theme=` = System: your browser /
Windows setting. Changing the switch reloads the page once (filters stay: they are in the link). Use this switch rather
than Streamlit's own ⋮ → Settings → Theme: that one remembers the choice **per page** (Light on Revenue, but the
system theme again on Overview or after a reload elsewhere). **On AWS:** after a close + open the dashboard gets a new
link, so the choice resets unless the link you open includes `?theme=`.

**Times** (refreshed, last DQ run, next refresh possible, last pipeline change) are shown in **your browser's time zone**,
for example `15:36 (your time, Africa/Cairo)`, or in UTC with `(UTC)` when the browser doesn't say. `manifest.json`, the
logs and the data stay in UTC; the Payments chart "Time of day (UTC)" groups payments by UTC hour.

| Piece | What it is |
|---|---|
| `dashboard/app.py` | The app: sidebar with the page menu and **Data source** (DEMO/LIVE, freshness, Refresh) |
| `dashboard/views/` | One file per page (list below). Not called `pages/`: with that name Streamlit opens a shared link on a fresh server in its old automatic mode |
| `dashboard/lib/` | `schema` (the dataset contract) · `config` (semantic.yaml) · `sql` (safe SQL) · `data` (DuckDB) · `filters` (the one filter store) · `filterbar` (the top filter bar) · `page` (page header) · `context` · `kpis` · `charts` · `blocks` · `theme` · v1.3 tools: `catalog` (the charts that can be pinned) · `board` · `segments` · `targets` · `whatif` · `watch` · `kpi_units` (KPI units for Targets and Watch rules) · `state_store` (their JSON files; S3 in the AWS copy) · `hosting` (AWS-copy switches) · `localtime` (times in the viewer's time zone) · `refresher` (the one background refresh) · `themeswitch` (Light / Dark / System in the link) |
| `dashboard/state/` | Your board, targets and watch rules as JSON files (created on first use, **not in Git**) |
| `.streamlit/config.toml` | Streamlit settings: hides the Deploy button, accent colour (used when you start from the repo folder) |
| `dashboard/queries/*.sql` | The Athena SELECTs of the sync (same logic as `sql/views`, with the extra columns needed for filtering) |
| `dashboard/sync.py` | Athena → Parquet (read-only, progress + total bytes scanned) |
| `dashboard/demo_data.py` | The synthetic DEMO DATA generator |
| `dashboard/Dockerfile` · `dashboard/hosting/entrypoint.py` | The container of the AWS copy (section 14): Python 3.14, non-root, start-up sync with a time limit, then Streamlit |
| `dashboard/docs/hosting_plan.md` | The design of the AWS copy (files, resources, IAM, rules, risks, cost) |
| `dashboard/semantic.yaml` | Optional labels, formats (currency / percent / int), default aggregation, dimension vs measure, filter **group**, client names |
| `dashboard/tests/` | Tests (filters, SQL injection rejected, semantic.yaml, demo = live schema, every page renders, v1.3 tools, no AWS, old links) |
| `dashboard/docs/v1_3_plan.md` | The design of the v1.3 tools (formats, keys, edge cases, tests) |

**One-time setup** (PowerShell, in the repo folder):

```powershell
py -m venv dashboard\.venv
dashboard\.venv\Scripts\python.exe -m pip install -r dashboard\requirements.txt
```

For live data you also need an **AWS profile** on your PC, by default named `acmeplus-readonly` (another name: set the
environment variable `ACMEPLUS_AWS_PROFILE`). Create it yourself, e.g. in `%USERPROFILE%\.aws\credentials`; never put keys in this repo.
Its IAM user or role should only be able to: run queries in the Athena workgroup `acmeplus-dev`; read the Glue catalog
of `acmeplus_kpi_dev`, `acmeplus_gold_dev`, `acmeplus_dq_dev` (and `acmeplus_silver_dev`, because some KPI views read
it); read the lake bucket's `gold/`, `dq/` and reference data; and read/write `athena-results/` (Athena saves every result
there with your own credentials). Nothing else: no write to the data, no DynamoDB, no Glue jobs.

**Run it** (inside the venv, from the repo folder):

```powershell
dashboard\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

The browser opens at `http://localhost:8501`. Without a profile you see DEMO DATA. To force demo data even when live data
exists: `$env:DASHBOARD_DEMO = "1"` before the command (or the toggle in the sidebar under **Data source**).
To load live data: sidebar → **Data source** → **Refresh data from Athena** (shows each dataset and the bytes scanned).
Refresh once, then only when the pipeline has loaded new data (daily at 10:00 Cairo); filters never call AWS.
A second client with the same pipeline (e.g. Orca Plus): `$env:DASHBOARD_CLIENT = "orcaplus"` — every name follows from it.
Tests: `dashboard\.venv\Scripts\python.exe -m pytest dashboard/tests` (they also run in `pr.yml`).

**Filter bar** (top of every page, mirrored in the URL so a link reproduces the view):

| Row | What is in it |
|---|---|
| 1 | **Date range** (default **All**: the whole history; also last 7/30/90 days, month/quarter/year to date, custom) · **Granularity** (day/week/month/quarter) · **Compare** (previous period / same period last year: arrows on KPI cards, dotted line on charts) · **Chart options** (anomaly markers, hide partial periods) · **Saved views** (`dashboard/saved_views.json`, not in Git; another file with `DASHBOARD_SAVED_VIEWS`) · **Reset all** |
| 2 | One button per **group**, with the number of active filters, e.g. "Payment (2)": **Customer** (country, plan, billing cycle, business line, from/to plan) · **Payment** (method, partner type, payment status, first payment status, currency) · **Product & usage** (event type, device / platform, app version, monthly watch hours) · **Marketing** (promo code, channel, cancel reason) · **Data quality** (exclude rows flagged by the DQ checks, exclude unknown / inferred plans, include test users) · **Numbers** (hour, cohort period). Inside each: search, **Select all** / **Clear**, **Include only** / **Exclude**. The groups come from `group:` in `semantic.yaml` |
| 3 | The active filters as chips (✕ removes only that one) and a line such as "Range 05 Apr 2026 → 30 Nov 2026 · week · vs previous period · 2 filters · data until 30 Nov 2026 · LIVE" |

A filter the current page's data cannot use is **greyed out** with a tooltip (it stays set for the other pages); a chart
whose data ignores an active filter shows a small ⓘ. **Cross-filtering**: click a bar → every page filters on it (it
appears as a chip). There is **one** filter store (`st.session_state["fs"]`): the widgets are filled from it, the URL is
a copy of it, and **Reset all** puts it, the widgets and the URL back to the defaults. A period that the data only
partly covers (data starting mid-week, or a day where not every dataset has rows yet) is drawn dotted / lighter
instead of looking like a dip; **Chart options → Hide partial periods** leaves such periods out.

**Pages**

| Page | Shows |
|---|---|
| Overview | A one-sentence insight; 12 KPI cards with coloured delta + sparkline + the KPI catalog definition in "?" (MRR, revenue, net revenue, active, new, churned, net adds, churn rate, ARPU, payment success, DAU, DAU/MAU); tabs Trends (with "Split by") · What changed (green / red movers) · Rankings |
| Revenue | Tabs Trend (MRR with "Split by", MRR by plan, daily revenue calendar) · Breakdown (any dimension, revenue-mix treemap) · Money chain (end user price → VAT → partner → merchant → net waterfall, keep share plan × method) · Check (against `kpi_revenue_monthly`) |
| Subscribers | Tabs Growth (active base, new vs churned, net adds) · Churn (by reason, instant churn) · Acquisition & plan moves (funnel, channels, plan-change Sankey) |
| Retention | Tabs Cohorts (heatmap, % or counts) · Curves · 30 / 60 days |
| Engagement | Tabs Active users (DAU / WAU / MAU, stickiness, engaged share, watch hours) · Usage (distribution, weekday × week calendar) · Dormant |
| Payments | Tabs Volume (status, refunds, daily calendar) · Success & failure (by method / country / currency…, with "Split by") · Timing (weekday × hour) |
| Promotions & value | Promo billable rate and later churn, ARPU / ARPPU / ARPT, CLV, lifetime, payment size |
| App versions | Adoption over time, users per version, version × device |
| Data quality | Tabs Latest run · Trend (failures per dimension, one check over time, check × day grid) · Flagged rows · Data health |
| KPI catalog | The 55 KPIs of `kpi_dictionary` with search and a link to the page that charts each one |
| Explorer | Any measure × aggregation × up to 2 dimensions × 10 chart types (incl. table and pivot), top N, sort, CSV / Excel |
| My board · Targets · Watch rules | The **Tools** section of the sidebar (v1.3, see below) |

**After a `git pull` (v1.3.2).** Stop the dashboard (Ctrl+C) and start it again. If it keeps running, it now
notices changed files under `dashboard/` on the next click, loads the new code and shows "The dashboard code
was updated". (Before v1.3.2 a running dashboard kept the old `lib/` code in memory, so new pages could crash.)

**Tools (v1.3, updated in v1.3.1).** Everything below is saved in `dashboard/state/` on the PC that runs the dashboard (one JSON file per
tool, not in Git). A damaged file is renamed to `<name>.json.broken-<time>`, the page shows a warning and the tool
starts empty; nothing crashes. Saving is safe for several people using **one** running dashboard at the same time
(one lock + atomic file replace). Two separate `streamlit run` processes on the same folder are not locked against
each other: the last save wins (a file is never half-written).

- **My board** (sidebar → Tools → My board · `state/board.json`). Every trend chart (about 20, on Overview, Revenue,
  Subscribers, Engagement, Payments, Promotions, App versions) and every Explorer chart has a **📌 Pin** button. A pin
  either **follows the global filters** (default) or **freezes** the filters you had when you pinned it. On the board:
  rename, move up / down, remove, open on its page. A pin whose chart or column no longer exists shows a small
  "no longer available" card. One-off visuals (Sankey, waterfall, calendars, heatmaps, treemap) cannot be pinned:
  rebuild them in the Explorer and pin that. Nothing on the board changes the global filters.
- **Segment A vs B** (toggle **Compare segments** on Overview, Revenue, Subscribers, Payments · not saved). Two filter
  sets, A and B, that start as a copy of the global filters and can be renamed. Same dates and granularity as the
  filter bar; only the dimension filters differ. Shows a table (A, B, A − B, % vs B) and the page's main chart side by
  side. Segment filters are **not in the link** (URL): a shared link opens without segments.
- **Targets** (Tools → Targets · `state/targets.json`). A target = a **name** (unique) + a KPI + a value + its **own
  From / To dates** (default: this month) + a direction (lower is better only for Churned and Churn rate). Several
  targets may use the same KPI. The date range of the filter bar does **not** change a target; the other filters
  (customer, payment…) do. How *Actual* is computed depends on the KPI (a grey line on the page says it): sums
  (revenue, new subscribers, churned…) = the total between the dates; levels (active subscriptions, MRR) = the value on
  the last day with data; rates (churn rate, success rate, ARPU…) = the rate over the whole range. Progress: "82% of
  target" (above 999%: "×12.5 target") or, when lower is better, "20% under / over target". A target whose To date is
  after the latest data is "In progress · 12 of 31 days elapsed". Percent values are typed as % (5 = 5%). Old v1.3
  targets are converted once (named after the KPI, dates = this month) with a warning.
- **What-if** (Revenue → What-if tab · not saved). Sliders for price, churn, new subscribers and horizon. It starts
  from the last complete month: subscribers[t+1] = subscribers[t] × (1 − churn) + new, MRR = subscribers × ARPU ×
  (1 + price change). All sliders at 0 = the baseline. Labelled "Scenario — not real data".
- **Watch rules** (Tools → Watch rules · `state/watch_rules.json`). A KPI + `<` `<=` `>` `>=` + a threshold
  (`<` = alert when the value is **below**, `>` = **above**; percent typed as %), checked on the **Latest week / month…**
  (the granularity of the filter bar) or the **Whole selected range**, with the current filters. The page and the
  Overview say which dates were checked, e.g. "Latest week (5–11 Jan 2027)". Overview lists "Watch: N triggered" and
  puts a 🔔 under the KPI card. A KPI without a value shows "n/a" and never triggers. Each rule has Edit and Delete.

Main charts have a **Split by** selector (stacked areas, one line per value for ratios, or small multiples), area fill,
the last value labelled, max / min marked and the comparison period as a dotted grey line. Colours: accent blue
`#1F5FBF`, green / red only for better / worse, greys for neutral things; categories use a 5-colour set checked for
colour-blind separation in light and dark. Numbers read as $750k · 250k · 4.2%.

Not possible with this data (said on the page): usage by **hour** (hours exist only in silver, which the dashboard does
not read); country / device filters on MRR and the active base (that table only knows the plan).

---

## 14. Live dashboard on AWS

The same web dashboard can also run **on AWS**, so it opens from a browser without your PC. It is a 3rd CDK stack,
`AcmePlus-dev-Dashboard`, that exists **only while it is open**. Closed means the whole stack is deleted: nothing runs,
nothing costs money. The design and the rules are in [dashboard/docs/hosting_plan.md](dashboard/docs/hosting_plan.md).
The local dashboard (section 13) is **not** changed by any of this.

**What it is:** **HTTPS** through CloudFront (`https://d….cloudfront.net`, AWS's own certificate: no domain needed) →
a load balancer that answers **only CloudFront** (and only with a secret header that changes on every open) → one
Fargate container (1 vCPU / 2 GB) with Streamlit, built from `dashboard/Dockerfile`, in a small VPC without NAT. At start-up the container
loads the live data from Athena once (like **Refresh data from Athena**, about 5 min, time limit 15 min) with its own
read-only AWS role; then every click is answered from that copy, as on your PC.

**One-time setup:** tell GitHub which IP may open the page (your public IP, e.g. from https://checkip.amazonaws.com):

```powershell
gh variable set DASHBOARD_ALLOWED_CIDRS --body "<your ip>/32"
```

Several addresses: comma-separated (`203.0.113.10/32,198.51.100.7/32`). `0.0.0.0/0` is refused here. Your IP changed (home,
office, mobile)? Set the variable again and open again: the open updates the allowed IP.

**Open / close** (GitHub → Actions → **dashboard** → Run workflow, or with `gh`):

```powershell
gh workflow run dashboard.yml -f action=open -f access=ip
```
```powershell
gh workflow run dashboard.yml -f action=close
```

Opening takes about **15–20 min** (build the image, create the network, load balancer and CloudFront, load the data).
The link (`https://d….cloudfront.net`, new on every open) is printed in big letters on the run's summary page and in
the step log; `http://` redirects to `https://`. Old `http://…elb.amazonaws.com` links no longer answer. Every page
shows **DEMO DATA** with a red banner "LIVE DATA NOT LOADED — showing demo data" if the start-up load failed, and an
orange banner naming the table **and the reason** if only some tables failed (also in the log, CloudWatch).
Closing takes about **10–20 min**: the close waits until the CloudFront distribution is really deleted, then checks it.

| Access | Who can open the page | Refresh button |
|---|---|---|
| `ip` (default, use this) | only the CIDRs in `DASHBOARD_ALLOWED_CIDRS` (a CloudFront Function checks your IP; others get 403) | shown |
| `public` | **anyone with the link, no login** (revenue, churn… are visible) | shown |

**Refresh data from Athena** in the AWS copy refreshes the data **for everyone**: all viewers share one container and
one copy of the data. It runs in the background (section 13): reloading or closing the page doesn't stop it, and every
viewer sees its progress. So only **one refresh runs at a time**, and
after a real refresh (or the start-up load when it opens) the button waits **30 minutes** before it can be used again
(it shows the time). A press that finds **nothing new** (smart refresh, section 13) costs nothing and starts no wait.
A full refresh scans about 0.8 GB in Athena (≈ $0.004); a smart one only what changed. The data lasts until the
dashboard is closed; the next open loads fresh data anyway. On your PC the button works as before (no waiting time).

**Plain http instead of CloudFront** (e.g. if CloudFront is not available on the account): set
`gh variable set DASHBOARD_HTTPS --body false` and open again. The load balancer then answers the allowed IPs directly
over `http://…elb.amazonaws.com`, as in the first version (traffic not encrypted). Delete the variable to go back to HTTPS.

**What the AWS copy may read:** exactly the folders its views use, listed in `dashboard/hosting/lake_sources.json`
(generated read-only from the Glue catalog). After adding or changing a view, regenerate it:
`dashboard\.venv\Scripts\python.exe dashboard\hosting\lake_sources.py` (the PR tests fail if it is out of date).

**Auto-close:** every day at **18:00 UTC** (20:00 Cairo in winter, 21:00 in summer: GitHub's clock is UTC only).
To keep it open for a while: `gh variable set DASHBOARD_KEEP_OPEN --body true` (and `--body false` to switch the
auto-close back on).

**Cost** (eu-north-1, rough): about **$0.09 per hour** while open (Fargate ≈ $0.05, load balancer ≈ $0.025, public
IPs ≈ $0.015; CloudFront ≈ $0: a dashboard's traffic stays inside CloudFront's always-free monthly allowance; one start-up load scans ≈ 0.9 GB in Athena ≈ $0.005), so **≈ $3–5 for 2 days**, ≈ $1 for a working day
with the auto-close. **Closed: $0**, except a few cents a month for old image versions kept in the CDK bootstrap image
repository.

**Where your saved things live:**

| | On your PC | In the AWS copy |
|---|---|---|
| Board, targets, watch rules | `dashboard/state/*.json` | `s3://<lake bucket>/dashboard-state/dev/*.json` |
| Saved views | `dashboard/saved_views.json` | `s3://<lake bucket>/dashboard-state/dev/saved_views.json` |
| Data | `dashboard/data/` (Refresh) | inside the container, loaded at every open |

The two are **separate**: nothing is copied between them automatically. The AWS copy keeps its saved things when it is
closed and opened again (they are in S3, not in the container).

**Checks on every PR** (`pr.yml`): the template of the dashboard stack is built (never deployed) and checked: the 2 normal
stacks are byte-identical with and without it, no NAT, the container reachable only through the load balancer, no
fixed names. When anything that goes into the image changes, the job `image` builds it and starts it twice
(demo mode, and the AWS start without AWS access): both must answer the health check, so a broken image fails the PR
and not the "open".

**When GitHub Actions doesn't start** (GitHub outage, see githubstatus.com):
- a PR shows no check after 10 min: push an empty commit to start it again
  (`git commit --allow-empty -m "retrigger CI"` then `git push`); don't close and reopen the PR.
- a merge doesn't start `deploy-dev`: `gh workflow run deploy-dev.yml --ref main`.
- open / close didn't start: run the same `gh workflow run dashboard.yml …` command again later. The page may stay open
  until the next run: close it as soon as Actions works again (or wait for the 18:00 UTC auto-close).
