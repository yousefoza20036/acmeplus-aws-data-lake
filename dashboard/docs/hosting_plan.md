# Hosting the dashboard on AWS (ECS Fargate), open / close on demand: plan

Status: **approved 2026-12-02** with the answers in section 10a. Branch `dashboard-hosting-ecs`.

## 0. Summary in plain words

A third CDK stack, `AcmePlus-dev-Dashboard`, runs the **same** Streamlit app in a container on AWS. It only exists
while it is "open". `dashboard.yml` creates it (**open**) and deletes it (**close**); a schedule closes it every evening.
When it is closed there is nothing running and nothing to pay (see 9 for the few cents that stay).
The local dashboard keeps working exactly as today (demo + live with your profile + local state files).

## 1. Baseline (measured 2026-12-02, this PC)

| What | Result |
|---|---|
| `pytest dashboard/tests` | **355 passed** (1 min 58 s) |
| `npx cdk synth` / `cdk list` | **2 stacks**: `AcmePlus-dev-Stateful`, `AcmePlus-dev-Pipeline` |
| Local venv Python | **3.14.8** (CI tests run on 3.12; both pass) |
| Docker / AWS CLI on this PC | not installed (the image is built by GitHub Actions; no local image test) |
| Live sync, all 30 tables | **289 s wall**, 857 MB scanned in Athena, 9.7 MB Parquet on disk |

Sync per table (slowest first): `subscription_events_daily` 101.6 s (691,264 rows; was 24 s on 1 Dec, so Athena
varies a lot) · `payments_daily` 40.6 s (194,709 rows) · `usage_daily` 14.0 s · `payments_hourly` 12.2 s
(223,357 rows) · `kpi_customer_value` 10.0 s · the other 25 tables 2–9 s each.

## 2. What the app reads and writes at runtime

| Path (repo-relative) | Read / write | Who | Hosted container |
|---|---|---|---|
| `dashboard/app.py`, `lib/`, `views/` | read | the app | copied into the image |
| `dashboard/semantic.yaml` (or `DASHBOARD_SEMANTIC`) | read | `lib/config.py` | copied |
| `dashboard/queries/*.sql` | read | `sync.py` | copied |
| `dashboard/sync.py`, `dashboard/demo_data.py` | run | refresh / demo fallback | copied |
| `config/dl_dq_checks.json` | read | `demo_data.py` (demo DQ checks) | copied (demo fallback) |
| `sql/views/kpi_dictionary.sql` | read | `demo_data.py` (demo KPI dictionary) | copied (demo fallback) |
| `.streamlit/config.toml` (repo root, read from the working folder) | read | Streamlit (theme colours) | copied to `/app/.streamlit/`; hosted settings by env vars |
| `dashboard/data/<client>/*.parquet` + `manifest.json` | **write** (sync) / read (DuckDB) | sync, `lib/data.py` | written at start-up, **inside the container only** (lost on close, re-synced on open) |
| `dashboard/data/_demo/` | **write** + read | `demo_data.py` | written on first demo use |
| `dashboard/state/{board,targets,watch_rules}.json` (or `DASHBOARD_STATE_DIR`) | **write** + read | `lib/state_store.py` | **S3** instead (part 2) |
| `dashboard/saved_views.json` (or `DASHBOARD_SAVED_VIEWS`) | **write** + read | `lib/filters.py` | **S3** instead (part 2) |
| `~/.aws/config`, `~/.aws/credentials` | read | boto3 (named profile) | not used: ECS task role |

