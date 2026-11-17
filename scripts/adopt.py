"""One-time IMPORT, never create duplicates or change resource properties during adoption."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
STACK = "ConnectivityCopilotRuntime"


def main():
    if boto3.client("sts").get_caller_identity()["Account"] != "414135856271":
        raise RuntimeError("Unexpected account")
    cfn = boto3.client("cloudformation", region_name="us-east-1")
    try:
        existing = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
        if existing["StackStatus"] != "REVIEW_IN_PROGRESS":
            print(json.dumps({"already_adopted": STACK, "status": existing["StackStatus"]}))
            return
    except cfn.exceptions.ClientError as exc:
        if "does not exist" not in str(exc):
            raise
    env = {**os.environ, "COPILOT_IMPORT": "1"}
    subprocess.run([sys.executable, "infra/app.py"], cwd=ROOT, env=env, check=True)
    response = cfn.create_change_set(
        StackName=STACK,
        ChangeSetName="adopt-existing-phase1",
        ChangeSetType="IMPORT",
        Capabilities=["CAPABILITY_NAMED_IAM"],
        TemplateBody=(ROOT / f"cdk.out/{STACK}.template.json").read_text(),
        ResourcesToImport=json.loads((ROOT / "infra/cdk/import-resources.json").read_text()),
    )
    for _ in range(60):
        change = cfn.describe_change_set(ChangeSetName=response["Id"])
        if change["Status"] == "CREATE_COMPLETE":
            break
        if change["Status"] == "FAILED":
            raise RuntimeError(change.get("StatusReason"))
        time.sleep(2)
    else:
        raise TimeoutError("Import change set not ready")
    if any(v["ResourceChange"]["Action"] != "Import" for v in change["Changes"]):
        raise RuntimeError("Refusing non-import changes")
    cfn.execute_change_set(ChangeSetName=response["Id"])
    for _ in range(120):
        status = cfn.describe_stacks(StackName=STACK)["Stacks"][0]["StackStatus"]
        if status == "IMPORT_COMPLETE":
            cfn.update_termination_protection(StackName=STACK, EnableTerminationProtection=True)
            print(json.dumps({"adopted": STACK, "resources": len(change["Changes"]), "status": status}))
            return
        if "ROLLBACK" in status or "FAILED" in status:
            raise RuntimeError("Import failed: " + status)
        time.sleep(3)
    raise TimeoutError("Import stabilization timeout")


if __name__ == "__main__":
    main()
