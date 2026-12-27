# Hosted dashboard: fix "kpi_data_quality" + HTTPS through CloudFront: plan

Status: **approved 2026-12-03** ("approved, go", decisions 2–5 as proposed). Branch `dashboard-https-cloudfront`.
Rules R1–R7 of [hosting_plan.md](hosting_plan.md) still apply.

**Changed after approval (your instruction):** the B.1 CloudShell check is **skipped**; the first "open" is the test.
If CloudFormation refuses the distribution or the function, the open rolls back (nothing left). Then: close, report
the exact error, and ship A alone with plain http: `DASHBOARD_HTTPS=false` (repo variable) switches the stack back to
the first version's network without a code change.

## A) The banner "1 table did not load: kpi_data_quality"

**The real error** (Athena query history of workgroup `acmeplus-dev`, read-only, the hosted start-up of 2 Dec 20:35 UTC):

> `PERMISSION_DENIED: User: …assumed-role/AcmePlus-dev-Dashboard-TaskRole…/… is not authorized to perform:
> s3:ListBucket on resource: "arn:aws:s3:::acmeplus-lake-oza-2026-dev" because no identity-based policy allows the
> s3:ListBucket action`

**Why.** I traced every synced dataset through its views down to the real tables (Glue catalog, read-only).
All 4 databases are granted (`kpi`, `gold`, `dq`, `silver`). But `kpi_data_quality` also reads 3 tables of
`acmeplus_silver_dev` whose files are **not** under `silver/`:

| Table | Files |
|---|---|
| `quarantine_subscription_events` | `quarantine/subscription_events/` |
| `quarantine_usage_events` | `quarantine/usage_events/` |
| `quarantine_users` | `quarantine/users/` |

Every other dataset reads only `gold/`, `silver/`, `dq/`, `reference/`.

**Minimum grant:** `s3:ListBucket` (prefix condition) + `s3:GetObject` on exactly those 3 folders. **Not**
`quarantine/` as a whole: `quarantine/rejected/` holds the raw files the gatekeeper rejected, which the dashboard
never reads.

**So it cannot happen again unnoticed:**
- `dashboard/hosting/lake_sources.json` (new, generated): for every synced dataset, the databases and the table
  folders it really reads (views followed down to tables). Written by `dashboard/hosting/lake_sources.py`
  (read-only Glue, run on a PC with the profile).
- `dashboard-stack.ts` builds the read grants **from that file**. The 4 broad layer folders stay as today; any
  table folder outside them is granted folder by folder (today only the 3 above).
- Tests:
  - `dashboard-checks.ts` (in `pr.yml`): the task role covers every database and every table folder of every
    dataset.
  - `pytest`: the file lists every dataset of the contract and every `<db>.<table>` named in
    `dashboard/queries/*.sql` and `sql/views/*.sql`. A new view or table without a regenerated file fails the PR.
- **Banner shows the reason:** the start script keeps each failed table's error from the manifest, and the
  banner says e.g. "1 table did not load: kpi_data_quality — PERMISSION_DENIED: … s3:ListBucket …" (shortened).
  Page checks will count orange **warnings** too. My check of 2 Dec counted only red errors, so it missed this.

## B) HTTPS without a domain: CloudFront in the dashboard stack

### Can the Free plan create a distribution? Not yet proven, so this needs your check first
- **What AWS documents:** CloudFront is **supported** on the Free account plan; only "Lambda@Edge is not
  supported". CloudFront Functions are not mentioned. The page also says "Multi-Region or cross-Region features
  are not supported for any services". Source: [Supported AWS services for Sign up for AWS (new)](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html).
- **Don't mix this up** with CloudFront's flat-rate "Free plan" (a different product: needs WAF, blocked for
  Free Tier accounts, hard to delete). This design uses normal pay-as-you-go distributions, covered by the
  always-free CloudFront allowance (1 TB + 10 M requests + 2 M function calls a month), so ≈ **$0** extra.
- **Not provable read-only:** no AWS API checks "may I create a distribution" without trying, and your profile
  can't create anything. Please run the **check in B.1** in CloudShell. It creates a **disabled** test
  distribution and a test CloudFront Function, then deletes both (≈ 5–15 min, $0). If either is refused, I
  **stop** and B is not built; A can still go ahead alone.

### B.1 Free-plan check (AWS CloudShell, creates and deletes test resources, $0)

```bash
set -euo pipefail; export AWS_PAGER=""
echo "--- account plan"; aws freetier get-account-plan-state --region us-east-1 --query '{plan:accountPlanType,status:accountPlanStatus}' || echo "(plan state not readable)"
echo "--- CloudFront Function: create + delete (never published)"
echo 'function handler(event) { return event.request; }' > /tmp/f.js
FN=acmeplus-freeplan-check-$RANDOM
aws cloudfront create-function --name "$FN" --function-config Comment=check,Runtime=cloudfront-js-2.0 --function-code fileb:///tmp/f.js --query 'FunctionSummary.Status'
aws cloudfront delete-function --name "$FN" --if-match "$(aws cloudfront describe-function --name "$FN" --query ETag --output text)" && echo "function OK (deleted)"
echo "--- Distribution: create DISABLED, wait, delete"
cat > /tmp/d.json <<EOF
{"CallerReference":"freeplan-check-$(date +%s)","Comment":"acmeplus free plan check - deleted by this script","Enabled":false,
 "Origins":{"Quantity":1,"Items":[{"Id":"o","DomainName":"example.com","CustomOriginConfig":{"HTTPPort":80,"HTTPSPort":443,"OriginProtocolPolicy":"https-only"}}]},
 "DefaultCacheBehavior":{"TargetOriginId":"o","ViewerProtocolPolicy":"redirect-to-https","CachePolicyId":"4135ea2d-6df8-44a3-9df3-4b5a84be39ad"},
 "PriceClass":"PriceClass_100"}
EOF
ID=$(aws cloudfront create-distribution --distribution-config file:///tmp/d.json --query Distribution.Id --output text); echo "created $ID"
aws cloudfront wait distribution-deployed --id "$ID"
aws cloudfront delete-distribution --id "$ID" --if-match "$(aws cloudfront get-distribution --id "$ID" --query ETag --output text)" && echo "distribution OK (deleted)"
```

