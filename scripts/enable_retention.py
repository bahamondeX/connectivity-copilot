"""Enable only the explicitly approved existing daily retention schedule."""

import json
import subprocess
from pathlib import Path

import boto3

from scripts import deploy as release

ROOT = Path(__file__).resolve().parents[1]
STACK = "ConnectivityCopilotTenants"


def main():
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed source before deployment")
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    assert config["RetentionEnabled"] and config["TenantActive"]
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    release.run(str(ROOT / ".venv/bin/python"), "infra/app.py")
    cfn = session.client("cloudformation")
    current = cfn.get_template(StackName=STACK, TemplateStage="Original")["TemplateBody"]
    current = json.loads(current) if isinstance(current, str) else current
    desired = json.loads((ROOT / "cdk.out" / (STACK + ".template.json")).read_text())
    assert set(current["Resources"]) == set(desired["Resources"])
    for name, resource in desired["Resources"].items():
        if current["Resources"][name].get("Properties") != resource.get("Properties"):
            if name != "TenantRetentionSchedule":
                raise RuntimeError("Unexpected property change: " + name)
    schedule = desired["Resources"]["TenantRetentionSchedule"]["Properties"]
    assert schedule["Name"] == "connectivity-tenant-retention" and schedule["State"] == "ENABLED"
    release.STACKS = [STACK]
    release.prepare_changesets(cfn)
    release.run(
        "infra/node_modules/.bin/cdk",
        "deploy",
        STACK,
        "--app",
        "cdk.out",
        "--require-approval",
        "never",
        "--no-lookups",
    )
    actual = session.client("scheduler").get_schedule(Name=schedule["Name"], GroupName="connectivity-copilot")
    assert actual["State"] == "ENABLED"
    print(
        json.dumps(
            {
                "retention_schedule": actual["Name"],
                "state": actual["State"],
                "expression": actual["ScheduleExpression"],
            }
        )
    )


if __name__ == "__main__":
    main()
