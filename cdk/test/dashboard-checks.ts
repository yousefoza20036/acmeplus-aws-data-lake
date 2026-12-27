/**
 * Checks of the hosted-dashboard rules on synth outputs (no AWS needed). Used by pr.yml and by hand:
 *
 *   npx cdk synth -q -o /tmp/plain
 *   npx cdk synth -q -o /tmp/open -c dashboard=open -c dashboardAccess=ip -c dashboardCidrs=203.0.113.10/32
 *   npx ts-node test/dashboard-checks.ts /tmp/plain /tmp/open https-ip 203.0.113.10/32
 *
 * mode: https-ip | https-public (CloudFront in front, the default) · http-ip | http-public (-c dashboardHttps=false)
 * R1 the 2 existing templates are byte-identical with and without the flag, and the Dashboard template imports nothing
 * R2 2 stacks without the flag, 3 with it · R3 no NAT, task reachable only from the ALB, ALB only from CloudFront (https)
 * R4 no fixed names, no Retain · R5 no account IDs in code · lake: the task role covers every database and table folder
 * the synced views read (dashboard/hosting/lake_sources.json) · https: CloudFront settings, secret header, ip function.
 */
import * as fs from "fs";
import * as path from "path";
import * as vm from "vm";

const [plainDir, openDir, mode, cidrArg] = process.argv.slice(2);
const MODES = ["https-ip", "https-public", "http-ip", "http-public"];
if (!plainDir || !openDir || !MODES.includes(mode) || (mode.endsWith("-ip") && !cidrArg)) {
  console.error(`usage: dashboard-checks.ts <synth without flag> <synth with dashboard=open> <${MODES.join("|")}> [cidrs]`);
  process.exit(2);
}
const https = mode.startsWith("https"), isPublic = mode.endsWith("public");
const expectedCidrs = isPublic ? ["0.0.0.0/0"] : cidrArg.split(",").map((c) => c.trim()).sort();
let failures = 0;
const ok = (cond: boolean, msg: string) => {
  console.log(`${cond ? "PASS" : "FAIL"}  ${msg}`);
  if (!cond) failures++;
};
const templates = (dir: string) => fs.readdirSync(dir).filter((f) => f.endsWith(".template.json")).sort();
type Res = { Type: string; Properties?: any; DeletionPolicy?: string };
const J = (x: unknown) => JSON.stringify(x);
console.log(`mode: ${mode}`);

// ── R2 stack count
const plain = templates(plainDir), open = templates(openDir);
ok(plain.length === 2 && plain.every((t) => /-(Stateful|Pipeline)\.template\.json$/.test(t)), `without the flag: 2 stacks (${plain.join(", ")})`);
ok(open.length === 3, `with dashboard=open: 3 stacks (${open.join(", ")})`);
const dashFile = open.find((t) => t.endsWith("-Dashboard.template.json"));
if (!dashFile) { console.error("FAIL  no Dashboard template"); process.exit(1); }

// ── R1 byte-identical + no imports
for (const t of plain) {
  const a = fs.readFileSync(path.join(plainDir, t)), b = fs.readFileSync(path.join(openDir, t));
  ok(a.equals(b), `R1 ${t} is byte-identical with and without the flag`);
}
const text = fs.readFileSync(path.join(openDir, dashFile), "utf8");
const tpl = JSON.parse(text);
const res: Record<string, Res> = tpl.Resources;
const byType = (type: string) => Object.entries(res).filter(([, r]) => r.Type === type);
ok(!text.includes("Fn::ImportValue"), "R1 the Dashboard template imports nothing from other stacks (no Fn::ImportValue)");
ok(!plain.some((t) => fs.readFileSync(path.join(openDir, t), "utf8").includes("Dashboard")), "R1 the 2 stacks never mention the Dashboard");