Expected: `function OK (deleted)` and `distribution OK (deleted)`. Any `AccessDenied` / "not supported" error → I stop.

### B.2 Design (stack `AcmePlus-dev-Dashboard`, created on open, deleted on close)

```
browser ──https──▶ CloudFront (d….cloudfront.net, default *.cloudfront.net certificate)
                     │  ip mode: CloudFront Function checks the viewer IP (allow-list) → 403 otherwise
                     │  adds header X-Origin-Verify: <secret>
                     ▼ http :80
                   ALB  ── SG: port 80 ONLY from the CloudFront origin-facing prefix list
                     │  listener: header == secret → forward ; anything else → fixed 403
                     ▼ :8501
                   Fargate task (unchanged)
```

| Piece | Setting |
|---|---|
| Distribution | origin = ALB DNS, HTTP only, port 80 · viewer: **redirect HTTP → HTTPS** · default `*.cloudfront.net` certificate (no ACM, no domain) · cache policy **CachingDisabled** · origin request policy **AllViewerExceptHostHeader** · **all methods** · **PriceClass_100** · HTTP/2 · no logging · WebSockets work through CloudFront by default (Upgrade headers are forwarded by that policy) |
| Secret header | `X-Origin-Verify` = the stack's own random ID (part of `AWS::StackId`): new on every open, never in code, no Secrets Manager (R5, $0) |
| ALB listener | default action **fixed 403**; one rule: `X-Origin-Verify` equals the secret → forward to the task |
| ALB security group | inbound 80 **only** from AWS's managed prefix list `com.amazonaws.global.cloudfront.origin-facing`, looked up **at deploy time** (a small CDK custom resource calling `ec2:DescribeManagedPrefixLists`; deleted with the stack). Not looked up at synth: synth stays offline and identical everywhere, and no account ID lands in `cdk.context.json` |
| ip mode | a **CloudFront Function** (viewer request) with the CIDRs of `DASHBOARD_ALLOWED_CIDRS` → 403 for other IPs. The ALB no longer has the CIDRs (it only accepts CloudFront) |
| public mode | unchanged: no function, Refresh hidden |
| Streamlit | `server.corsAllowedOrigins = https://<distribution>.cloudfront.net` (passed by the start script from `DASHBOARD_PUBLIC_URL`). **Needed:** with AllViewerExceptHostHeader the app sees the ALB name as Host while the browser says cloudfront.net; Streamlit then refuses the live connection and pages freeze. Checked in Streamlit's code |
| Outputs | `DashboardUrl = https://<distribution>.cloudfront.net` (the ALB address is no longer shown) |
| Close | `cdk destroy` already waits for CloudFormation, which disables, then deletes the distribution and waits until it is gone (≈ 5–15 min). The workflow then checks with the read-only lookup role that no dashboard distribution is left, before saying "closed" |
| Job summary | the https link in big letters |

**The old `http://…elb.amazonaws.com` link:** the ALB accepts connections only from CloudFront's addresses, so
from your PC it **times out** (no answer at all). Anything that does reach it without the secret header gets **403**.

### B.3 Checks (extend `dashboard-checks.ts`, `pytest`, image job)
- **Template:**
  - distribution: redirect-to-https, CachingDisabled + AllViewerExceptHostHeader ids, all methods,
    PriceClass_100, HTTP origin on port 80;
  - ALB SG: no CIDR inbound, only the prefix list; listener default = 403 and one header rule;
  - ip mode has a function holding exactly the CIDRs; public mode has none;
  - the output starts with `https://`;
  - R1–R5 as today.
- **Image job:** the container started with `DASHBOARD_PUBLIC_URL=https://test.cloudfront.net` **accepts** a
  websocket from that origin and **refuses** one from another origin.
- **pytest:** the start script passes the CORS option, and the banner text includes the reason.
- **After open (with your OK):**
  - every page is LIVE, with no banner (errors **and** warnings);
  - `http://` CloudFront redirects to `https://`;
  - the old ALB link gets no answer.

### B.4 Cost
CloudFront requests and transfer for a dashboard used by a few people stay inside the always-free monthly allowance:
**≈ $0**. Function calls: 2 M free / month. The rest is unchanged (≈ $0.09 / hour open, $0 closed).

## Decisions I need from you

1. **Run the B.1 check** in CloudShell and send me the output (B is built only if both resources were created
   and deleted).
2. **Secret header = the stack's random ID**, instead of Secrets Manager. It's free and new on every open. OK?
3. **Prefix list looked up at deploy time** (small custom resource, deleted with the stack) instead of at synth
   or a fixed `pl-…` id. OK?
4. **Streamlit allowed origin** set to the CloudFront address (needed with AllViewerExceptHostHeader, see B.2). OK?
5. **Grants built from `lake_sources.json`**, which is regenerated with a read-only script when views change; the
   tests fail if it's out of date. OK?
