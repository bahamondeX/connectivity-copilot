"""Deploy only adopted Connectivity resources, preserving schedules and cached demo."""

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-east-1"
BUCKET = "connectivity-copilot-414135856271-us-east-1"
STACKS = ["ConnectivityCopilotRuntime", "ConnectivityCopilotOperations"]


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def schedules(client, state, original=None):
    saved = {} if original is None else original
    for name in ["connectivity-probes", "connectivity-analysis"]:
        config = client.get_schedule(Name=name, GroupName="connectivity-copilot")
        saved.setdefault(name, config["State"])
        params = {
            k: config[k]
            for k in [
                "Name",
                "GroupName",
                "ScheduleExpression",
                "ScheduleExpressionTimezone",
                "StartDate",
                "EndDate",
                "Description",
                "FlexibleTimeWindow",
                "Target",
                "KmsKeyArn",
                "ActionAfterCompletion",
            ]
            if k in config
        }
        desired = saved[name] if state == "restore" else state
        if desired == "ENABLED" and params.get(
            "StartDate", datetime.max.replace(tzinfo=timezone.utc)
        ) < datetime.now(timezone.utc):
            # Scheduler rejects a past StartDate on re-enable. Keep future starts;
            # omitting an old start safely re-anchors the same rate expression.
            params.pop("StartDate", None)
        client.update_schedule(**params, State=desired)
    return saved


def reject_unsafe_changes(changes):
    for change in changes:
        resource = change.get("ResourceChange", {})
        # CDK's telemetry marker carries no application state or permissions.
        if resource.get("Action") == "Remove" and resource.get("ResourceType") == "AWS::CDK::Metadata":
            continue
        if resource.get("Action") == "Remove" or resource.get("Replacement") in {"True", "Conditional"}:
            raise RuntimeError("Refusing destructive/replacement change: " + json.dumps(resource))


def prepare_changesets(cfn):
    result = []
    for stack in STACKS:
        template = (ROOT / "cdk.out" / f"{stack}.template.json").read_text()
        try:
            current = cfn.describe_stacks(StackName=stack)["Stacks"][0]
            kind = "CREATE" if current["StackStatus"] == "REVIEW_IN_PROGRESS" else "UPDATE"
        except cfn.exceptions.ClientError as exc:
            if "does not exist" not in str(exc):
                raise
            kind = "CREATE"
        name = (
            "phase1-checked-" + hashlib.sha256(template.encode()).hexdigest()[:16] + "-" + str(time.time_ns())
        )
        response = cfn.create_change_set(
            StackName=stack,
            ChangeSetName=name,
            ChangeSetType=kind,
            TemplateBody=template,
            Capabilities=["CAPABILITY_NAMED_IAM"],
        )
        for _ in range(60):
            status = cfn.describe_change_set(ChangeSetName=response["Id"])
            if status["Status"] in {"CREATE_COMPLETE", "FAILED"}:
                break
            time.sleep(2)
        if status["Status"] == "FAILED":
            if "didn't contain changes" not in status.get("StatusReason", ""):
                raise RuntimeError(status.get("StatusReason"))
        elif status["Status"] == "CREATE_COMPLETE":
            changes = list(status.get("Changes", []))
            while status.get("NextToken"):
                status = cfn.describe_change_set(ChangeSetName=response["Id"], NextToken=status["NextToken"])
                changes.extend(status.get("Changes", []))
            reject_unsafe_changes(changes)
        else:
            raise TimeoutError("CloudFormation change set validation timeout")
        result.append({"stack": stack, "change_set": response["Id"], "status": status["Status"]})
    (ROOT / ".build/checked-changesets.json").write_text(json.dumps(result, indent=2) + "\n")


def migrate(athena):
    os.environ.setdefault("LAKE_BUCKET", BUCKET)
    from cloud_runtime import query

    # Athena ADD COLUMNS is additive; old Iceberg snapshots keep null values.
    result = athena.get_query_results(
        QueryExecutionId=query("SHOW COLUMNS IN connectivity_copilot.measurements")[0]
    )
    columns = {r["Data"][0].get("VarCharValue", "").split()[0] for r in result["ResultSet"]["Rows"]}
    types = {
        "measurement_kind": "string",
        "final_url": "string",
        "redirect_count": "int",
        "transfer_ms": "double",
        "schema_version": "int",
    }
    missing = ", ".join(f"{k} {v}" for k, v in types.items() if k not in columns)
    if missing:
        query("ALTER TABLE connectivity_copilot.measurements ADD COLUMNS (" + missing + ")")


def main():
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    if config.get("TenantActive"):
        raise RuntimeError(
            "Legacy deploy command is disabled after tenant cutover; use the reviewed Phase 2 release procedure"
        )
    sts = boto3.client("sts", region_name=REGION)
    identity = sts.get_caller_identity()
    if identity["Account"] != "414135856271" or ":assumed-role/" not in identity["Arn"]:
        raise RuntimeError("Expected temporary assumed role in project account")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed source before deployment")
    run(sys.executable, "scripts/build.py")
    s3 = boto3.client("s3", region_name=REGION)
    manifest = json.loads((ROOT / ".build/manifest.json").read_text())
    for artifact in {v["key"]: v for v in manifest.values()}.values():
        with open(artifact["file"], "rb") as body:
            s3.put_object(Bucket=BUCKET, Key=artifact["key"], Body=body)
    run(sys.executable, "infra/app.py")
    cfn = boto3.client("cloudformation", region_name=REGION)
    prepare_changesets(cfn)
    scheduler = boto3.client("scheduler", region_name=REGION)
    saved = schedules(scheduler, "DISABLED")
    (ROOT / ".build/schedules-before.json").write_text(json.dumps(saved, indent=2) + "\n")
    try:
        migrate(boto3.client("athena", region_name=REGION))
        run("infra/node_modules/.bin/cdk", "deploy", *STACKS, "--require-approval", "never", "--no-lookups")
        control = boto3.client("bedrock-agentcore-control", region_name=REGION)
        for _ in range(60):
            runtime = control.get_agent_runtime(agentRuntimeId="connectivity_copilot-335t2IFSMl")
            if runtime["status"] == "READY":
                break
            time.sleep(5)
        else:
            raise TimeoutError("Runtime did not become READY")
        client = boto3.client("lambda", region_name=REGION)
        stamp = datetime.now(timezone.utc).isoformat()
        for action in ["collect", "analyze"]:
            response = client.invoke(
                FunctionName="connectivity-copilot-collector",
                Payload=json.dumps({"action": action, "id": "phase1-verify:" + stamp}).encode(),
            )
            with response["Payload"] as body:
                result = json.load(body)
            if response.get("FunctionError"):
                raise RuntimeError("Deployment verification failed: " + json.dumps(result))
            print(json.dumps({"verification": action, "result": result}))
        run(sys.executable, "scripts/backup.py")
    finally:
        schedules(scheduler, "restore", saved)


if __name__ == "__main__":
    main()