**Windows-only paths:** none in code paths. Only help texts mention `dashboard\.venv\Scripts\python.exe` (`app.py`,
`sync.py` docstrings, `lib/page.py` error text). `lib/data.py` already turns `\` into `/` for DuckDB. All paths are
built with `pathlib` from `__file__`, so `/app/dashboard/...` works unchanged.

**Every place that assumes an AWS profile:**
`lib/config.py` `Settings.profile` (env `ACMEPLUS_AWS_PROFILE`, else `default_profile: acmeplus-readonly` from
`semantic.yaml`) · `sync._connect()` (`boto3.Session(profile_name=...)`, errors if missing) ·
`sync.profile_available()` (is the profile in `~/.aws`?) · `app.py data_panel()` (Refresh button enabled only with
the profile; "No AWS profile …" caption) · README. This PC uses `ACMEPLUS_AWS_PROFILE=acmeplus-powerbi`
(Windows user variable).

## 3. Rules R1–R7 and how each is checked

| Rule | How it is met | Check |
|---|---|---|
| R1 no cross-stack refs | `DashboardStack` gets only `n = names(stage)` + strings; bucket by `s3.Bucket.fromBucketName(n.bucket)`, workgroup/databases as names | `cdk/test/dashboard-checks.ts`: Stateful + Pipeline templates **byte-identical** with and without `-c dashboard=open`; Dashboard template has no `Fn::ImportValue` |
| R2 only with `dashboard=open` | created in `bin/acmeplus.ts` only `if (ctx("dashboard") === "open")` | synth without flag = 2 stacks, with flag = 3 (same script; also in `pr.yml`) |
| R3 no NAT | own VPC, 2 public subnets in `eu-north-1a/b` (fixed list = no AZ lookup), `natGateways: 0`, task `assignPublicIp: true`; task SG inbound only from ALB SG on 8501 | script: 0 `AWS::EC2::NatGateway`, SG rules printed |
| R4 no fixed names, DESTROY | no `*Name` props on ALB/SG/cluster/service/log group/role; every resource `RemovalPolicy.DESTROY`; logs 2 weeks | script: no physical names set; `DeletionPolicy: Delete` everywhere |
| R5 no secrets / IDs / IPs | account from `CDK_DEFAULT_ACCOUNT`; CIDRs only from `DASHBOARD_ALLOWED_CIDRS` → `-c dashboardCidrs` | self-review grep for 12-digit IDs, IPs, e-mails |
| R6 2 stacks unchanged | nothing in `stateful-stack.ts` / `pipeline-stack.ts` changes; grants go on imported resources (policy lives in the Dashboard stack, no bucket policy change) | normal PR `cdk diff` comment: "There were no differences" ×2 |
| R7 ask before AWS changes | only the THEN steps you listed | — |

## 4. Part 1: container

- `dashboard/Dockerfile`, build context = repo root, `python:<ver>-slim` (**decision D1**), user `app` (uid 10001),
  `WORKDIR /app`, `pip install --no-cache-dir` of `dashboard/requirements.txt` **without** `pytest` (same pins),
  `EXPOSE 8501`.
- Copies **only**: `dashboard/{app.py,sync.py,demo_data.py,semantic.yaml,requirements.txt}`, `dashboard/{lib,views,queries}/`,
  `dashboard/hosting/` (new), `config/dl_dq_checks.json`, `sql/views/kpi_dictionary.sql`, `.streamlit/config.toml`.
  `/app/dashboard/data` is writable by `app`.
- `.dockerignore` at the repo root as an **allow-list** (`*` then `!` the paths above), so `.git`, `cdk/node_modules`,
  `cdk/cdk.out`, `dashboard/.venv`, `dashboard/data`, `dashboard/state`, `dashboard/saved_views.json`, `powerbi`,
  `__pycache__`, `*.pyc` and anything new can never slip in. CDK also uses this file when it copies the build context
  into `cdk.out` (keeps synth fast and small).
- Streamlit settings by env vars in the image: headless, address `0.0.0.0`, port 8501, `fileWatcherType none`,
  `runOnSave false`, `toolbarMode viewer` (hides the Settings / theme menu in the hosted copy only), usage stats off.
- The v1.3.2 auto-reload guard stays: in the container files never change, so it only compares ~30 timestamps per
  click and never reloads (a test checks this with `fileWatcherType none`).
- Entrypoint `dashboard/hosting/entrypoint.py`:
  - `DASHBOARD_HOSTED=1` → runs `sync.py` once **with a time limit** (`DASHBOARD_SYNC_TIMEOUT`, default 900 s, see 10a),
    printing one log line per table (CloudWatch). It writes `dashboard/data/sync_status.json`
    (`ok`, `reason`, `seconds`). Then it starts Streamlit (`exec`), **always**: a failed or slow sync never stops the app
    and never crash-loops.
  - The app shows a red banner on every page when the status is not ok: "Data not loaded: <reason>. Showing DEMO DATA."
  - Without `DASHBOARD_HOSTED` it just starts Streamlit.
- Credentials: when hosted, `sync.py` uses the **default credential chain** (ECS task role, no profile). Locally
  nothing changes (**decision D2**).
- Refresh button when hosted: shown when credentials exist **and** `DASHBOARD_ALLOW_REFRESH` is not `0`.
  Since v1.3.4 the stack shows it in **both** modes: one refresh at a time (process lock) and at most every 30 min
  (`DASHBOARD_REFRESH_COOLDOWN`), because all viewers share one data copy.
  Since v1.3.5 every press first runs the "anything new?" check (`sync.check_lake`: `glue:GetTables` + `s3:ListBucket`
  on the folders of `lake_sources.json`, both already granted, so the task role is unchanged). Nothing new = no Athena
  and no cooldown; otherwise only the changed datasets are refreshed.
  Since v1.3.6 the refresh runs in one background worker (`lib/refresher.py`), not in the clicking viewer's script:
  a reload used to end that session and kill the refresh half-way (no new data, no cooldown, no message). A refresh
  without progress for 20 min is marked failed (`DASHBOARD_REFRESH_STALL`) and can no longer swap files.

## 5. Part 2: saved state in S3 (hosted only)

- `DASHBOARD_STATE_S3=s3://acmeplus-lake-oza-2026-dev/dashboard-state/dev/` switches **board, targets, watch rules and
  saved views** to S3 objects `<prefix>board.json`, `targets.json`, `watch_rules.json`, `saved_views.json`.
  Not set (your PC) → exactly today's local files.
