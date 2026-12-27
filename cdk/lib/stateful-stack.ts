/**
 * STATEFUL STACK — the "data box": everything that holds data or rules.
 * Changes rarely. In prod it would get termination protection and RETAIN on every resource.
 *
 *   S3 bucket · 6 Glue databases · 3 reference tables · Athena workgroup · SNS alerts topic · 5 DynamoDB tables
 */
import * as path from "path";
import { Duration, RemovalPolicy, Stack, StackProps } from "aws-cdk-lib";
import * as athena from "aws-cdk-lib/aws-athena";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as glue from "aws-cdk-lib/aws-glue";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as sns from "aws-cdk-lib/aws-sns";
import * as subs from "aws-cdk-lib/aws-sns-subscriptions";
import { Construct } from "constructs";

// ───────────────────────────────────────────────────────────── 1) NAMES (one place for every name)
// prod names = Phase 0-13 (built by hand). The copy adds "-dev" (S3, Glue jobs, Lambda…) or "_dev" (tables, databases).
export interface Names {
  readonly stage: string; readonly client: string; readonly dash: string; readonly under: string;
  readonly bucket: string; readonly workgroup: string;
  readonly table: (base: string) => string;   // dl_etl_config      -> dl_etl_config_dev
  readonly db: (layer: string) => string;     // gold               -> acmeplus_gold_dev
  readonly res: (base: string) => string;     // dl-silver-generic  -> dl-silver-generic-dev
}
export function names(stage: string, client = "acmeplus"): Names {
  if (stage === "prod") throw new Error("prod is still managed by the Phase 13 scripts; Phase 14 deploys a copy (-c stage=dev)");
  const dash = `-${stage}`, under = `_${stage}`;
  return {
    stage, client, dash, under,
    bucket: `acmeplus-lake-oza-2026${dash}`, workgroup: `${client}${dash}`,
    table: (b) => `${b}${under}`, db: (l) => `${client}_${l}${under}`, res: (b) => `${b}${dash}`,
  };
}

// ───────────────────────────────────────────────────────────── 2) OUR L3 CONSTRUCT: DlTable
// One line = a DynamoDB table with the lake's house rules (on-demand, PITR, string keys, optional TTL + sparse index).
export interface DlTableProps {
  readonly tableName: string; readonly partitionKey: string; readonly sortKey?: string; readonly ttlAttribute?: string;
  readonly sparseIndex?: { name: string; partitionKey: string; sortKey?: string };
  readonly protect: boolean;   // prod: true (never lose the rule book) · a copy: false so `cdk destroy` can clean up
}
export class DlTable extends Construct {
  readonly table: dynamodb.Table;
  constructor(scope: Construct, id: string, p: DlTableProps) {
    super(scope, id);
    const S = dynamodb.AttributeType.STRING;
    this.table = new dynamodb.Table(this, "Table", {                                   // L2 inside our L3
      tableName: p.tableName,
      partitionKey: { name: p.partitionKey, type: S },
      sortKey: p.sortKey ? { name: p.sortKey, type: S } : undefined,
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: p.protect,
      removalPolicy: p.protect ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
      timeToLiveAttribute: p.ttlAttribute,
    });
    if (p.sparseIndex) {
      this.table.addGlobalSecondaryIndex({
        indexName: p.sparseIndex.name,
        partitionKey: { name: p.sparseIndex.partitionKey, type: S },
        sortKey: p.sparseIndex.sortKey ? { name: p.sparseIndex.sortKey, type: S } : undefined,
        projectionType: dynamodb.ProjectionType.ALL,
      });
    }
  }
}

// ───────────────────────────────────────────────────────────── 3) THE STACK
export interface StatefulProps extends StackProps { readonly n: Names; readonly alertEmail?: string }

export class StatefulStack extends Stack {
  // what the pipeline stack needs from this box
  readonly bucket: s3.Bucket;
  readonly topic: sns.Topic;
  readonly config: dynamodb.Table;
  readonly checks: dynamodb.Table;
  readonly flags: dynamodb.Table;
  readonly registry: dynamodb.Table;
  readonly state: dynamodb.Table;