// ── R3 network
ok(byType("AWS::EC2::NatGateway").length === 0, `R3 NAT gateways: ${byType("AWS::EC2::NatGateway").length}`);
ok(byType("AWS::EC2::EIP").length === 0, "R3 no Elastic IPs");
const subnets = byType("AWS::EC2::Subnet");
ok(subnets.length === 2 && subnets.every(([, r]) => r.Properties.MapPublicIpOnLaunch === true), `R3 2 public subnets (${subnets.length})`);
const sgs = byType("AWS::EC2::SecurityGroup");
const albSg = sgs.find(([id]) => id.startsWith("AlbSg"));
const taskSg = sgs.find(([id]) => id.startsWith("TaskSg"));
ok(!!albSg && !!taskSg, "security groups found: ALB + task");
// inline rules + separate SecurityGroupIngress resources (CDK writes a rule separately when its source is a token,
// e.g. the prefix list ID only known at deploy time)
const albIngress = [
  ...((albSg?.[1].Properties.SecurityGroupIngress ?? []) as any[]),
  ...byType("AWS::EC2::SecurityGroupIngress").filter(([, r]) => J(r.Properties.GroupId).includes(`"${albSg?.[0]}"`)).map(([, r]) => r.Properties),
];
if (https) {
  ok(albIngress.length === 1 && !albIngress[0].CidrIp && !!albIngress[0].SourcePrefixListId &&
     albIngress[0].FromPort === 80 && albIngress[0].ToPort === 80 && J(albIngress[0].SourcePrefixListId).includes("CloudFrontPrefixList"),
     "R3 ALB inbound: port 80 ONLY from the CloudFront prefix list (no IP ranges)");
  const lookup = Object.values(res).find((r) => r.Type === "Custom::AWS" && J(r.Properties).includes("cloudfront.origin-facing"));
  ok(!!lookup && J(lookup.Properties).includes("describeManagedPrefixLists"), "R3 the prefix list is looked up at deploy time (com.amazonaws.global.cloudfront.origin-facing)");
} else {
  const albCidrs = albIngress.map((r) => r.CidrIp).sort();
  ok(J(albCidrs) === J(expectedCidrs) && albIngress.every((r) => r.FromPort === 80 && r.ToPort === 80),
     `R3 ALB inbound: port 80 from ${albCidrs.join(", ")} only`);
}
const taskInline = (taskSg?.[1].Properties.SecurityGroupIngress ?? []) as any[];
const taskRules = byType("AWS::EC2::SecurityGroupIngress").filter(([, r]) => J(r.Properties.GroupId).includes(taskSg![0]));
ok(taskInline.length === 0 && taskRules.length === 1 && taskRules.every(([, r]) =>
  r.Properties.FromPort === 8501 && r.Properties.ToPort === 8501 && J(r.Properties.SourceSecurityGroupId).includes(albSg![0])),
  `R3 task inbound: 8501 from the ALB security group only (${taskRules.length} rule)`);
const svc = byType("AWS::ECS::Service")[0]?.[1].Properties;
ok(svc?.NetworkConfiguration?.AwsvpcConfiguration?.AssignPublicIp === "ENABLED", "R3 task in a public subnet with a public IP (ECR pull without NAT)");

// ── R4 names + deletion
const named: Record<string, string> = {
  "AWS::ElasticLoadBalancingV2::LoadBalancer": "Name", "AWS::ElasticLoadBalancingV2::TargetGroup": "Name",
  "AWS::EC2::SecurityGroup": "GroupName", "AWS::ECS::Cluster": "ClusterName", "AWS::ECS::Service": "ServiceName",
  "AWS::Logs::LogGroup": "LogGroupName", "AWS::IAM::Role": "RoleName", "AWS::Lambda::Function": "FunctionName",
};
const fixed = Object.entries(res).filter(([, r]) => named[r.Type] && r.Properties?.[named[r.Type]] !== undefined).map(([id]) => id);
ok(fixed.length === 0, `R4 no fixed physical names${fixed.length ? ": " + fixed.join(", ") : ""}`);
const kept = Object.entries(res).filter(([, r]) => r.DeletionPolicy && r.DeletionPolicy !== "Delete").map(([id]) => id);
ok(kept.length === 0, `R4 every resource is deleted with the stack${kept.length ? " (kept: " + kept.join(", ") + ")" : ""}`);
const lgs = byType("AWS::Logs::LogGroup");
ok(lgs.length >= 1 && lgs.every(([, r]) => r.Properties.RetentionInDays === 14 && r.DeletionPolicy === "Delete"),
   `R4 log groups (${lgs.length}): 2 weeks, deleted with the stack`);

