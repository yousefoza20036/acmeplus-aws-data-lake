/**
 * DASHBOARD STACK — the hosted copy of the web dashboard (dashboard/, Streamlit), OPENED and CLOSED on demand by
 * .github/workflows/dashboard.yml. It exists only with `-c dashboard=open` (bin/acmeplus.ts), so a normal
 * `cdk deploy --all` / `cdk diff --all` never sees it. Closed = this whole stack deleted = nothing running.
 *
 *   https (default):  browser ─https─▶ CloudFront (*.cloudfront.net certificate; ip mode: IP allow-list function)
 *                     ─http + secret header─▶ ALB (accepts ONLY CloudFront's addresses; no header → 403) ─▶ Fargate
 *   https = false:    browser ─http─▶ ALB (port 80 from the allowed IPs, or anyone in public mode) ─▶ Fargate (v1)
 *   own VPC (2 public subnets, NO NAT) · task role: read the lake through Athena (read-only) + its state objects
 *
 * Rules (dashboard/docs/hosting_plan.md): R1 nothing is taken from the other 2 stacks: every lake resource is
 * imported BY NAME from names(stage), so no CloudFormation export is created · R4 no fixed physical names, every
 * resource is deleted with the stack, logs kept 2 weeks · R5 no account IDs / IPs in code: CIDRs come from context.
 */
import * as fs from "fs";
import * as path from "path";
import { CfnOutput, Duration, Fn, RemovalPolicies, Stack, StackProps } from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import { Platform } from "aws-cdk-lib/aws-ecr-assets";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { Names } from "./stateful-stack";

export type DashboardAccess = "ip" | "public";

export const DASHBOARD = {
  port: 8501,
  syncTimeoutSeconds: 900,        // decision 5: the start-up sync is stopped after 15 min (measured: 289 s)
  graceSeconds: 1200,             // decision 5: no health check verdict during the first 20 min
  cpu: 1024, memoryMiB: 2048,     // 1 vCPU / 2 GB
  refreshCooldownSeconds: 1800,   // "Refresh data from Athena": at most every 30 min, for everyone (one data copy)
};

// What the synced views REALLY read (views followed down to tables, Glue catalog): dashboard/hosting/lake_sources.json,
// written by dashboard/hosting/lake_sources.py. The 4 layer folders are granted as a whole (as in v1); any table folder
// outside them is granted folder by folder (e.g. quarantine/users/ for kpi_data_quality, never quarantine/rejected/).
export const LAKE_SOURCES = path.join(__dirname, "..", "..", "dashboard", "hosting", "lake_sources.json");
export const LAYER_FOLDERS = ["gold/", "silver/", "dq/", "reference/"];

export function lakeReads(file = LAKE_SOURCES): { layers: string[]; folders: string[] } {
  const d = JSON.parse(fs.readFileSync(file, "utf8"));
  const layers = [...new Set(Object.values(d.datasets as Record<string, { layers: string[] }>).flatMap((x) => x.layers))].sort();
  const extra = [...new Set(Object.values(d.tables as Record<string, string>))]
    .filter((f) => !LAYER_FOLDERS.some((l) => f.startsWith(l))).sort();
  if (!layers.length || extra.some((f) => !/^[a-z0-9_-]+(\/[a-z0-9_=-]+)+\/$/.test(f))) {
    throw new Error(`${file}: no layers, or a table folder that is not a plain "a/b/" path`);
  }
  return { layers, folders: [...LAYER_FOLDERS, ...extra] };
}

const CIDR = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}\/(3[0-2]|[12]?\d)$/;

/** The allowed CIDRs for a mode, or an Error with a clear message (bad input must never open the dashboard wide). */
export function checkAccess(access: string, cidrs: string[]): string[] {
  if (access === "public") return ["0.0.0.0/0"];
  if (access !== "ip") throw new Error(`dashboardAccess must be "ip" or "public", got "${access}"`);
  if (cidrs.length === 0) throw new Error("ip mode needs at least one CIDR (-c dashboardCidrs=, from the repo variable DASHBOARD_ALLOWED_CIDRS)");
  for (const c of cidrs) {
    if (!CIDR.test(c)) throw new Error(`not an IPv4 CIDR: "${c}" (example: 203.0.113.10/32)`);
    if (c.endsWith("/0")) throw new Error(`"${c}" would open the dashboard to everyone: use access=public on purpose instead`);
  }
  return cidrs;
}

