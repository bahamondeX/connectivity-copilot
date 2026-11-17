"""Deploy isolated Phase 2 stacks only; never cut over or enable a schedule."""

import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

import boto3

from scripts import deploy as release

ROOT = Path(__file__).resolve().parents[1]
STACKS = ["ConnectivityCopilotIdentity", "ConnectivityCopilotTenants"]


def verify_source(file):
    with zipfile.ZipFile(file) as archive:
        required = {"tenant_api.py", "tenant_workers.py", "auth_triggers.py"} | {
            str(path.relative_to(ROOT)) for path in (ROOT / "copilot").glob("*.py")
        }
        if not required.issubset(archive.namelist()):
            raise ValueError("Artifact is missing required tenant modules")
        for name in archive.namelist():
            if name.startswith("copilot/") and name.endswith(".py"):
                source = ROOT / name
            elif "/" not in name and (ROOT / "deploy" / name).is_file():
                source = ROOT / "deploy" / name
            else:
                continue
            if source.read_bytes() != archive.read(name):
                raise ValueError("Artifact source mismatch: " + name)


def main():
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed source and artifact configuration first")
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    if config.get("TenantActive") or config.get("AgentTenantReady"):
        raise ValueError("This staging command must not activate collection or agent cutover")
    artifact = json.loads((ROOT / ".build/manifest.json").read_text())["api"]
    assert config["HooksArtifact"] == artifact["key"] == config["ServicesArtifact"]
    verify_source(artifact["file"])
    release.run(str(ROOT / ".venv/bin/python"), "infra/app.py")
    analyzer = session.client("accessanalyzer")
    for stack in STACKS:
        template = json.loads((ROOT / "cdk.out" / f"{stack}.template.json").read_text())
        for name, item in template["Resources"].items():
            if item["Type"] != "AWS::IAM::Role":
                continue
            for policy in item["Properties"].get("Policies", []):
                # Resolve the few local ARN expressions for semantic validation.
                document = json.dumps(policy["PolicyDocument"])
                for logical, target in template["Resources"].items():
                    if target["Type"] == "AWS::Lambda::Function":
                        arn = (
                            "arn:aws:lambda:us-east-1:414135856271:function:"
                            + target["Properties"]["FunctionName"]
                        )
                        document = document.replace(
                            json.dumps({"Fn::GetAtt": [logical, "Arn"]}), json.dumps(arn)
                        )
                findings = analyzer.validate_policy(policyDocument=document, policyType="IDENTITY_POLICY")[
                    "findings"
                ]
                errors = [f for f in findings if f["findingType"] in {"ERROR", "SECURITY_WARNING"}]
                if errors:
                    raise ValueError(json.dumps({"role": name, "findings": errors}))
    body = Path(artifact["file"]).read_bytes()
    assert hashlib.sha256(body).hexdigest() == artifact["sha256"]
    session.client("s3").put_object(
        Bucket=release.BUCKET, Key=artifact["key"], Body=body, ServerSideEncryption="AES256"
    )
    release.STACKS = STACKS
    release.prepare_changesets(session.client("cloudformation"))
    release.run(
        "infra/node_modules/.bin/cdk",
        "deploy",
        *STACKS,
        "--app",
        "cdk.out",
        "--require-approval",
        "never",
        "--no-lookups",
    )
    print(json.dumps({"stacks": STACKS, "legacy_demo_changed": False, "tenant_schedules_enabled": False}))


if __name__ == "__main__":
    main()
