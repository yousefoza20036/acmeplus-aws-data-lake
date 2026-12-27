/**
 * PIPELINE STACK — the "logic box": everything that processes data. Safe to change and redeploy any time.
 *
 *   A) INGEST         landing/ → rule ① → gatekeeper Lambda → bronze/ + registry (or quarantine + e-mail)
 *   B) PROCESSING     Glue role · CSV classifier · 2 crawlers · 3 jobs (generic silver, gold star, DQ engine)
 *   C) ORCHESTRATION  Step Functions dl-pipeline · daily scheduler · Glue job alarm (rule ③)
 *   D) GITHUB RUN     role acmeplus-github-run-<stage> for .github/workflows/run-pipeline.yml (start + watch a run,
 *                     upload generated test data). Exactly 4 permissions, only from the GitHub environment <stage>.
 */
import * as fs from "fs";
import * as path from "path";
import { Annotations, CfnOutput, Duration, RemovalPolicy, Stack, StackProps, TimeZone } from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as events from "aws-cdk-lib/aws-events";
import * as targets from "aws-cdk-lib/aws-events-targets";
import * as glue from "aws-cdk-lib/aws-glue";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as scheduler from "aws-cdk-lib/aws-scheduler";
import * as schedTargets from "aws-cdk-lib/aws-scheduler-targets";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sns from "aws-cdk-lib/aws-sns";
import { Construct } from "constructs";
import { Names } from "./stateful-stack";

export interface PipelineProps extends StackProps {
  readonly n: Names;
  // everything below comes from the stateful stack
  readonly bucket: s3.IBucket; readonly topic: sns.ITopic;
  readonly config: dynamodb.ITable; readonly checks: dynamodb.ITable; readonly flags: dynamodb.ITable;
  readonly registry: dynamodb.ITable; readonly state: dynamodb.ITable;
}

const asset = (...p: string[]) => path.join(__dirname, "..", "assets", ...p);

