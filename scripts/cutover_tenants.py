"""Reviewed one-time private cutover, with a frozen legacy source and verified copy.

Requires TenantActive/AgentTenantReady committed, prior staged API/worker receipts,
matching artifacts, and the already-imported root routes. On failure the old
collector stays fenced: restoring public data access is never an automatic rollback.
"""

import json
import subprocess
import time
from pathlib import Path

import boto3
import httpx
from stage_tenants import verify_source

from scripts import deploy as release

ROOT = Path(__file__).resolve().parents[1]
STACKS = ["ConnectivityCopilotRuntime", "ConnectivityCopilotTenants", "ConnectivityCopilotOperations"]
ALLOWED = {
    STACKS[0]: {"CollectorFunction", "AgentRuntime"},
    STACKS[1]: {
        "TenantApi",
        "TenantSchedule",
        "TenantDispatcher",
        "TenantWorker",
        "TenantMaintenance",
        "TenantTool",
        "TenantRetentionSchedule",
        "LegacyAgentRoute",
        "LegacyDiagnosisRoute",
        "LegacyMeasurementsRoute",
    },
    STACKS[2]: {"OverviewRoute"},
}


def main():
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Commit reviewed cutover configuration first")
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    assert config.get("TenantActive") and config.get("AgentTenantReady")
    receipt = json.loads((ROOT / "docs/evidence/phase2-staging-worker-agent.json").read_text())
    assert all(
        receipt[k]
        for k in [
            "real_sqs_worker",
            "real_iceberg_athena",
            "real_signed_tool",
            "real_agentcore_model",
            "cross_user_tool_denied",
        ]
    )
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    manifest = json.loads((ROOT / ".build/manifest.json").read_text())
    assert manifest["api"]["key"] == config["ServicesArtifact"] == config["HooksArtifact"]
    for name in ["api", "agent"]:
        verify_source(manifest[name]["file"])
    control = session.resource("dynamodb").Table(config["ControlTable"])
    marker_key = {"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"}
    marker = control.get_item(Key=marker_key, ConsistentRead=True)["Item"]
    if marker["state"] == "cutover":
        raise RuntimeError("Already cut over; use a separately reviewed maintenance release")
    assert marker["user_id"] == config["AdminSub"]
    release.run(str(ROOT / ".venv/bin/python"), "infra/app.py")
    cfn = session.client("cloudformation")
    release.STACKS = STACKS
    release.prepare_changesets(cfn)
    checked = json.loads((ROOT / ".build/checked-changesets.json").read_text())
    for entry in checked:
        desired = json.loads((ROOT / "cdk.out" / (entry["stack"] + ".template.json")).read_text())
        current = cfn.get_template(StackName=entry["stack"], TemplateStage="Original")["TemplateBody"]
        current = json.loads(current) if isinstance(current, str) else current
        for name in set(desired["Resources"]) | set(current["Resources"]):
            before = current["Resources"].get(name)
            after = desired["Resources"].get(name)
            if before is None or after is None:
                raise RuntimeError("Cutover must not add/remove resources: " + name)
            if before.get("Properties") != after.get("Properties") and name not in ALLOWED[entry["stack"]]:
                raise RuntimeError("Unexpected cutover property change: " + name)
        if entry["stack"] == STACKS[0]:
            for name in ["CollectorFunction", "ToolFunction", "ApiFunction"]:
                assert (
                    current["Resources"][name]["Properties"]["Code"]
                    == desired["Resources"][name]["Properties"]["Code"]
                )
    scheduler = session.client("scheduler")
    previous = release.schedules(scheduler, "DISABLED")
    (ROOT / ".build/phase2-legacy-schedules-before.json").write_text(json.dumps(previous, indent=2) + "\n")
    lam = session.client("lambda")
    function = "connectivity-copilot-collector"
    timeout = lam.get_function_configuration(FunctionName=function)["Timeout"]
    lam.put_function_concurrency(FunctionName=function, ReservedConcurrentExecutions=0)
    assert lam.get_function_concurrency(FunctionName=function)["ReservedConcurrentExecutions"] == 0
    deadline = time.monotonic() + timeout + 5
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        print(json.dumps({"legacy_fenced": True, "inflight_wait_seconds": round(remaining)}), flush=True)
        time.sleep(min(30, remaining))
    athena = session.client("athena")
    # Only stop unfinished MERGEs into this exact legacy table, never tenant/other SQL.
    for page in athena.get_paginator("list_query_executions").paginate(WorkGroup="connectivity-copilot"):
        ids = page.get("QueryExecutionIds", [])
        for start in range(0, len(ids), 50):
            batch = athena.batch_get_query_execution(QueryExecutionIds=ids[start : start + 50])
            if batch.get("UnprocessedQueryExecutionIds"):
                raise RuntimeError("Could not verify all old Athena executions")
            for execution in batch.get("QueryExecutions", []):
                qid = execution["QueryExecutionId"]
                sql = execution["Query"].lstrip().lower()
                if sql.startswith("merge into connectivity_copilot.measurements ") and execution["Status"][
                    "State"
                ] in {"QUEUED", "RUNNING"}:
                    athena.stop_query_execution(QueryExecutionId=qid)
                    for _ in range(30):
                        state = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"][
                            "State"
                        ]
                        if state not in {"QUEUED", "RUNNING"}:
                            break
                        time.sleep(1)
                    else:
                        raise TimeoutError("Legacy MERGE did not finish cancellation")
    release.run(str(ROOT / ".venv/bin/python"), "scripts/migrate_legacy.py")
    migrated = json.loads((ROOT / ".build/phase2-migration.json").read_text())
    assert migrated["missing_ids"] == 0 and migrated["source_rows"] == migrated["tenant_rows"]
    for stack in STACKS:
        release.run(
            "infra/node_modules/.bin/cdk",
            "deploy",
            stack,
            "--app",
            "cdk.out",
            "--require-approval",
            "never",
            "--no-lookups",
        )
        if stack == STACKS[0]:
            core = session.client("bedrock-agentcore-control")
            for _ in range(60):
                if (
                    core.get_agent_runtime(agentRuntimeId="connectivity_copilot-335t2IFSMl")["status"]
                    == "READY"
                ):
                    break
                time.sleep(5)
            else:
                raise TimeoutError("Existing AgentCore runtime not READY")
    base = "https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com"
    statuses = {
        path: httpx.get(base + path, timeout=20).status_code
        for path in ["/overview", "/diagnosis", "/agent", "/measurements", "/v1/overview"]
    }
    if any(value != 401 for value in statuses.values()):
        raise RuntimeError("Private route verification failed: " + json.dumps(statuses))
    control.update_item(
        Key=marker_key,
        UpdateExpression="SET #state = :state",
        ConditionExpression="user_id = :owner",
        ExpressionAttributeNames={"#state": "state"},
        ExpressionAttributeValues={":state": "cutover", ":owner": config["AdminSub"]},
    )
    migrated.update(
        live_cutover=True, anonymous_data_routes=statuses, google_enabled=config.get("GoogleEnabled", False)
    )
    (ROOT / ".build/phase2-cutover.json").write_text(json.dumps(migrated, indent=2) + "\n")
    print(
        json.dumps(
            {
                "cutover": True,
                "source_rows": migrated["source_rows"],
                "missing_ids": 0,
                "anonymous_data_routes": statuses,
            }
        )
    )


if __name__ == "__main__":
    main()