export const ORIGIN_HEADER = "X-Origin-Verify";
export const CDN_COMMENT = "Acme Plus dashboard (AcmePlus-dev-Dashboard), deleted on close";
const CLOUDFRONT_PREFIX_LIST = "com.amazonaws.global.cloudfront.origin-facing";   // AWS-managed, same name everywhere

/** CloudFront Function (viewer request) that lets only the allowed IPv4 CIDRs through; everyone else gets 403. */
export function ipAllowFunctionCode(cidrs: string[]): string {
  const toInt = (ip: string) => ip.split(".").reduce((a, b) => (a * 256) + Number(b), 0);
  const nets = cidrs.map((c) => {
    const [ip, bits] = c.split("/");
    const mask = Number(bits) === 0 ? 0 : (0xffffffff << (32 - Number(bits))) >>> 0;
    return [(toInt(ip) & mask) >>> 0, mask];
  });
  return [
    "// generated by cdk/lib/dashboard-stack.ts from DASHBOARD_ALLOWED_CIDRS",
    `var ALLOWED = ${JSON.stringify(nets)};`,
    "function toInt(ip) { var p = ip.split('.'); if (p.length !== 4) return -1;",
    "  return ((+p[0] * 16777216) + (+p[1] * 65536) + (+p[2] * 256) + (+p[3])) >>> 0; }",
    "function handler(event) {",
    "  var ip = toInt(event.viewer.ip);",
    "  for (var i = 0; i < ALLOWED.length; i++) {",
    "    if (ip >= 0 && ((ip & ALLOWED[i][1]) >>> 0) === ALLOWED[i][0]) return event.request;",
    "  }",
    "  return { statusCode: 403, statusDescription: 'Forbidden' };",
    "}",
  ].join("\n");
}

export interface DashboardProps extends StackProps {
  readonly n: Names;
  readonly access: string;        // "ip" | "public"
  readonly cidrs: string[];       // ip mode only
  readonly https?: boolean;       // default true: CloudFront in front (false = v1, plain http to the ALB)
}

