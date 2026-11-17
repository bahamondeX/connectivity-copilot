"""Google-only identity update with strict template and change-set guards.

Uses CloudFormation secret references. Never reads provider details or secrets.
Default prepares a reviewed change set; --execute executes that exact plan.
"""

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
STACK = "ConnectivityCopilotIdentity"


def validate(current, desired):
    before, after = current["Resources"], desired["Resources"]
    if set(after) - set(before) not in [set(), {"GoogleProvider"}] or set(before) - set(after):
        raise ValueError("Unexpected identity resource additions/removals")
    provider = after["GoogleProvider"]
    assert provider["Type"] == "AWS::Cognito::UserPoolIdentityProvider"
    props = provider["Properties"]
    assert set(props) == {"UserPoolId", "ProviderName", "ProviderType", "ProviderDetails", "AttributeMapping"}
    assert props["UserPoolId"] == {"Ref": "UserPool"}
    assert props["ProviderName"] == props["ProviderType"] == "Google"
    assert props["AttributeMapping"] == {"email": "email", "email_verified": "email_verified"}
    assert props["ProviderDetails"] == {
        "client_id": "{{resolve:secretsmanager:connectivity-copilot/google-oauth:SecretString:client_id}}",
        "client_secret": "{{resolve:secretsmanager:connectivity-copilot/google-oauth:SecretString:client_secret}}",
        "authorize_scopes": "openid email profile",
    }
    for name in set(before) & set(after):
        if name == "GoogleProvider":
            if before[name] != after[name]:
                raise ValueError("Existing provider changed; review separately")
            continue
        a, b = json.loads(json.dumps(before[name])), json.loads(json.dumps(after[name]))
        if name == "WebClient":
            assert b["Properties"]["SupportedIdentityProviders"] == ["COGNITO", "Google"]
            a["Properties"].pop("SupportedIdentityProviders", None)
            b["Properties"].pop("SupportedIdentityProviders", None)
            a.pop("DependsOn", None)
            b.pop("DependsOn", None)
        if a != b:
            raise ValueError("Unexpected identity resource change: " + name)
    if {k: v for k, v in current.items() if k not in {"Resources", "Metadata"}} != {
        k: v for k, v in desired.items() if k not in {"Resources", "Metadata"}
    }:
        raise ValueError("Unexpected identity template output/parameter change")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed identity source first")
    session = boto3.Session(region_name="us-east-1")
    assert session.client("sts").get_caller_identity()["Account"] == "414135856271"
    cfn = session.client(
        "cloudformation", config=Config(retries={"total_max_attempts": 3}, connect_timeout=3, read_timeout=10)
    )
    path = ROOT / ".build/google-changeset.json"
    if not args.execute:
        subprocess.run([str(ROOT / ".venv/bin/python"), "infra/app.py"], cwd=ROOT, check=True)
        desired = json.loads((ROOT / f"cdk.out/{STACK}.template.json").read_text())
        current = cfn.get_template(StackName=STACK, TemplateStage="Original")["TemplateBody"]
        current = json.loads(current) if isinstance(current, str) else current
        validate(current, desired)
        template = json.dumps(desired)
        result = cfn.create_change_set(
            StackName=STACK,
            ChangeSetName="google-only-" + str(time.time_ns()),
            ChangeSetType="UPDATE",
            TemplateBody=template,
            Capabilities=["CAPABILITY_NAMED_IAM"],
        )
        receipt = {
            "change_set": result["Id"],
            "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
            "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        }
        path.write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps({"prepared": True, "change_set": result["Id"]}))
        return
    receipt = json.loads(path.read_text())
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        == receipt["commit"]
    )
    result = cfn.describe_change_set(ChangeSetName=receipt["change_set"])
    if result.get("NextToken"):
        raise ValueError("Unexpected paginated identity plan")
    assert result["StackName"] == STACK and result["Status"] == "CREATE_COMPLETE"
    summary = []
    for item in result["Changes"]:
        change = item["ResourceChange"]
        assert change["LogicalResourceId"] in {"GoogleProvider", "WebClient"}
        assert change["Action"] in {"Add", "Modify"} and change.get("Replacement", "False") == "False"
        summary.append({k: change.get(k) for k in ["LogicalResourceId", "Action", "Replacement"]})
    assert summary
    # CloudFormation templates contain references, never resolved secret values.
    current = cfn.get_template(StackName=STACK, TemplateStage="Original")["TemplateBody"]
    current = json.loads(current) if isinstance(current, str) else current
    desired = json.loads((ROOT / f"cdk.out/{STACK}.template.json").read_text())
    assert hashlib.sha256(json.dumps(desired).encode()).hexdigest() == receipt["template_sha256"]
    validate(current, desired)
    cfn.execute_change_set(ChangeSetName=receipt["change_set"])
    print(json.dumps({"executed": True, "changes": summary, "stack": STACK}))


if __name__ == "__main__":
    main()
