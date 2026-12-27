/**
 * Checks of the GitHub run role (cdk/lib/pipeline-stack.ts, part D) on a synth output, with CDK's own assertions
 * (no AWS needed). Used by pr.yml and by hand:
 *
 *   npx cdk synth -q -o /tmp/plain
 *   npx ts-node test/pipeline-run-checks.ts /tmp/plain
 *
 * trust: only the EXISTING GitHub OIDC provider (imported: no provider resource), audience sts.amazonaws.com, exactly
 * the cdk.json subjects, all for the environment dev · policy: EXACTLY the 4 permissions (StartExecution,
 * DescribeExecution, PutObject landing/*, Get+PutObject pipeline/generator/*), no managed or other policy on the role
 * · the Stateful stack does not mention the role · no account ID in the code (R5).
 *
 * The template differs with and without an AWS login (CI has one): with it, CDK writes the account and region as plain
 * text instead of {Ref: AWS::AccountId}. So every Fn::Join is first turned into one string with <account> / aws, and
 * the checks compare those normalized templates.
 */
import * as fs from "fs";
import * as path from "path";
import { Match, Template } from "aws-cdk-lib/assertions";

const [dir] = process.argv.slice(2);
if (!dir) { console.error("usage: pipeline-run-checks.ts <synth dir>"); process.exit(2); }
let failures = 0;
const ok = (msg: string, check: () => void | boolean) => {
  let pass = true, why = "";
  try { pass = check() !== false; } catch (e) { pass = false; why = `\n      ${String((e as Error).message).split("\n").slice(0, 12).join("\n      ")}`; }
  console.log(`${pass ? "PASS" : "FAIL"}  ${msg}${why}`);
  if (!pass) failures++;
};

const read = (stack: string) => fs.readFileSync(path.join(dir, `AcmePlus-dev-${stack}.template.json`), "utf8");
const text = read("Pipeline");
// Fn::Join → one string; account (Ref or 12 digits) → <account>; Ref AWS::Partition → aws; other tokens → {json}
const PSEUDO: Record<string, string> = { "AWS::AccountId": "<account>", "AWS::Partition": "aws", "AWS::Region": "eu-north-1" };
const norm = (x: any): any => {
  if (typeof x === "string") return x.replace(/\b\d{12}\b/g, "<account>");
  if (Array.isArray(x)) return x.map(norm);
  if (x && typeof x === "object") {
    if (Array.isArray(x["Fn::Join"]) && x["Fn::Join"][0] === "") {
      return norm(x["Fn::Join"][1].map((part: any) => {
        if (typeof part === "string") return part;
        if (part?.Ref && PSEUDO[part.Ref]) return PSEUDO[part.Ref];
        return `{${JSON.stringify(norm(part))}}`;
      }).join(""));
    }
    return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, norm(v)]));
  }
  return x;
};
const tpl = norm(JSON.parse(text));
const t = Template.fromJSON(tpl);
const subjects: string[] = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "cdk.json"), "utf8")).context.githubRunSubjects;
const OIDC = "token.actions.githubusercontent.com";
const join = (...parts: unknown[]) => ({ "Fn::Join": ["", parts] });
const partition = { Ref: "AWS::Partition" }, account = { Ref: "AWS::AccountId" };

const roles = t.findResources("AWS::IAM::Role", { Properties: { RoleName: "acmeplus-github-run-dev" } });
const roleIds = Object.keys(roles);
ok(`one role acmeplus-github-run-dev (${roleIds.length})`, () => roleIds.length === 1);
const roleId = roleIds[0];
const smIds = Object.keys(t.findResources("AWS::StepFunctions::StateMachine"));
ok(`one state machine in the stack (${smIds.length})`, () => smIds.length === 1);
const sm = { Ref: smIds[0] };

ok("subjects in cdk.json: 2, both formats, environment dev only", () =>
  subjects.length === 2 && subjects.every((s) => s.startsWith("repo:yousefoza20036") && s.endsWith(":environment:dev"))
  && subjects.some((s) => s.includes("@")) && subjects.some((s) => !s.includes("@")));

ok("trust: EXISTING OIDC provider, aud sts.amazonaws.com, exactly the cdk.json subjects, 3 h max", () =>
  t.hasResourceProperties("AWS::IAM::Role", {
    RoleName: "acmeplus-github-run-dev",
    MaxSessionDuration: 10800,
    AssumeRolePolicyDocument: Match.objectEquals({
      Version: "2012-10-17",
      Statement: [{
        Action: "sts:AssumeRoleWithWebIdentity", Effect: "Allow",
        Principal: { Federated: norm(join("arn:", partition, ":iam::", account, `:oidc-provider/${OIDC}`)) },
        Condition: { StringEquals: { [`${OIDC}:aud`]: "sts.amazonaws.com", [`${OIDC}:sub`]: subjects } },
      }],
    }),
  }));
ok("no OIDC provider is created (the existing one is imported)", () => {
  t.resourceCountIs("Custom::AWSCDKOpenIdConnectProvider", 0);
  t.resourceCountIs("AWS::IAM::OIDCProvider", 0);
});
ok("no managed or inline policies on the role", () =>
  !roles[roleId].Properties.ManagedPolicyArns && !roles[roleId].Properties.Policies);

const lake = (prefix: string) => norm(join("arn:", partition, `:s3:::acmeplus-lake-oza-2026-dev/${prefix}`));
ok("policy: EXACTLY the 4 permissions", () =>
  t.hasResourceProperties("AWS::IAM::Policy", {
    Roles: [{ Ref: roleId }],
    PolicyDocument: Match.objectEquals({
      Version: "2012-10-17",
      Statement: [
        { Action: "states:StartExecution", Effect: "Allow", Resource: sm },
        { Action: "states:DescribeExecution", Effect: "Allow",
          Resource: norm(join("arn:", partition, ":states:eu-north-1:", account, ":execution:",
                              { "Fn::Select": [6, { "Fn::Split": [":", sm] }] }, ":*")) },
        { Action: "s3:PutObject", Effect: "Allow", Resource: lake("landing/*") },
        { Action: ["s3:GetObject", "s3:PutObject"], Effect: "Allow", Resource: lake("pipeline/generator/*") },
      ],
    }),
  }));
const attached = Object.entries(tpl.Resources as Record<string, any>).filter(([, r]) =>
  ["AWS::IAM::Policy", "AWS::IAM::ManagedPolicy"].includes(r.Type) && JSON.stringify(r.Properties?.Roles ?? []).includes(`"${roleId}"`));
ok(`only that one policy is attached to the role (${attached.length})`, () => attached.length === 1);
ok("the Stateful stack doesn't mention the role (no new cross-stack reference)", () => !read("Stateful").includes("GitHubRun"));
const code = fs.readFileSync(path.join(__dirname, "..", "lib", "pipeline-stack.ts"), "utf8");
ok("R5 no account ID in the code (pipeline-stack.ts)", () => !/\b\d{12}\b/.test(code));

console.log(failures ? `\n${failures} check(s) FAILED` : "\nall checks passed");
process.exit(failures ? 1 : 0);