- One small storage layer in `lib/state_store.py` (`LocalFiles` / `S3Objects`) with the same `load / save / update`:
  same validation, `schema_version`, warnings and the same lock (one lock per process; the service runs **one** task).
- Broken file in S3: copied to `<name>.json.broken-<time>` and the original is reset to an empty valid file. That needs
  only Get + Put (no Delete permission), and the result is the same as locally (copy kept, tool starts empty).
- The task role may list only its own prefixes, so S3 answers **AccessDenied** (not "not found") for an object that
  does not exist yet (first save). The store then lists exactly that key: missing → empty, starts normally; exists
  or the listing fails too → read error, and nothing is saved over it.
- Local files: a save retries the final rename briefly on Windows `PermissionError` (a just-written file can be held
  for a moment by antivirus / the indexer; this once lost 1 of 20 parallel saves in the test suite).
- Saved views keep their own format (a dict, as today) in both backends; a broken saved-views object is handled the same way.
- Tests use a **fake S3 client** (an in-memory dict passed in by a fixture). No real AWS, no new test dependency.
  Local files are never uploaded automatically.

## 6. Part 3: `cdk/lib/dashboard-stack.ts` (`AcmePlus-dev-Dashboard`)

| Resource | Settings |
|---|---|
| VPC | 2 AZs `eu-north-1a/b`, 2 public subnets only, `natGateways: 0`, no flow logs |
| ECS cluster | Container Insights off |
| Fargate task | 1 vCPU / 2 GB, `LINUX/X86_64`, image `ContainerImage.fromAsset(<repo root>, { file: "dashboard/Dockerfile", platform: LINUX_AMD64 })`, awslogs → log group 2 weeks, DESTROY |
| Service | desired 1, `minHealthyPercent 0`, circuit breaker with rollback, public subnet + public IP, `healthCheckGracePeriod` **1200 s** (10a; measured sync 289 s, time limit 900 s) |
| ALB | internet-facing, HTTP 80 → target group 8501, health `/_stcore/health` (healthy 2, interval 15 s), idle timeout 300 s, deregistration delay 10 s |
| ALB SG | port 80 from each allowed CIDR (ip mode) or `0.0.0.0/0` (public mode only); outbound to the task SG 8501 |
| Task SG | inbound 8501 **only** from the ALB SG; outbound all (ECR pull, Athena, S3, Glue over the internet) |
| Env | `DASHBOARD_HOSTED=1`, `DASHBOARD_STATE_S3=s3://<bucket>/dashboard-state/dev/`, `DASHBOARD_ALLOW_REFRESH` (`1` ip / `0` public) |
| Output | `DashboardUrl = http://<alb-dns>` |

**Task role (everything else is denied):**

