# GitHub Actions → AWS with OIDC (dev)

GitHub Actions gets short-lived AWS credentials through OpenID Connect (OIDC).
No AWS access keys are stored anywhere: not in GitHub, not in this repo.

| Item | Value |
|---|---|
| AWS account | `123456789012` |
| Region | `eu-north-1` (IAM itself is global) |
| OIDC provider | `token.actions.githubusercontent.com`, audience `sts.amazonaws.com` |
| IAM role | `acmeplus-github-deploy-dev` |
| Role can do | **only** `sts:AssumeRole` on the CDK bootstrap roles `cdk-hnb659fds-*` |
| Who can assume it | repo `yousefoza20036/acmeplus-data-lake`: branch `main`, pull requests, environment `dev` |

How it works: the workflow assumes `acmeplus-github-deploy-dev`. CDK then assumes the
bootstrap roles (`cdk-hnb659fds-deploy-role-…`, `-file-publishing-role-…`, `-lookup-role-…`),
which do the real work through CloudFormation. The GitHub role itself cannot touch any resource directly.

## Why six `sub` values (3 jobs × 2 formats)

GitHub puts a `sub` (subject) claim in its token. This repo uses GitHub's **immutable subject**
format: owner and repo are followed by their numeric IDs (`owner@<owner id>/repo@<repo id>`).
These IDs never change, so a renamed repo keeps working and a deleted name cannot be reused by
someone else. The trust policy also keeps the **old format** (`repo:yousefoza20036/acmeplus-data-lake:...`),
so the role keeps working if the repo is ever switched back to the default subject.
Both formats name only this repo. Check the current prefix with:
`gh api repos/yousefoza20036/acmeplus-data-lake/actions/oidc/customization/sub`
(expect `"sub_claim_prefix":"repo:yousefoza20036@326345791/acmeplus-data-lake@1477620926"`).

The value depends on the job:

| Workflow job | `sub` claim |
|---|---|
| `pr.yml` (pull request) | `repo:yousefoza20036@326345791/acmeplus-data-lake@1477620926:pull_request` |
| a job on `main` **without** an environment | `repo:yousefoza20036@326345791/acmeplus-data-lake@1477620926:ref:refs/heads/main` |
| `deploy-dev.yml` (uses `environment: dev`) | `repo:yousefoza20036@326345791/acmeplus-data-lake@1477620926:environment:dev` |

With the old format only (`repo:yousefoza20036/acmeplus-data-lake:...`), every job fails with
`Not authorized to perform sts:AssumeRoleWithWebIdentity`. That is why both formats are listed.

A job with `environment:` sends the **environment** subject, not the branch subject. Without the
third value, `deploy-dev.yml` would fail with `Not authorized to perform sts:AssumeRoleWithWebIdentity`.
The `dev` environment is limited to the `main` branch on GitHub (see README, CI/CD), so this does not
let other branches deploy.

## 1. Create (AWS CloudShell, bash)

Open CloudShell in account `123456789012` and paste this whole block. It is safe to run again.

```bash
set -euo pipefail
export AWS_PAGER=""
ACCOUNT=123456789012
REPO_ID=yousefoza20036@326345791/acmeplus-data-lake@1477620926   # immutable subject format (see above)
REPO_NAME=yousefoza20036/acmeplus-data-lake                        # old subject format
ROLE=acmeplus-github-deploy-dev
PROVIDER_ARN=arn:aws:iam::${ACCOUNT}:oidc-provider/token.actions.githubusercontent.com

# 0) make sure we are in the right account
[ "$(aws sts get-caller-identity --query Account --output text)" = "$ACCOUNT" ] || { echo "WRONG ACCOUNT - stop"; exit 1; }

# 1) OIDC provider: create only if it does not exist
if aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$PROVIDER_ARN" >/dev/null 2>&1; then
  echo "OIDC provider already exists - not changed"
  aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$PROVIDER_ARN" --query ClientIDList
else
  aws iam create-open-id-connect-provider \
    --url https://token.actions.githubusercontent.com \
    --client-id-list sts.amazonaws.com
  echo "OIDC provider created"
fi

# 2) trust policy: only this repo (both subject formats), only main / pull requests / environment dev
cat > /tmp/trust.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Federated": "${PROVIDER_ARN}" },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": { "token.actions.githubusercontent.com:aud": "sts.amazonaws.com" },
      "StringLike": { "token.actions.githubusercontent.com:sub": [
        "repo:${REPO_ID}:ref:refs/heads/main",
        "repo:${REPO_ID}:pull_request",
        "repo:${REPO_ID}:environment:dev",
        "repo:${REPO_NAME}:ref:refs/heads/main",
        "repo:${REPO_NAME}:pull_request",
        "repo:${REPO_NAME}:environment:dev"
      ] }
    }
  }]
}
EOF

# 3) permissions: ONLY assume the CDK bootstrap roles (qualifier hnb659fds)
cat > /tmp/perms.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "sts:AssumeRole",
    "Resource": "arn:aws:iam::${ACCOUNT}:role/cdk-hnb659fds-*"
  }]
}
EOF

# 4) role: create, or update the trust policy if it already exists
if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" --policy-document file:///tmp/trust.json
  echo "role existed - trust policy updated"
else
  aws iam create-role --role-name "$ROLE" \
    --assume-role-policy-document file:///tmp/trust.json \
    --description "GitHub Actions (yousefoza20036-acmeplus-data-lake) to CDK bootstrap roles, dev" \
    --max-session-duration 3600 >/dev/null
  echo "role created"
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name cdk-bootstrap-assume-only \
  --policy-document file:///tmp/perms.json

# 5) check + print the role ARN
aws iam list-attached-role-policies --role-name "$ROLE" --query 'AttachedPolicies[].PolicyName'   # expect []
aws iam list-role-policies --role-name "$ROLE" --query PolicyNames                               # expect ["cdk-bootstrap-assume-only"]
echo "ROLE ARN:"
aws iam get-role --role-name "$ROLE" --query Role.Arn --output text
rm -f /tmp/trust.json /tmp/perms.json
```

