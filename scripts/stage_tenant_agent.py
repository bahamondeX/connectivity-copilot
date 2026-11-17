"""Update only the existing runtime/agent role, preserving all legacy function code."""

import hashlib
import json
import subprocess
from pathlib import Path

import boto3
from stage_tenants import verify_source

from scripts import deploy as release

ROOT = Path(__file__).resolve().parents[1]


def main():
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed source and configuration first")
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    if config.get("TenantActive"):
        raise RuntimeError("Staging command must not activate tenant cutover")
    artifact = json.loads((ROOT / ".build/manifest.json").read_text())["agent"]
    verify_source(artifact["file"])
    release.run(str(ROOT / ".venv/bin/python"), "infra/app.py")
    policies = json.loads((ROOT / "infra/cdk/policy-agent.json").read_text())
    for policy in policies:
        findings = session.client("accessanalyzer").validate_policy(
            policyDocument=json.dumps(policy["PolicyDocument"]), policyType="IDENTITY_POLICY"
        )["findings"]
        if any(v["findingType"] in {"ERROR", "SECURITY_WARNING"} for v in findings):
            raise RuntimeError("Agent IAM policy validation failed")
    body = Path(artifact["file"]).read_bytes()
    assert hashlib.sha256(body).hexdigest() == artifact["sha256"]
    session.client("s3").put_object(
        Bucket=release.BUCKET, Key=artifact["key"], Body=body, ServerSideEncryption="AES256"
    )
    release.STACKS = ["ConnectivityCopilotRuntime"]
    cfn = session.client("cloudformation")
    release.prepare_changesets(cfn)
    checked = json.loads((ROOT / ".build/checked-changesets.json").read_text())[0]
    status = cfn.describe_change_set(ChangeSetName=checked["change_set"])
    changes = list(status.get("Changes", []))
    while status.get("NextToken"):
        status = cfn.describe_change_set(ChangeSetName=checked["change_set"], NextToken=status["NextToken"])
        changes.extend(status.get("Changes", []))
    current = cfn.get_template(StackName="ConnectivityCopilotRuntime", TemplateStage="Original")[
        "TemplateBody"
    ]
    current = json.loads(current) if isinstance(current, str) else current
    desired = json.loads((ROOT / "cdk.out/ConnectivityCopilotRuntime.template.json").read_text())
    for entry in changes:
        resource = entry.get("ResourceChange", {})
        name = resource["LogicalResourceId"]
        if name in {"AgentRole", "AgentRuntime"}:
            continue
        if resource["Action"] != "Modify" or resource["Scope"] != ["Metadata"]:
            raise RuntimeError("Unexpected non-agent change: " + name)
        if current["Resources"][name]["Properties"] != desired["Resources"][name]["Properties"]:
            raise RuntimeError("Legacy properties changed: " + name)
    print(json.dumps({"checked_changes": [x["ResourceChange"]["LogicalResourceId"] for x in changes]}))
    release.run(
        "infra/node_modules/.bin/cdk",
        "deploy",
        "ConnectivityCopilotRuntime",
        "--app",
        "cdk.out",
        "--require-approval",
        "never",
        "--no-lookups",
    )


if __name__ == "__main__":
    main()