// ── ALB, listener, health check, service
const lb = byType("AWS::ElasticLoadBalancingV2::LoadBalancer")[0]?.[1].Properties;
const idle = (lb?.LoadBalancerAttributes ?? []).find((a: any) => a.Key === "idle_timeout.timeout_seconds")?.Value;
ok(lb?.Scheme === "internet-facing" && idle === "300", `ALB internet-facing, idle timeout ${idle} s`);
const lis = byType("AWS::ElasticLoadBalancingV2::Listener")[0]?.[1].Properties;
const rules = byType("AWS::ElasticLoadBalancingV2::ListenerRule");
if (https) {
  ok(lis?.Port === 80 && lis?.DefaultActions?.[0]?.Type === "fixed-response" && lis?.DefaultActions?.[0]?.FixedResponseConfig?.StatusCode === "403",
     "listener HTTP 80: default = fixed 403 (no secret header, no app)");
  const rule = rules[0]?.[1].Properties;
  const cond = rule?.Conditions?.[0];
  ok(rules.length === 1 && rule?.Actions?.[0]?.Type === "forward" && cond?.Field === "http-header" &&
     cond?.HttpHeaderConfig?.HttpHeaderName === "X-Origin-Verify" && J(cond?.HttpHeaderConfig?.Values).includes("AWS::StackId"),
     "listener rule: forward ONLY with X-Origin-Verify = the stack's random ID");
} else {
  ok(lis?.Port === 80 && lis?.Protocol === "HTTP" && rules.length === 0, "listener HTTP 80 → the app");
}
const tg = byType("AWS::ElasticLoadBalancingV2::TargetGroup")[0]?.[1].Properties;
const dereg = (tg?.TargetGroupAttributes ?? []).find((a: any) => a.Key === "deregistration_delay.timeout_seconds")?.Value;
ok(tg?.Port === 8501 && tg?.HealthCheckPath === "/_stcore/health" && tg?.HealthyThresholdCount === 2 &&
   tg?.HealthCheckIntervalSeconds === 15 && dereg === "10",
   `health check ${tg?.HealthCheckPath} on ${tg?.Port} (healthy ${tg?.HealthyThresholdCount}, every ${tg?.HealthCheckIntervalSeconds} s), deregistration ${dereg} s`);
ok(svc?.HealthCheckGracePeriodSeconds === 1200 && svc?.DesiredCount === 1 &&
   svc?.DeploymentConfiguration?.MinimumHealthyPercent === 0 &&
   svc?.DeploymentConfiguration?.DeploymentCircuitBreaker?.Rollback === true,
   `service: 1 task, grace ${svc?.HealthCheckGracePeriodSeconds} s, min healthy 0 %, circuit breaker with rollback`);
const td = byType("AWS::ECS::TaskDefinition")[0]?.[1].Properties;
const envList = td?.ContainerDefinitions?.[0]?.Environment ?? [];
const env = Object.fromEntries(envList.map((e: any) => [e.Name, e.Value]));
ok(td?.Cpu === "1024" && td?.Memory === "2048", "task: 1 vCPU / 2 GB");
ok(env.DASHBOARD_HOSTED === "1" && env.DASHBOARD_SYNC_TIMEOUT === "900" &&
   /^s3:\/\/[a-z0-9.-]+\/dashboard-state\/[a-z0-9]+\/$/.test(env.DASHBOARD_STATE_S3) &&
   env.DASHBOARD_ALLOW_REFRESH === "1" && env.DASHBOARD_REFRESH_COOLDOWN === "1800",
   "container env: hosted, state in S3, sync limit 900 s, Refresh shown (one at a time, every 30 min at most)");