Expected last line: `arn:aws:iam::123456789012:role/acmeplus-github-deploy-dev`.
Put it in the GitHub variable `AWS_ROLE_ARN`. It is an identifier, not a secret.

## 1b. Check (read-only)

Use this when a workflow fails with `Not authorized to perform sts:AssumeRoleWithWebIdentity`.
It changes nothing.

```bash
export AWS_PAGER=""
ROLE=acmeplus-github-deploy-dev
P=arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com
echo "--- provider (expect Url token.actions.githubusercontent.com, ClientIDList [sts.amazonaws.com])"
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$P" --query '{Url:Url,ClientIDList:ClientIDList}'
echo "--- trust policy (expect Federated = provider ARN above, 6 sub values: 3 with @326345791/...@1477620926, 3 old format)"
aws iam get-role --role-name "$ROLE" --query 'Role.AssumeRolePolicyDocument'
echo "--- inline policies (expect [\"cdk-bootstrap-assume-only\"])"
aws iam list-role-policies --role-name "$ROLE" --query PolicyNames
```

## 2. Delete (undo)

Remove the GitHub workflows (or the `AWS_ROLE_ARN` variable) first, then run this in CloudShell:

```bash
export AWS_PAGER=""
ROLE=acmeplus-github-deploy-dev
aws iam delete-role-policy --role-name "$ROLE" --policy-name cdk-bootstrap-assume-only
aws iam delete-role --role-name "$ROLE"

# The OIDC provider is shared with other GitHub roles in this account (acmeplus-github-run-dev, section 3, uses it).
# List roles that use it first. Delete it only if nothing else is listed.
aws iam list-roles --query "Roles[?contains(to_string(AssumeRolePolicyDocument), 'token.actions.githubusercontent.com')].RoleName"
aws iam delete-open-id-connect-provider \
  --open-id-connect-provider-arn arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com
```

Deleting the role or the provider does **not** touch the deployed stacks
`AcmePlus-dev-Stateful` / `AcmePlus-dev-Pipeline`. It only stops GitHub Actions from reaching AWS.

## 3. The second role: `acmeplus-github-run-dev` (made by CDK)

`.github/workflows/run-pipeline.yml` runs the pipeline from GitHub (README, section 7.1) with its **own** role. It is not
made by hand like the deploy role above: CDK makes it in the Pipeline stack (`cdk/lib/pipeline-stack.ts`, part D), so
`deploy-dev.yml` creates and updates it, and deleting the Pipeline stack deletes it.

| Item | Value |
|---|---|
| IAM role | `acmeplus-github-run-dev` (stack output `GitHubRunRoleArn`) |
| OIDC provider | the **same** one as above, imported by ARN (CDK never creates or changes it) |
| Who can assume it | only the GitHub environment `dev`, in both subject formats (`githubRunSubjects` in `cdk/cdk.json`): `repo:yousefoza20036@326345791/acmeplus-data-lake@1477620926:environment:dev` and `repo:yousefoza20036/acmeplus-data-lake:environment:dev`. No branch or pull-request subject |
| Role can do | exactly 4 things: `states:StartExecution` on `dl-pipeline-dev` · `states:DescribeExecution` on its runs · `s3:PutObject` on `landing/*` · `s3:GetObject` + `s3:PutObject` on `pipeline/generator/*` (the generator checkpoint) |
| Session | at most 3 h (generating data + a long pipeline run) |

The workflow builds the ARN from `AWS_ROLE_ARN` (same account, other role name), so there is no extra variable.
Every PR checks the trust and the exact policy (`cdk/test/pipeline-run-checks.ts`). The deploy role is not changed.
