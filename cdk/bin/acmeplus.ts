#!/usr/bin/env node
/**
 * THE APP — builds 2 stacks for one stage (dev):
 *   AcmePlus-dev-Stateful   the data box  (bucket, tables, databases)   → changes rarely
 *   AcmePlus-dev-Pipeline   the logic box (Lambda, Glue, Step Functions) → changes often
 * and a 3rd one ONLY with -c dashboard=open (opened / closed by .github/workflows/dashboard.yml):
 *   AcmePlus-dev-Dashboard  the hosted web dashboard (VPC, ALB, Fargate) → never part of a normal deploy
 *
 *   npx cdk diff --all
 *   npx cdk deploy --all -c alertEmail=you@example.com
 */
import { App, Tags } from "aws-cdk-lib";
import { DashboardStack } from "../lib/dashboard-stack";
import { PipelineStack } from "../lib/pipeline-stack";
import { StatefulStack, names } from "../lib/stateful-stack";

const app = new App();
const stage: string = app.node.tryGetContext("stage") ?? "dev";
const n = names(stage);
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region: "eu-north-1" };

const data = new StatefulStack(app, `AcmePlus-${stage}-Stateful`, { env, n, alertEmail: app.node.tryGetContext("alertEmail") });

new PipelineStack(app, `AcmePlus-${stage}-Pipeline`, {
  env, n,
  bucket: data.bucket, topic: data.topic,
  config: data.config, checks: data.checks, flags: data.flags, registry: data.registry, state: data.state,
});

// The hosted dashboard: only with -c dashboard=open, so `cdk deploy --all` (deploy-dev.yml) and `cdk diff --all`
// (pr.yml) keep seeing exactly 2 stacks. It gets names only (R1): no construct or token from the 2 stacks above.
if (app.node.tryGetContext("dashboard") === "open") {
  const cidrs = String(app.node.tryGetContext("dashboardCidrs") ?? "").split(",").map((c) => c.trim()).filter(Boolean);
  new DashboardStack(app, `AcmePlus-${stage}-Dashboard`, {
    env, n, access: String(app.node.tryGetContext("dashboardAccess") ?? "ip"), cidrs,
    https: String(app.node.tryGetContext("dashboardHttps") ?? "true") !== "false",   // false = v1 plain http
    description: "Acme Plus web dashboard (hosted copy, opened and closed on demand)",
  });
}

// same tags on every resource (Cost Explorer: filter by stage)
Tags.of(app).add("project", "acmeplus");
Tags.of(app).add("stage", stage);
Tags.of(app).add("managed_by", "cdk");