  constructor(scope: Construct, id: string, props: StatefulProps) {
    super(scope, id, props);
    const n = props.n;
    const protect = false;   // a copy can be destroyed; prod keeps deletion protection

    // ── S3 lake bucket (L2) — same rules as prod: SSE-S3, HTTPS only, no public access, Athena results kept 7 days.
    //    eventBridgeEnabled: S3 tells EventBridge about new files (the gatekeeper listens to that).
    this.bucket = new s3.Bucket(this, "Lake", {
      bucketName: n.bucket,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      eventBridgeEnabled: true,
      lifecycleRules: [{ id: "athena-results-7d", prefix: "athena-results/", expiration: Duration.days(7) }],
      removalPolicy: RemovalPolicy.DESTROY,   // copy only: `cdk destroy` empties and deletes it
      autoDeleteObjects: true,
    });

    // ── Glue databases (L2) — prod: acmeplus_bronze … acmeplus_audit
    const dbs: Record<string, glue.Database> = {};
    for (const layer of ["bronze", "silver", "gold", "dq", "kpi", "audit"]) {
      dbs[layer] = new glue.Database(this, `Db-${layer}`, {
        databaseName: n.db(layer),
        locationUri: layer === "dq" ? this.bucket.s3UrlForObject("dq/") : undefined,
      });
    }

    // ── Reference CSVs uploaded to reference/<table>/ + their tables in the kpi database (L2)
    //    (the DQ consistency checks join VAT, partner share and business line to payments)
    new s3deploy.BucketDeployment(this, "ReferenceFiles", {
      sources: [s3deploy.Source.asset(path.join(__dirname, "..", "assets", "reference"))],
      destinationBucket: this.bucket, destinationKeyPrefix: "reference/", prune: false,
    });
    const str = glue.Schema.STRING, dbl = glue.Schema.DOUBLE;
    const refs: Record<string, glue.Column[]> = {
      ref_vat_by_country: [{ name: "country", type: str }, { name: "vat_rate", type: dbl }],
      ref_partner_share_by_method: [{ name: "method", type: str }, { name: "partner_type", type: str }, { name: "partner_share", type: dbl }],
      ref_business_line_by_plan: [{ name: "plan_id", type: str }, { name: "business_line", type: str }, { name: "merchant_share", type: dbl }],
    };
    for (const [tableName, columns] of Object.entries(refs)) {
      new glue.S3Table(this, tableName, {
        database: dbs.kpi, tableName, columns, dataFormat: glue.DataFormat.CSV,
        storage: glue.S3TableStorage.fromBucket(this.bucket), s3Prefix: `reference/${tableName}/`,
        parameters: { "skip.header.line.count": "1" },
      });
    }

    // ── Athena workgroup (L1 — there is no L2 for Athena): results forced into this bucket, encrypted (like prod "primary")
    new athena.CfnWorkGroup(this, "Workgroup", {
      name: n.workgroup,
      recursiveDeleteOption: true,
      workGroupConfiguration: {
        enforceWorkGroupConfiguration: true,
        publishCloudWatchMetricsEnabled: true,
        engineVersion: { selectedEngineVersion: "AUTO" },
        resultConfiguration: {
          outputLocation: this.bucket.s3UrlForObject("athena-results/"),
          encryptionConfiguration: { encryptionOption: "SSE_S3" },
        },
      },
    });

    // ── SNS alerts topic (L2) + your e-mail if given (-c alertEmail=…; AWS mails you a "confirm" link first)
    this.topic = new sns.Topic(this, "Alerts", { topicName: n.res(`${n.client}-alerts`) });
    if (props.alertEmail) this.topic.addSubscription(new subs.EmailSubscription(props.alertEmail));

    // ── The rule book: 5 DynamoDB tables, each one line thanks to our L3 DlTable
    this.config = new DlTable(this, "EtlConfig", { tableName: n.table("dl_etl_config"), partitionKey: "client", sortKey: "config_key", protect }).table;
    this.checks = new DlTable(this, "DqChecks", { tableName: n.table("dl_dq_checks"), partitionKey: "client", sortKey: "check_id", protect }).table;
    this.flags = new DlTable(this, "DqFlags", { tableName: n.table("dl_dq_flag_queries"), partitionKey: "client", sortKey: "flag_id", protect }).table;
    this.registry = new DlTable(this, "FileRegistry", {
      tableName: n.table("dl_file_registry"), partitionKey: "file_key", ttlAttribute: "expires_at", protect,
      sparseIndex: { name: "pending", partitionKey: "pending_client", sortKey: "received_at" },
    }).table;
    this.state = new DlTable(this, "PipelineState", { tableName: n.table("dl_pipeline_state"), partitionKey: "pipeline", sortKey: "run_id", protect }).table;
  }
}