export class DashboardStack extends Stack {
  constructor(scope: Construct, id: string, props: DashboardProps) {
    super(scope, id, props);
    const { n } = props;
    const allowed = checkAccess(props.access, props.cidrs);
    const isPublic = props.access === "public";
    const https = props.https !== false;
    const lake = s3.Bucket.fromBucketName(this, "Lake", n.bucket);               // R1: by NAME, no export
    const statePrefix = `dashboard-state/${n.stage}/`;

    // ── Network: 2 public subnets, no NAT (the task gets a public IP to reach ECR / Athena / S3 / Glue)
    //    AZs listed by name: no lookup, the same template on every PC and in CI.
    const vpc = new ec2.Vpc(this, "Vpc", {
      availabilityZones: [`${this.region}a`, `${this.region}b`],
      natGateways: 0,
      subnetConfiguration: [{ name: "public", subnetType: ec2.SubnetType.PUBLIC, cidrMask: 24 }],
      restrictDefaultSecurityGroup: false,      // the default SG is not used; avoids an extra custom resource
    });
    const albSg = new ec2.SecurityGroup(this, "AlbSg", {
      vpc, allowAllOutbound: false,
      description: https ? "Dashboard ALB: HTTP 80 from CloudFront only"
        : isPublic ? "Dashboard ALB: HTTP 80 from anywhere (public mode)" : "Dashboard ALB: HTTP 80 from the allowed IPs only",
    });
    if (https) {
      // AWS's list of CloudFront addresses, looked up when deploying (synth stays offline; no ID in code or context)
      const prefixList = new cr.AwsCustomResource(this, "CloudFrontPrefixList", {
        onUpdate: {
          service: "EC2", action: "describeManagedPrefixLists",
          parameters: { Filters: [{ Name: "prefix-list-name", Values: [CLOUDFRONT_PREFIX_LIST] }] },
          physicalResourceId: cr.PhysicalResourceId.of(CLOUDFRONT_PREFIX_LIST),
          outputPaths: ["PrefixLists.0.PrefixListId"],
        },
        policy: cr.AwsCustomResourcePolicy.fromSdkCalls({ resources: cr.AwsCustomResourcePolicy.ANY_RESOURCE }),
        installLatestAwsSdk: false,
        logGroup: new logs.LogGroup(this, "PrefixListLookupLogs", { retention: logs.RetentionDays.TWO_WEEKS }),
      });
      albSg.addIngressRule(ec2.Peer.prefixList(prefixList.getResponseField("PrefixLists.0.PrefixListId")),
                           ec2.Port.tcp(80), "CloudFront only");
    } else {
      for (const cidr of allowed) albSg.addIngressRule(ec2.Peer.ipv4(cidr), ec2.Port.tcp(80), isPublic ? "public mode" : "allowed IP");
    }
    const taskSg = new ec2.SecurityGroup(this, "TaskSg", { vpc, allowAllOutbound: true, description: "Dashboard task: 8501 from the ALB only" });
    taskSg.addIngressRule(albSg, ec2.Port.tcp(DASHBOARD.port), "from the ALB only");
    albSg.addEgressRule(taskSg, ec2.Port.tcp(DASHBOARD.port), "to the task only");

    // ── Task role: least privilege on the imported lake resources (nothing else)
    const role = new iam.Role(this, "TaskRole", { assumedBy: new iam.ServicePrincipal("ecs-tasks.amazonaws.com") });
    const reads = lakeReads();
    const dbs = reads.layers.map((l) => n.db(l));                      // today: dq, gold, kpi, silver
    role.addToPolicy(new iam.PolicyStatement({
      sid: "AthenaInOwnWorkgroup",
      actions: ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults",
                "athena:StopQueryExecution", "athena:GetWorkGroup"],
      resources: [this.formatArn({ service: "athena", resource: "workgroup", resourceName: n.workgroup })],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: "GlueCatalogRead",
      actions: ["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables",
                "glue:GetPartition", "glue:GetPartitions", "glue:BatchGetPartition"],
      resources: [
        this.formatArn({ service: "glue", resource: "catalog" }),
        ...dbs.map((d) => this.formatArn({ service: "glue", resource: "database", resourceName: d })),
        ...dbs.map((d) => this.formatArn({ service: "glue", resource: "table", resourceName: `${d}/*` })),
      ],
    }));
    const readPrefixes = reads.folders;
    role.addToPolicy(new iam.PolicyStatement({
      sid: "LakeReadForAthena",
      actions: ["s3:GetObject"],
      resources: readPrefixes.map((p) => lake.arnForObjects(`${p}*`)),
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: "LakeListOwnPrefixes",
      actions: ["s3:ListBucket"],
      resources: [lake.bucketArn],
      conditions: { StringLike: { "s3:prefix": [...readPrefixes, "athena-results/", statePrefix].map((p) => `${p}*`) } },
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: "LakeBucketLocation", actions: ["s3:GetBucketLocation"], resources: [lake.bucketArn],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: "AthenaResults",                     // Athena writes the result files with the caller's rights
      actions: ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"],
      resources: [lake.arnForObjects("athena-results/*")],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      sid: "DashboardState",                    // board, targets, watch rules, saved views (no delete needed)
      actions: ["s3:GetObject", "s3:PutObject"],
      resources: [lake.arnForObjects(`${statePrefix}*`)],
    }));