ok(https ? J(env.DASHBOARD_PUBLIC_URL ?? "").includes("https://") && J(env.DASHBOARD_PUBLIC_URL).includes("DomainName")
         : env.DASHBOARD_PUBLIC_URL === undefined,
   https ? "container env: DASHBOARD_PUBLIC_URL = https://<distribution> (Streamlit's allowed origin)" : "no DASHBOARD_PUBLIC_URL in http mode");
ok(byType("AWS::ECS::Cluster")[0]?.[1].Properties?.ClusterSettings?.[0]?.Value === "disabled", "Container Insights off");

// ── CloudFront (https)
const dists = byType("AWS::CloudFront::Distribution");
const fns = byType("AWS::CloudFront::Function");
if (!https) {
  ok(dists.length === 0 && fns.length === 0, "no CloudFront in http mode");
} else {
  const dc = dists[0]?.[1].Properties?.DistributionConfig;
  const beh = dc?.DefaultCacheBehavior;
  const origin = dc?.Origins?.[0];
  ok(dists.length === 1 && dc?.Enabled === true && dc?.PriceClass === "PriceClass_100" && dc?.HttpVersion === "http2" &&
     dc?.IPV6Enabled === false && !dc?.ViewerCertificate && !dc?.Aliases,
     "CloudFront: 1 distribution, PriceClass_100, HTTP/2, IPv4 only, default *.cloudfront.net certificate (no alias, no ACM)");
  ok(beh?.ViewerProtocolPolicy === "redirect-to-https" && beh?.CachePolicyId === "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" &&
     beh?.OriginRequestPolicyId === "b689b0a8-53d0-40ab-baf2-68738e2966ac" && beh?.AllowedMethods?.length === 7,
     "CloudFront behaviour: redirect to https, CachingDisabled, AllViewerExceptHostHeader, all 7 methods");
  ok(origin?.CustomOriginConfig?.OriginProtocolPolicy === "http-only" && origin?.CustomOriginConfig?.HTTPPort === 80 &&
     J(origin?.DomainName).includes("Alb") && origin?.OriginCustomHeaders?.[0]?.HeaderName === "X-Origin-Verify" &&
     J(origin?.OriginCustomHeaders?.[0]?.HeaderValue).includes("AWS::StackId"),
     "CloudFront origin: the ALB over http :80, with the secret X-Origin-Verify header");
  const assoc = beh?.FunctionAssociations ?? [];
  if (isPublic) {
    ok(fns.length === 0 && assoc.length === 0, "public mode: no IP function (anyone with the link)");
  } else {
    const code = fns[0]?.[1].Properties?.FunctionCode as string;
    ok(fns.length === 1 && assoc.length === 1 && assoc[0].EventType === "viewer-request" &&
       fns[0][1].Properties.FunctionConfig?.Runtime === "cloudfront-js-2.0", "ip mode: 1 viewer-request CloudFront Function (js 2.0)");
    // run the generated function against real addresses
    const ctx: any = {};
    vm.runInNewContext(`${code}\nresult = handler`, ctx);
    const call = (ip: string) => ctx.result({ viewer: { ip }, request: { uri: "/" } });
    const inside = expectedCidrs.map((c) => c.split("/")[0]);
    const outside = ["8.8.8.8", "198.51.100.200", "203.0.113.11", "2001:db8::1"].filter((ip) => !inside.includes(ip));
    ok(inside.every((ip) => call(ip).uri === "/") && outside.every((ip) => call(ip).statusCode === 403),
       `ip function: lets ${inside.join(", ")} through, answers 403 to ${outside.join(", ")}`);
  }
}