export class PipelineStack extends Stack {
  constructor(scope: Construct, id: string, props: PipelineProps) {
    super(scope, id, props);
    const { n, bucket, topic, config, checks, flags, registry, state } = props;
    const lake = `s3://${bucket.bucketName}`;

    // ═════════════════════════════════════════════ A) INGEST
    const gkName = n.res(`${n.client}-gatekeeper`);
    const gatekeeper = new lambda.Function(this, "Gatekeeper", {                        // L2
      functionName: gkName,
      runtime: lambda.Runtime.PYTHON_3_12,
      handler: "dl_gatekeeper.lambda_handler",
      code: lambda.Code.fromAsset(asset("lambda")),
      timeout: Duration.seconds(30),
      memorySize: 128,
      environment: { CLIENT: n.client, TOPIC_ARN: topic.topicArn, CONFIG_TABLE: config.tableName, REGISTRY_TABLE: registry.tableName },
      logGroup: new logs.LogGroup(this, "GatekeeperLogs", { logGroupName: `/aws/lambda/${gkName}`, retention: logs.RetentionDays.TWO_MONTHS }),
    });
    // Least privilege with L2 grants (prod uses PowerUserAccess + hand-written policies)
    bucket.grantRead(gatekeeper, "landing/*");
    bucket.grantDelete(gatekeeper, "landing/*");
    bucket.grantReadWrite(gatekeeper, "bronze/*");
    bucket.grantPut(gatekeeper, "quarantine/rejected/*");
    config.grantReadData(gatekeeper);
    registry.grant(gatekeeper, "dynamodb:PutItem", "dynamodb:DeleteItem", "dynamodb:GetItem");
    topic.grantPublish(gatekeeper);

    // Rule ①: new object under landing/bronze/ → gatekeeper
    new events.Rule(this, "LandingNewFile", {                                           // L2
      ruleName: n.res(`${n.client}-landing-new-file`),
      eventPattern: {
        source: ["aws.s3"], detailType: ["Object Created"],
        detail: { bucket: { name: [bucket.bucketName] }, object: { key: [{ prefix: "landing/bronze/" }] } },
      },
      targets: [new targets.LambdaFunction(gatekeeper)],
    });

    // ═════════════════════════════════════════════ B) PROCESSING (Glue)
    const glueRole = new iam.Role(this, "GlueRole", {                                   // L2
      roleName: n.res("AcmePlusGlueRole"),
      assumedBy: new iam.ServicePrincipal("glue.amazonaws.com"),
      managedPolicies: [iam.ManagedPolicy.fromAwsManagedPolicyName("service-role/AWSGlueServiceRole")],
    });
    bucket.grantReadWrite(glueRole);
    for (const t of [config, checks, flags]) t.grantReadData(glueRole);
    state.grant(glueRole, "dynamodb:UpdateItem");                                       // DQ engine writes the run summary
    glueRole.addToPolicy(new iam.PolicyStatement({
      actions: ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:GetWorkGroup", "athena:StopQueryExecution"],
      resources: [this.formatArn({ service: "athena", resource: "workgroup", resourceName: n.workgroup })],
    }));

    // Crawlers + classifier: L1 (no L2 exists yet). Settings copied from prod (inventory.json)
    const classifier = new glue.CfnClassifier(this, "CsvHeader", {
      csvClassifier: { name: n.res(`${n.client}-csv-header`), containsHeader: "PRESENT", delimiter: ",", quoteSymbol: "\"" },
    });
    // 14.4: the CSV classifier must NOT see JSON folders. On a fresh lake it "matched" JSON lines (they contain commas)
    // and built tables with columns like `event_ts": "2026-07-01…`. Prod never showed it: its JSON tables existed
    // before the classifier was added. So CSV folders and JSON folders get separate crawlers.
    const crawler = (id: string, name: string, folders: string[], csv: boolean) => {
      new glue.CfnCrawler(this, id, {
        name, role: glueRole.roleArn, databaseName: n.db("bronze"),
        targets: { s3Targets: folders.map((f) => ({ path: `${lake}/bronze/${f}/` })) },
        classifiers: csv ? [classifier.ref] : undefined,
        recrawlPolicy: { recrawlBehavior: "CRAWL_EVERYTHING" },
        schemaChangePolicy: { updateBehavior: "UPDATE_IN_DATABASE", deleteBehavior: "DEPRECATE_IN_DATABASE" },
        configuration: JSON.stringify({ Version: 1.0, CrawlerOutput: { Partitions: { AddOrUpdateBehavior: "InheritFromTable" } },
                                        Grouping: { TableGroupingPolicy: "CombineCompatibleSchemas" } }),
      });
      return name;
    };
    const crawlerNames = [
      crawler("BronzeCrawler", n.res(`${n.client}-bronze-crawler`), ["plans", "payments"], true),                      // CSV
      crawler("BronzeJsonCrawler", n.res(`${n.client}-bronze-json-crawler`), ["subscription_events", "usage_events"], false), // JSON
      crawler("BronzeUsersCrawler", n.res(`${n.client}-bronze-users-crawler`), ["users"], true),                       // CSV
    ];

    // Jobs: L2. Same arguments as prod; temp files + Spark UI logs move into the lake bucket.
    const script = (file: string) => glue.Code.fromAsset(asset("scripts", file));
    const common = {
      "--enable-glue-datacatalog": "", "--enable-job-insights": "true", "--job-language": "python",
      "--conf": "spark.eventLog.rolling.enabled=true --conf spark.sql.catalog.glue_catalog.glue.skip-name-validation=true",
      "--TempDir": `${lake}/glue/temp/`, "--job-bookmark-option": "job-bookmark-disable",
    };
    const spark = {
      role: glueRole, maxRetries: 0, continuousLogging: { enabled: true }, enableMetrics: true, enableObservabilityMetrics: true,
      sparkUI: { bucket, prefix: "/glue/spark-logs" },
    };
    const silver = new glue.PySparkEtlJob(this, "SilverGeneric", {
      ...spark, jobName: n.res("dl-silver-generic"), script: script("dl_silver_generic.py"),
      glueVersion: glue.GlueVersion.V6_0, workerConfiguration: { workerType: glue.WorkerType.G_1X, numberOfWorkers: 2 },
      maxConcurrentRuns: 8, timeout: Duration.minutes(60),                                // 4 datasets at once + room
      defaultArguments: { ...common, "--config_table": config.tableName },
    });
    const gold = new glue.PySparkEtlJob(this, "GoldStar", {
      ...spark, jobName: n.res(`${n.client}-gold-star`), script: script("acmeplus_gold_star.py"),
      glueVersion: glue.GlueVersion.V5_1, workerConfiguration: { workerType: glue.WorkerType.G_1X, numberOfWorkers: 10 },
      maxConcurrentRuns: 1, timeout: Duration.minutes(40),
      defaultArguments: { ...common, "--datalake-formats": "iceberg", "--enable-auto-scaling": "true",
                          "--lake_bucket": bucket.bucketName, "--db_suffix": n.under },
    });
    const dq = new glue.PythonShellJob(this, "DqEngine", {
      jobName: n.res("dl-dq-engine"), role: glueRole, script: script("dl_dq_engine.py"),
      pythonVersion: glue.PythonVersion.THREE_NINE, maxCapacity: glue.MaxCapacity.DPU_1_16TH,
      maxConcurrentRuns: 4, maxRetries: 0, timeout: Duration.minutes(20), continuousLogging: { enabled: false },
      defaultArguments: { "--client": n.client, "--run_id": "manual", "--table_suffix": n.under },
    });
    for (const j of [silver, gold]) Annotations.of(j).acknowledgeWarning(
      "@aws-cdk/aws-glue-alpha:unencryptedContinuousLogging", "same as prod; KMS log encryption is a later hardening step");
    const jobs = [silver, gold, dq];

    // ═════════════════════════════════════════════ C) ORCHESTRATION
    // The exact Phase 13 state machine; only the 3 table names it calls directly are swapped for the copy's.
    let asl = fs.readFileSync(asset("dl_pipeline.asl.json"), "utf8");
    for (const base of ["dl_etl_config", "dl_file_registry", "dl_pipeline_state"]) {
      asl = asl.split(`"TableName": "${base}"`).join(`"TableName": "${n.table(base)}"`);
    }
    const leftover = [...asl.matchAll(/"TableName": "([a-z_]+)"/g)].map((m) => m[1]).filter((t) => !t.endsWith(n.under));
    if (leftover.length) throw new Error(`state machine still names prod tables: ${leftover}`);   // never touch prod by mistake

    const smName = n.res("dl-pipeline");
    const stateMachine = new sfn.StateMachine(this, "Pipeline", {                       // L2
      stateMachineName: smName,
      stateMachineType: sfn.StateMachineType.STANDARD,
      definitionBody: sfn.DefinitionBody.fromString(asl),
      logs: {
        destination: new logs.LogGroup(this, "PipelineLogs", {
          logGroupName: `/aws/vendedlogs/states/${smName}`, retention: logs.RetentionDays.TWO_MONTHS, removalPolicy: RemovalPolicy.DESTROY }),
        level: sfn.LogLevel.ERROR, includeExecutionData: false,
      },
    });
    const sm = stateMachine.role;   // same permissions as prod dl-pipeline-sfn-role, written as grants
    config.grant(sm, "dynamodb:GetItem");
    registry.grant(sm, "dynamodb:Query", "dynamodb:UpdateItem");                       // also covers the "pending" index
    state.grant(sm, "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem");
    bucket.grantPut(sm, "pipeline/manifests/*");
    sm.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"], resources: jobs.map((j) => j.jobArn),
    }));
    sm.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["glue:StartCrawler", "glue:GetCrawler"],
      resources: crawlerNames.map((c) => this.formatArn({ service: "glue", resource: "crawler", resourceName: c })),
    }));
    topic.grantPublish(sm);

    // Daily scheduler (L2): 10:00 Cairo all year — Africa/Cairo follows summer time (prod's cron(0 8) UTC does not).
    // Created DISABLED: the copy is started by hand in the proof; -c scheduleEnabled=true switches it on.
    new scheduler.Schedule(this, "Daily", {
      scheduleName: n.res(`dl-pipeline-${n.client}`),
      schedule: scheduler.ScheduleExpression.cron({ minute: "0", hour: "10", timeZone: TimeZone.AFRICA_CAIRO }),
      target: new schedTargets.StepFunctionsStartExecution(stateMachine, {
        input: scheduler.ScheduleTargetInput.fromObject({ client: n.client }), retryAttempts: 2, maxEventAge: Duration.minutes(5),
      }),
      enabled: this.node.tryGetContext("scheduleEnabled") === "true",
    });

    // Rule ③: any of the 3 jobs FAILED / TIMEOUT / STOPPED → e-mail
    // (prod's rule only matches names starting with "acmeplus-", so the dl- jobs are missed there)
    const f = events.EventField;
    new events.Rule(this, "GlueJobAlert", {
      ruleName: n.res(`${n.client}-glue-job-alert`),
      eventPattern: { source: ["aws.glue"], detailType: ["Glue Job State Change"],
                      detail: { jobName: jobs.map((j) => j.jobName), state: ["FAILED", "TIMEOUT", "STOPPED"] } },
      targets: [new targets.SnsTopic(topic, { message: events.RuleTargetInput.fromText(
        `Acme Plus (${n.stage}) alert: Glue job ${f.fromPath("$.detail.jobName")} ended ${f.fromPath("$.detail.state")} at ` +
        `${f.fromPath("$.time")}. Run: ${f.fromPath("$.detail.jobRunId")}. Message: ${f.fromPath("$.detail.message")}` +
        ` Open the run: https://${this.region}.console.aws.amazon.com/gluestudio/home?region=${this.region}` +
        `#/job/${f.fromPath("$.detail.jobName")}/run/${f.fromPath("$.detail.jobRunId")}`) })],
    });

    // ═════════════════════════════════════════════ D) GITHUB RUN (run-pipeline.yml)
    // Trusted by the EXISTING GitHub OIDC provider (imported, never created) and only from the GitHub environment
    // <stage>: both subject formats (docs/oidc-setup.md), listed in cdk.json "githubRunSubjects". The deploy role
    // acmeplus-github-deploy-dev is not touched (it is made by hand, see docs/oidc-setup.md).
    const subjects: string[] = this.node.tryGetContext("githubRunSubjects") ?? [];
    if (!subjects.length || subjects.some((s) => !s.startsWith("repo:") || !s.endsWith(`:environment:${n.stage}`))) {
      throw new Error(`cdk.json "githubRunSubjects": GitHub subjects for environment ${n.stage} only`);
    }
    const oidc = "token.actions.githubusercontent.com";
    const github = iam.OpenIdConnectProvider.fromOpenIdConnectProviderArn(this, "GitHubOidc",
      `arn:${this.partition}:iam::${this.account}:oidc-provider/${oidc}`);
    const runRole = new iam.Role(this, "GitHubRunRole", {
      roleName: n.res(`${n.client}-github-run`),
      description: `GitHub Actions run-pipeline.yml (environment ${n.stage}): start and watch ${smName}, upload test data`,
      assumedBy: new iam.OpenIdConnectPrincipal(github, {
        StringEquals: { [`${oidc}:aud`]: "sts.amazonaws.com", [`${oidc}:sub`]: subjects },
      }),
      maxSessionDuration: Duration.hours(3),     // generating data + a long pipeline run fit in one login
    });
    // Grants ONLY, nothing else. S3 by NAME (no new cross-stack reference) and with exact actions: the bucket's own
    // grantPut / grantRead would add List*, GetBucket*, PutObjectTagging…
    stateMachine.grantStartExecution(runRole);
    stateMachine.grantExecution(runRole, "states:DescribeExecution");
    const lakeByName = s3.Bucket.fromBucketName(this, "LakeByName", n.bucket);
    iam.Grant.addToPrincipal({ grantee: runRole, actions: ["s3:PutObject"],
                               resourceArns: [lakeByName.arnForObjects("landing/*")] });                 // generated files
    iam.Grant.addToPrincipal({ grantee: runRole, actions: ["s3:GetObject", "s3:PutObject"],
                               resourceArns: [lakeByName.arnForObjects("pipeline/generator/*")] });      // its checkpoint
    new CfnOutput(this, "GitHubRunRoleArn", { value: runRole.roleArn });
  }
}