    // ── Load balancer (+ CloudFront in front of it)
    const alb = new elbv2.ApplicationLoadBalancer(this, "Alb", {
      vpc, internetFacing: true, securityGroup: albSg, idleTimeout: Duration.seconds(300),   // websockets
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
    });
    // The secret that proves a request came through OUR distribution: the random part of this stack's ID
    // (new on every open, never in code, nothing to store). CloudFront adds it; the ALB forwards only with it.
    const originSecret = Fn.select(2, Fn.split("/", this.stackId));
    const listener = alb.addListener("Http", {
      port: 80, protocol: elbv2.ApplicationProtocol.HTTP, open: false,
      defaultAction: https ? elbv2.ListenerAction.fixedResponse(403, { contentType: "text/plain", messageBody: "Forbidden" }) : undefined,
    });
    let cdn: cloudfront.Distribution | undefined;
    if (https) {
      const ipAllow = isPublic ? undefined : new cloudfront.Function(this, "IpAllow", {
        code: cloudfront.FunctionCode.fromInline(ipAllowFunctionCode(allowed)),
        runtime: cloudfront.FunctionRuntime.JS_2_0, comment: "Dashboard: allowed IPs only",
      });
      cdn = new cloudfront.Distribution(this, "Cdn", {
        comment: CDN_COMMENT,
        defaultBehavior: {
          origin: new origins.HttpOrigin(alb.loadBalancerDnsName, {
            protocolPolicy: cloudfront.OriginProtocolPolicy.HTTP_ONLY, httpPort: 80,
            customHeaders: { [ORIGIN_HEADER]: originSecret }, readTimeout: Duration.seconds(60),
          }),
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
          functionAssociations: ipAllow ? [{ function: ipAllow, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST }] : undefined,
        },
        priceClass: cloudfront.PriceClass.PRICE_CLASS_100,
        httpVersion: cloudfront.HttpVersion.HTTP2,
        enableIpv6: false,                      // viewers come over IPv4, so the IPv4 allow-list sees their address
        enableLogging: false,
      });
    }
    const publicUrl = cdn ? `https://${cdn.distributionDomainName}` : `http://${alb.loadBalancerDnsName}`;

    // ── Container: the image is built from the repo root with dashboard/Dockerfile (.dockerignore = allow-list)
    const logGroup = new logs.LogGroup(this, "Logs", { retention: logs.RetentionDays.TWO_WEEKS });
    const task = new ecs.FargateTaskDefinition(this, "Task", {
      cpu: DASHBOARD.cpu, memoryLimitMiB: DASHBOARD.memoryMiB, taskRole: role,
      runtimePlatform: { cpuArchitecture: ecs.CpuArchitecture.X86_64, operatingSystemFamily: ecs.OperatingSystemFamily.LINUX },
    });
    task.addContainer("App", {
      image: ecs.ContainerImage.fromAsset(path.join(__dirname, "..", ".."), {
        file: "dashboard/Dockerfile", platform: Platform.LINUX_AMD64,
      }),
      portMappings: [{ containerPort: DASHBOARD.port }],
      logging: ecs.LogDrivers.awsLogs({ streamPrefix: "dashboard", logGroup }),
      environment: {
        DASHBOARD_HOSTED: "1",
        DASHBOARD_STATE_S3: `s3://${n.bucket}/${statePrefix}`,
        DASHBOARD_ALLOW_REFRESH: "1",                       // shown in both modes: one at a time + cooldown (app)
        DASHBOARD_REFRESH_COOLDOWN: String(DASHBOARD.refreshCooldownSeconds),
        DASHBOARD_SYNC_TIMEOUT: String(DASHBOARD.syncTimeoutSeconds),
        ...(cdn ? { DASHBOARD_PUBLIC_URL: publicUrl } : {}),     // Streamlit's allowed origin behind CloudFront
      },
    });

    // ── Service
    const cluster = new ecs.Cluster(this, "Cluster", { vpc, containerInsightsV2: ecs.ContainerInsights.DISABLED });
    const service = new ecs.FargateService(this, "Service", {
      cluster, taskDefinition: task, desiredCount: 1, minHealthyPercent: 0, maxHealthyPercent: 200,
      circuitBreaker: { rollback: true }, assignPublicIp: true, securityGroups: [taskSg],
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      healthCheckGracePeriod: Duration.seconds(DASHBOARD.graceSeconds),
    });
    listener.addTargets("App", {
      port: DASHBOARD.port, protocol: elbv2.ApplicationProtocol.HTTP, targets: [service],
      ...(https ? { priority: 1, conditions: [elbv2.ListenerCondition.httpHeader(ORIGIN_HEADER, [originSecret])] } : {}),
      deregistrationDelay: Duration.seconds(10),
      healthCheck: { path: "/_stcore/health", healthyThresholdCount: 2, interval: Duration.seconds(15) },
    });

    // R4: everything in this stack is deleted with it (the log group would otherwise be kept)
    RemovalPolicies.of(this).destroy();

    new CfnOutput(this, "DashboardUrl", { value: publicUrl, description: "Open in a browser" });
    new CfnOutput(this, "DashboardAccess", {   // the IPs themselves are not printed (they would end up in job logs)
      value: isPublic ? "public (no login: anyone with the URL)" : `ip (${allowed.length} allowed address range(s))`,
    });
  }
}