| Actions | Resources |
|---|---|
| `athena:StartQueryExecution`, `GetQueryExecution`, `GetQueryResults`, `StopQueryExecution`, `GetWorkGroup` | workgroup `acmeplus-dev` |
| `glue:GetDatabase(s)`, `GetTable(s)`, `GetPartition(s)`, `BatchGetPartition` (**D6**) | `catalog`, `database/acmeplus_{kpi,gold,dq,silver}_dev`, `table/<those dbs>/*` |
| `s3:GetObject` | `gold/*`, `silver/*`, `dq/*`, `reference/*` |
| `s3:ListBucket`, `s3:GetBucketLocation` | the lake bucket, prefixes above + `athena-results/` + `dashboard-state/dev/` |
| `s3:GetObject`, `s3:PutObject`, `s3:AbortMultipartUpload` | `athena-results/*` (Athena writes results with the caller's rights) |
| `s3:GetObject`, `s3:PutObject` | `dashboard-state/dev/*` |

`silver` is included because some KPI views read it (README 13). The execution role (ECR pull + logs) is the CDK default.

## 7. Part 4: `.github/workflows/dashboard.yml`

- `workflow_dispatch` inputs `action` (`open` | `close`), `access` (`ip` | `public`, default `ip`);
  `schedule: cron "0 18 * * *"` → close, skipped when variable `DASHBOARD_KEEP_OPEN == "true"`.
- `environment: dev`, `concurrency: dashboard-dev` (never cancelled), `permissions: id-token: write, contents: read`,
  the same `configure-aws-credentials` step and role as `deploy-dev.yml`.
- **open:** validate config → `npm ci` → access check (ip: `DASHBOARD_ALLOWED_CIDRS` must be set, each entry a valid
  CIDR, never `0.0.0.0/0` / `::/0`, else a clear error; public: `0.0.0.0/0` + refresh hidden + a warning in the summary)
  → `npx cdk deploy AcmePlus-dev-Dashboard --exclusively -c dashboard=open -c dashboardAccess=… -c dashboardCidrs=…
  --require-approval never --outputs-file out.json` → URL in big letters in the job summary.
- **close:** `npx cdk destroy AcmePlus-dev-Dashboard --exclusively -c dashboard=open --force`. A missing stack ends
  as success with a note. Destroy still builds the template, so it passes a documentation-only CIDR
  (`192.0.2.1/32`, never used: nothing is opened) (**D7**).
- Never touches the other 2 stacks (`--exclusively`, stack named explicitly).
- **IAM:** the GitHub role may assume `cdk-hnb659fds-*`, which includes the bootstrap **image-publishing** role, so it
  can push the image. I can't confirm from this PC that the bootstrap has its container repository and that
  CloudFormation's execution role may create VPC/ECS/ELB/IAM resources (your read-only profile gets AccessDenied).
  **Before the first open** please run the read-only check in 7.1. If something is missing I stop and explain; I don't
  widen IAM myself.
- `pr.yml`: new step **Synth with dashboard** = `npx cdk synth -c dashboard=open -c dashboardAccess=ip
  -c dashboardCidrs=203.0.113.10/32` + `cdk/test/dashboard-checks.ts` (R1–R4). Synth only, nothing deployed.
  The normal `cdk diff --all` stays as it is (2 stacks).

### 7.1 Read-only bootstrap check (AWS CloudShell, changes nothing)

```bash
aws cloudformation describe-stacks --stack-name CDKToolkit --query "Stacks[0].Outputs[?OutputKey=='BootstrapVersion' || OutputKey=='ImageRepositoryName']"
aws iam list-attached-role-policies --role-name cdk-hnb659fds-cfn-exec-role-$(aws sts get-caller-identity --query Account --output text)-eu-north-1
```
Expected: a `BootstrapVersion` (≥ 20), an `ImageRepositoryName`, and `AdministratorAccess` on the exec role.

## 8. Part 5: docs

README "Live dashboard on AWS": one-time `gh variable set DASHBOARD_ALLOWED_CIDRS --body "<ip>/32"`, open / close
commands, ip vs public, auto-close, `DASHBOARD_KEEP_OPEN`, cost, where state lives (local files vs S3), local run
unchanged, what to do when GitHub Actions doesn't start.

## 9. Cost (eu-north-1, rough)

| While open | per hour | 2 days (48 h) |
|---|---|---|
| Fargate 1 vCPU + 2 GB | ≈ $0.05 | ≈ $2.40 |
| ALB (hours + a little traffic) | ≈ $0.025 | ≈ $1.25 |
| Public IPv4 (ALB ×2 + task ×1) | ≈ $0.015 | ≈ $0.72 |
| Athena per open (857 MB scanned) | — | ≈ $0.005 |
| **Total** | **≈ $0.09** | **≈ $4.40** |

Closed: no VPC/ALB/task. What stays: the images in the CDK bootstrap container repository (≈ $0.05 per image per
month, bootstrap-owned, not deleted by close) and a few KB in `dashboard-state/`: **cents per month**.
With the daily auto-close a working day costs ≈ $0.80–1.00.

## 10. Decisions I need from you

- **D1 Python version:** your venv is **3.14.8** but the spec says `3.12-slim`. The rule says "match the local venv",
  so I propose **`python:3.14-slim`** (same as you run every day). CI tests stay on 3.12, as today.
- **D2 Credentials:** the spec says "no `ACMEPLUS_AWS_PROFILE` → default chain". Today a missing variable means the
  profile `acmeplus-readonly`. Switching that on every PC could silently use someone's **default/admin** keys. I propose:
  default chain **only when `DASHBOARD_HOSTED=1`**; locally unchanged.
- **D3 Public mode has no login.** HTTP only, no password: anyone with the URL sees revenue, churn, etc. Refresh is
  hidden, but the data is visible. I keep it as specified (input `access=public`, with a warning in the job summary),
  and **recommend never using it** for real data until a login (Cognito, needs HTTPS + a domain) is added.
- **D4 No HTTPS** (no domain / certificate). Traffic between your browser and the ALB is not encrypted. With ip mode
  only your IP reaches it. Accept for now?
- **D5 Sync time limit 480 s** (measured 289 s); the grace period is 600 s, so the app always answers the health
  check in time. If Athena is very slow, the app opens with demo data and the red banner (no crash-loop).
- **D6 `glue:BatchGetPartition`** added to the task role (Athena calls it on partitioned tables; without it some
  syncs fail with AccessDenied). OK?
- **D7 Close** synthesizes with a documentation-only CIDR (`192.0.2.1/32`); it is never deployed.
- **D8 Auto-close 18:00 UTC** = 20:00 Cairo in **winter** but 21:00 in **summer** (Egypt uses summer time; GitHub cron
  is UTC only).
- **D9 One task only.** The state lock is per process; a second task would need a different lock. `desiredCount` stays 1.

## 10a. Approved answers (2026-12-02)

1. `python:3.14-slim`. **Added:** a `pr.yml` job that runs `docker build` of `dashboard/Dockerfile` (no push) when
   `dashboard/`, the Dockerfile or `.dockerignore` change, plus a smoke test: start the container in demo mode and wait
   for `/_stcore/health` = 200. A broken image fails the PR, not the "open".
2. Default credential chain **only** when `DASHBOARD_HOSTED=1`; local unchanged.
3. Public mode built, with the warning; ip mode is the one used.
4. No HTTPS in ip mode: accepted for now.
5. **Changed:** sync time limit **900 s**, `healthCheckGracePeriod` **1200 s**. On timeout / failure the app starts with
   the red banner **"LIVE DATA NOT LOADED — showing demo data"** on every page, and the reason is logged.
6. `glue:BatchGetPartition`: approved.
7. Close synth with `192.0.2.1/32`: approved.
8. Auto-close 18:00 UTC: approved.
9. One task: approved.

Before the first open: the 2 read-only CloudShell commands of 7.1 (output sent before opening).

## 11. Risks

| Risk | What happens | Mitigation |
|---|---|---|
| Bootstrap lacks image repo / exec role is limited | first open fails at image publish / CloudFormation | 7.1 check before the first open; I stop and explain |
| GitHub Actions outage (as on 2 Dec) | open/close/PR checks don't start | README: empty commit to retrigger PR checks; run `dashboard.yml` again by hand |
| Forgotten open dashboard | costs ≈ $2/day | daily auto-close; `DASHBOARD_KEEP_OPEN` must be set on purpose |
| Athena slow | app starts with demo data + banner | time limit + grace period (D5); press Refresh later (ip mode) |
| Image rebuilt on every open | open takes ≈ 10–15 min (build ≈ 3–5, VPC/ALB ≈ 3, sync ≈ 5) | expected; written in the README |
| Data in transit not encrypted | D4 | ip mode only |
| Cross-stack mistake | "export in use" on the next normal deploy | R1 byte-identical test in `pr.yml` |
| `cdk destroy` leaves the CloudWatch log group / ECR images | small leftovers | log group DESTROY; ECR images are bootstrap-owned (cents) |

## 12. Files that will change

New: `dashboard/Dockerfile`, `.dockerignore`, `dashboard/hosting/entrypoint.py`, `cdk/lib/dashboard-stack.ts`,
`cdk/test/dashboard-checks.ts`, `.github/workflows/dashboard.yml`, `dashboard/tests/test_hosting.py`,
`dashboard/tests/test_state_s3.py`.
Changed: `cdk/bin/acmeplus.ts` (3rd stack only with the flag), `.github/workflows/pr.yml` (one synth step),
`dashboard/lib/state_store.py` (storage layer), `dashboard/lib/filters.py` (saved views through it),
`dashboard/lib/config.py` + `dashboard/sync.py` (default chain when hosted), `dashboard/app.py` (banner, Refresh rule),
`README.md`. **Not changed:** `cdk/lib/stateful-stack.ts`, `cdk/lib/pipeline-stack.ts`, `config/`,
`.github/workflows/deploy-dev.yml`.