// ── outputs
const url = tpl.Outputs?.DashboardUrl?.Value;
ok(https ? J(url).includes("https://") && J(url).includes("Cdn") : J(url).includes("http://") && J(url).includes("Alb"),
   `output DashboardUrl = ${https ? "https://<distribution>.cloudfront.net" : "http://<alb>"}`);

// ── R5: no account IDs in the CODE; in the template only the deploying account (filled in by CDK when logged in)
const sources = ["lib/dashboard-stack.ts", "bin/acmeplus.ts"].map((f) => path.join(__dirname, "..", f));
const inCode = sources.filter((f) => /\b\d{12}\b/.test(fs.readFileSync(f, "utf8")));
ok(inCode.length === 0, `R5 no 12-digit account ID in the code${inCode.length ? ": " + inCode.join(", ") : ""}`);
const accounts = new Set([...text.matchAll(/\b\d{12}\b/g)].map((m) => m[0]));
ok(accounts.size <= 1, `R5 the template only uses the deploying account (${accounts.size === 0 ? "none: not logged in" :
   accounts.size === 1 ? "1 account, from the environment" : `${accounts.size} different accounts: one is hard-coded`})`);
const ips = [...new Set([...text.matchAll(/\b\d{1,3}(?:\.\d{1,3}){3}\/\d{1,2}\b/g)].map((m) => m[0]))];
const unexpected = ips.filter((ip) => !expectedCidrs.includes(ip) && ip !== "0.0.0.0/0" && !ip.startsWith("10.0."));
ok(unexpected.length === 0, `R5 only expected CIDRs in the template (found: ${ips.join(", ")})`);

// ── task role: least privilege, and it covers every database + table folder the synced views read
const policies = byType("AWS::IAM::Policy").filter(([id]) => id.startsWith("TaskRole"));
const statements = policies.flatMap(([, p]) => p.Properties.PolicyDocument.Statement as any[]);
console.log("\nTask role policy:");
for (const s of statements) {
  console.log(`  ${s.Sid ?? "-"}: ${[].concat(s.Action).join(", ")}${s.Condition ? "  if " + J(s.Condition) : ""}`);
}
const actions = statements.flatMap((s) => [].concat(s.Action) as string[]);
ok(!actions.some((a) => a.endsWith("*") || a.startsWith("s3:Delete") || a.startsWith("iam:")), "task role: no wildcards, no delete, no IAM");
const lake = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "dashboard", "hosting", "lake_sources.json"), "utf8"));
const byId = (sid: string) => statements.find((s) => s.Sid === sid);
const getObj = J(byId("LakeReadForAthena")?.Resource), list = J(byId("LakeListOwnPrefixes")?.Condition), glue = J(byId("GlueCatalogRead")?.Resource);
const folders = [...new Set(Object.values(lake.tables as Record<string, string>))];
const covered = (f: string) => ["gold/", "silver/", "dq/", "reference/", f].some((p) => f.startsWith(p) && getObj.includes(`/${p}*`) && list.includes(`"${p}*"`));
const notCovered = folders.filter((f) => !covered(f));
ok(notCovered.length === 0, `lake: S3 read + list cover all ${folders.length} table folders the synced views read${notCovered.length ? " (missing: " + notCovered.join(", ") + ")" : ""}`);
ok(!getObj.includes("/quarantine/*") && !list.includes('"quarantine/*"'), "lake: never all of quarantine/ (only the 3 table folders)");
const layers = [...new Set(Object.values(lake.datasets as Record<string, { layers: string[] }>).flatMap((d) => d.layers))];
const missingDb = layers.filter((l) => !glue.includes(`database/acmeplus_${l}_`));
ok(missingDb.length === 0, `lake: Glue read covers the databases ${layers.join(", ")}${missingDb.length ? " (missing: " + missingDb.join(", ") + ")" : ""}`);

console.log(failures ? `\n${failures} check(s) FAILED` : "\nall checks passed");
process.exit(failures ? 1 : 0);
