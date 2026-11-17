"""Dedicated CREATE-only inactive split-stack recovery, no activation or deletion.

prepare creates an exact 21-Add preview; execute applies only that saved plan.
Five existing dependencies are verified and never created/updated/imported here.
"""

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "infra"))
import apply_inactive_proxy as base  # noqa: E402
import audit_proxy_recovery as audit  # noqa: E402
from apply_worker_iam import all_changes, document, identity, save, source_pin  # noqa: E402
from plan_proxy_recovery import plan, retained_identifiers  # noqa: E402
from proxy_release import ACCOUNT, REGION, ROLES  # noqa: E402
from release_artifacts import live_template  # noqa: E402
from worker_iam_guard import digest  # noqa: E402

STACK = audit.NEW_STACK
API = base.API
verify_iceberg = base.verify_iceberg
engine_guard = base.engine_guard


def stack(session):
    response = base.probe(
        session.client("cloudformation"), "describe_stacks", {"StackName": STACK}, {"ValidationError"}
    )
    if response is None:
        return None
    rows = response["Stacks"]
    if len(rows) != 1 or rows[0]["StackName"] != STACK:
        raise ValueError("unexpected_recovery_stack")
    row = rows[0]
    return {
        "stack_id": row["StackId"],
        "status": row["StackStatus"],
        "nonce": str(row.get("LastUpdatedTime", row["CreationTime"])),
    }


def ownership(session, receipt):
    cfn = session.client("cloudformation")
    state = stack(session)
    if state is None or state["stack_id"] != receipt["stack_id"] or state["status"] != "CREATE_COMPLETE":
        raise ValueError("recovery_stack_not_complete")
    if live_template(cfn, STACK) != receipt["desired"]:
        raise ValueError("recovery_live_template_drift")
    resources = receipt["desired"]["Resources"]
    found = {}
    for page in audit.pages(cfn, "list_stack_resources", StackName=receipt["stack_id"]):
        for item in page.get("StackResourceSummaries", []):
            key = item["LogicalResourceId"]
            if (
                key in found
                or key not in resources
                or item["ResourceType"] != resources[key]["Type"]
                or item.get("ResourceStatus") != "CREATE_COMPLETE"
                or not item.get("PhysicalResourceId")
            ):
                raise ValueError("unexpected_owned_recovery_resource")
            physical = item["PhysicalResourceId"]
            value = resources[key]
            fields = {
                "AWS::IAM::Role": "RoleName",
                "AWS::Lambda::Function": "FunctionName",
                "AWS::Logs::LogGroup": "LogGroupName",
                "AWS::Events::Rule": "Name",
                "AWS::Glue::Table": "Name",
            }
            if value["Type"] in fields and physical != value["Properties"][fields[value["Type"]]]:
                raise ValueError("recovery_physical_identity_mismatch")
            if (
                value["Type"] == "AWS::SQS::Queue"
                and physical
                != f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/" + value["Properties"]["QueueName"]
            ):
                raise ValueError("recovery_queue_identity_mismatch")
            found[key] = physical
    if set(found) != set(resources) or set(found) & set(retained_identifiers()):
        raise ValueError("recovery_ownership_not_exact_21")
    found.update(retained_identifiers())
    return found


def verify_external(session, receipt):
    cfn = session.client("cloudformation")
    old = cfn.describe_stacks(StackName=audit.FAILED_STACK)["Stacks"]
    if (
        len(old) != 1
        or old[0]["StackId"] != audit.FAILED_STACK
        or old[0]["StackStatus"] != "ROLLBACK_COMPLETE"
    ):
        raise ValueError("old_stack_changed")
    if digest(live_template(cfn, audit.FAILED_STACK)) != receipt["snapshot"]["failed_template_hash"]:
        raise ValueError("old_template_changed")
    iam = session.client("iam")
    for role in ROLES:
        key = "Proxy" + role.title() + "Boundary"
        before = receipt["snapshot"]["policies"][key]
        value = iam.get_policy(PolicyArn=before["arn"])["Policy"]
        if (
            value["PolicyId"] != before["policy_id"]
            or value["DefaultVersionId"] != before["version"]
            or value.get("AttachmentCount") != 0
            or value.get("PermissionsBoundaryUsageCount") != 1
        ):
            raise ValueError("retained_boundary_replaced_modified_or_extra_use")
        entities = []
        for page in audit.pages(
            iam, "list_entities_for_policy", PolicyArn=before["arn"], PolicyUsageFilter="PermissionsBoundary"
        ):
            if page.get("PolicyUsers") or page.get("PolicyGroups"):
                raise ValueError("foreign_boundary_entities")
            entities.extend(page.get("PolicyRoles", []))
        if len(entities) != 1 or entities[0]["RoleName"] != "connectivity-copilot-proxy-" + role:
            raise ValueError("foreign_boundary_role")
    attrs = session.client("sqs").get_queue_attributes(
        QueueUrl=retained_identifiers()["ProxyDeadLetterQueue"], AttributeNames=["All"]
    )["Attributes"]
    if any(attrs.get(key) != value for key, value in receipt["snapshot"]["queue"].items()):
        raise ValueError("retained_dlq_changed")
    if any(attrs.get(key) for key in ("Policy", "RedrivePolicy", "RedriveAllowPolicy", "KmsMasterKeyId")):
        raise ValueError("retained_dlq_security_drift")


def checked_changes(session, receipt):
    cfn = session.client("cloudformation")
    status, changes = all_changes(cfn, receipt["change_set"], receipt["stack_id"])
    if status["ChangeSetId"] != receipt["change_set"] or status["Status"] != "CREATE_COMPLETE":
        raise ValueError("recovery_changeset_not_ready")
    actual = document(
        cfn.get_template(
            ChangeSetName=receipt["change_set"], StackName=receipt["stack_id"], TemplateStage="Original"
        )["TemplateBody"]
    )
    audit.validate_changes(receipt, changes, actual)
    return status, digest(changes)


def prepare(session, artifact_receipt, receipt_path, *, root=ROOT, sleep=time.sleep):
    fd = os.open(receipt_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    save(
        receipt_path,
        {"schema_version": "proxy-recovery-apply-1", "status": "auditing", "execution_intent": False},
    )
    result = audit.collect(session, artifact_receipt, root)
    full = base.build(result["artifact"], root)
    nonce = uuid.uuid4().hex
    result.update(
        schema_version="proxy-recovery-apply-1",
        status="preparing",
        full=full,
        change_set="proxy-recovery-" + nonce,
        execution_intent=False,
        create_token=nonce,
        cloud_mutations=True,
        apply_supported=True,
    )
    body = json.dumps(result["desired"], separators=(",", ":"))
    if len(body.encode()) > 51200:
        raise ValueError("inline_template_size_limit")
    if source_pin(root) != result["source"] or audit.snapshot(session, full) != result["snapshot"]:
        raise ValueError("recovery_changed_before_create_preview")
    save(receipt_path, result)
    response = session.client("cloudformation").create_change_set(
        StackName=STACK,
        ChangeSetName=result["change_set"],
        ChangeSetType="CREATE",
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        ClientToken=nonce,
    )
    result.update(change_set=response["Id"], stack_id=response["StackId"])
    save(receipt_path, result)
    for _ in range(60):
        status, _ = all_changes(session.client("cloudformation"), result["change_set"], result["stack_id"])
        base.progress("recovery-prepare", status["Status"])
        if status["Status"] == "CREATE_COMPLETE":
            break
        if status["Status"] not in ("CREATE_PENDING", "CREATE_IN_PROGRESS"):
            raise ValueError("recovery_preview_failed")
        sleep(2)
    else:
        raise TimeoutError("recovery_preview_timeout_inspect_saved_receipt_no_recreate")
    status, result["changes_sha256"] = checked_changes(session, result)
    state = stack(session)
    if (
        status["ExecutionStatus"] != "AVAILABLE"
        or state is None
        or state["stack_id"] != result["stack_id"]
        or state["status"] != "REVIEW_IN_PROGRESS"
    ):
        raise ValueError("recovery_preview_not_available")
    if (
        audit.snapshot(session, full, preview_stack_id=result["stack_id"]) != result["snapshot"]
        or source_pin(root) != result["source"]
    ):
        raise ValueError("recovery_changed_during_prepare")
    result.update(status="prepared", review_state=state)
    save(receipt_path, result)
    return result


def execute(session, receipt_path, *, root=ROOT, sleep=time.sleep):
    identity(session)
    if receipt_path.is_symlink() or receipt_path.stat().st_mode & 0o077:
        raise ValueError("private_receipt_required")
    receipt = json.loads(receipt_path.read_text())
    if receipt.get("schema_version") != "proxy-recovery-apply-1" or receipt.get("status") not in (
        "prepared",
        "executing",
        "complete",
    ):
        raise ValueError("prepared_recovery_receipt_required")
    if source_pin(root) != receipt["source"]:
        raise ValueError("source_changed_since_recovery_prepare")
    artifact = base.artifact(session, Path(receipt["artifact_receipt"]), root=root)
    full = base.build(artifact, root)
    desired = plan(
        full,
        receipt["snapshot"]["inventory"],
        stack_status="ROLLBACK_COMPLETE",
        absent_logs=set(receipt["snapshot"]["absent_logs"]),
    )["template"]
    if (
        artifact != receipt["artifact"]
        or full != receipt["full"]
        or desired != receipt["desired"]
        or digest(desired) != receipt["template_sha256"]
        or digest(receipt["snapshot"]) != receipt["snapshot_sha256"]
    ):
        raise ValueError("saved_recovery_plan_drift")
    if receipt["status"] == "complete":
        verify_complete(session, receipt)
        return receipt
    review = base.review(session, full)
    if review["policy_hashes"] != receipt["review"]["policy_hashes"] or not review["passed"]:
        raise ValueError("recovery_policy_review_drift")
    status, changes_hash = checked_changes(session, receipt)
    if changes_hash != receipt["changes_sha256"]:
        raise ValueError("recovery_changes_drift")
    if status["ExecutionStatus"] == "AVAILABLE":
        if (
            stack(session) != receipt["review_state"]
            or source_pin(root) != receipt["source"]
            or audit.snapshot(session, full, preview_stack_id=receipt["stack_id"]) != receipt["snapshot"]
        ):
            raise ValueError("recovery_state_changed_before_execute")
        receipt.update(
            status="executing",
            execution_intent=True,
            execute_token="execute-" + hashlib.sha256(receipt["change_set"].encode()).hexdigest(),
        )
        save(receipt_path, receipt)
        session.client("cloudformation").execute_change_set(
            ChangeSetName=receipt["change_set"],
            StackName=receipt["stack_id"],
            ClientRequestToken=receipt["execute_token"],
            DisableRollback=False,
        )
    elif not receipt["execution_intent"] or status["ExecutionStatus"] not in (
        "EXECUTE_IN_PROGRESS",
        "EXECUTE_COMPLETE",
    ):
        raise ValueError("unexpected_recovery_execution_state")
    for _ in range(180):
        current = stack(session)
        if current is None or current["stack_id"] != receipt["stack_id"]:
            raise ValueError("recovery_stack_disappeared")
        base.progress("recovery-execute", current["status"])
        if current["status"] == "CREATE_COMPLETE":
            break
        if current["status"] != "CREATE_IN_PROGRESS":
            raise ValueError("recovery_stack_failed_or_rolled_back")
        sleep(5)
    else:
        raise TimeoutError("recovery_execution_timeout_resume_same_receipt")
    status, final_hash = checked_changes(session, receipt)
    if status["ExecutionStatus"] != "EXECUTE_COMPLETE" or final_hash != receipt["changes_sha256"]:
        raise ValueError("recovery_changeset_incomplete")
    receipt.update(status="complete", verified=verify_complete(session, receipt))
    save(receipt_path, receipt)
    return receipt


def verify_complete(session, receipt):
    desired = receipt["full"]
    state = stack(session)
    if (
        state is None
        or state["status"] != "CREATE_COMPLETE"
        or live_template(session.client("cloudformation"), STACK) != receipt["desired"]
    ):
        raise ValueError("proxy_stack_not_exact_complete_plan")
    present = ownership(session, receipt)
    named_types = {
        "AWS::Lambda::Function",
        "AWS::IAM::Role",
        "AWS::IAM::ManagedPolicy",
        "AWS::Logs::LogGroup",
        "AWS::SQS::Queue",
        "AWS::Events::Rule",
        "AWS::Glue::Table",
    }
    if {name for name in present if desired["Resources"][name]["Type"] in named_types} != {
        name for name, value in desired["Resources"].items() if value["Type"] in named_types
    }:
        raise ValueError("named_proxy_resource_missing")
    lam, iam = session.client("lambda"), session.client("iam")
    for kind in ROLES:
        prefix, name = "Proxy" + kind.title(), "connectivity-copilot-proxy-" + kind
        fn = lam.get_function_configuration(FunctionName=name)
        expected = desired["Resources"][prefix + "Function"]["Properties"]
        concurrency = lam.get_function_concurrency(FunctionName=name)
        if (
            concurrency.get("ReservedConcurrentExecutions") != 0
            or fn.get("Handler") != expected["Handler"]
            or fn.get("State") != "Active"
            or fn.get("LastUpdateStatus") != "Successful"
            or fn.get("Role") != f"arn:aws:iam::{ACCOUNT}:role/{name}"
            or any(fn.get(key) != expected[key] for key in ("Runtime", "Timeout", "MemorySize"))
            or fn.get("Environment", {}).get("Variables")
            != {
                **expected["Environment"]["Variables"],
                **(
                    {
                        "PROXY_JOBS_QUEUE_URL": session.client("sqs").get_queue_url(
                            QueueName="connectivity-copilot-proxy-jobs", QueueOwnerAWSAccountId=ACCOUNT
                        )["QueueUrl"]
                    }
                    if kind == "dispatcher"
                    else {}
                ),
            }
            or fn.get("CodeSha256") != base64.b64encode(bytes.fromhex(receipt["artifact"]["sha256"])).decode()
        ):
            raise ValueError("proxy_function_not_inert_exact_artifact")
        role = iam.get_role(RoleName=name)["Role"]
        arn = f"arn:aws:iam::{ACCOUNT}:policy/{name}-boundary"
        if (
            role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn") != arn
            or document(role["AssumeRolePolicyDocument"])
            != desired["Resources"][prefix + "Role"]["Properties"]["AssumeRolePolicyDocument"]
        ):
            raise ValueError("proxy_role_boundary_or_trust_mismatch")
        attached = [
            item
            for page in iam.get_paginator("list_attached_role_policies").paginate(RoleName=name)
            for item in page.get("AttachedPolicies", [])
        ]
        names = [
            item
            for page in iam.get_paginator("list_role_policies").paginate(RoleName=name)
            for item in page.get("PolicyNames", [])
        ]
        expected_policies = {
            value["PolicyName"]: value["PolicyDocument"]
            for value in desired["Resources"][prefix + "Role"]["Properties"]["Policies"]
        }
        if attached or set(names) != set(expected_policies) or len(names) != len(expected_policies):
            raise ValueError("proxy_role_policy_names_drift")
        for policy_name, policy in expected_policies.items():
            if (
                document(iam.get_role_policy(RoleName=name, PolicyName=policy_name)["PolicyDocument"])
                != policy
            ):
                raise ValueError("proxy_inline_policy_drift")
        version = iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"]
        boundary_doc = document(
            iam.get_policy_version(PolicyArn=arn, VersionId=version)["PolicyVersion"]["Document"]
        )
        if (
            boundary_doc != desired["Resources"][prefix + "Boundary"]["Properties"]["PolicyDocument"]
            or iam.get_policy(PolicyArn=arn)["Policy"]["DefaultVersionId"] != version
        ):
            raise ValueError("proxy_boundary_document_drift")
    for kind in ("dispatcher", "purge"):
        if (
            session.client("events").describe_rule(Name="connectivity-copilot-proxy-" + kind)["State"]
            != "DISABLED"
        ):
            raise ValueError("proxy_rule_activated")
    mappings = [
        item
        for page in lam.get_paginator("list_event_source_mappings").paginate(
            FunctionName="connectivity-copilot-proxy-consumer"
        )
        for item in page.get("EventSourceMappings", [])
    ]
    if len(mappings) != 1 or mappings[0]["State"] != "Disabled":
        raise ValueError("proxy_consumer_mapping_not_disabled")
    owned = ownership(session, receipt)
    if set(owned) != set(desired["Resources"]):
        raise ValueError("incomplete_proxy_resource_ownership")
    for logical, name in [
        ("ProxyJobsQueue", "connectivity-copilot-proxy-jobs"),
        ("ProxyDeadLetterQueue", "connectivity-copilot-proxy-dlq"),
    ]:
        attrs = session.client("sqs").get_queue_attributes(QueueUrl=owned[logical], AttributeNames=["All"])[
            "Attributes"
        ]
        expected_queue = desired["Resources"][logical]["Properties"]
        if (
            attrs.get("SqsManagedSseEnabled") != "true"
            or attrs.get("Policy")
            or attrs.get("MessageRetentionPeriod") != str(expected_queue["MessageRetentionPeriod"])
            or any(
                attrs.get(key) is None or int(attrs[key]) != 0
                for key in (
                    "ApproximateNumberOfMessages",
                    "ApproximateNumberOfMessagesNotVisible",
                    "ApproximateNumberOfMessagesDelayed",
                )
            )
        ):
            raise ValueError("queue_not_empty_private_encrypted_plan")
        if logical == "ProxyJobsQueue":
            redrive = json.loads(attrs.get("RedrivePolicy", "{}"))
            if (
                attrs.get("VisibilityTimeout") != "5400"
                or redrive.get("maxReceiveCount") not in {5, "5"}
                or redrive.get("deadLetterTargetArn")
                != f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-proxy-dlq"
            ):
                raise ValueError("jobs_queue_redrive_or_visibility_drift")
    integrations = {
        physical
        for logical, physical in ownership(session, receipt).items()
        if logical == "ProxyIngressIntegration"
    }
    for page in session.client("apigatewayv2").get_paginator("get_routes").paginate(ApiId=API):
        if any(
            route.get("Target", "").removeprefix("integrations/") in integrations
            or route.get("RouteKey", "").startswith(("POST /v1/ingest/", "ANY /v1/ingest/"))
            for route in page.get("Items", [])
        ):
            raise ValueError("proxy_ingest_route_activated")
    engine_guard(session)
    verify_external(session, receipt)
    for kind in ROLES:
        name = "/aws/lambda/connectivity-copilot-proxy-" + kind
        found = [
            row
            for page in audit.pages(session.client("logs"), "describe_log_groups", logGroupNamePrefix=name)
            for row in page.get("logGroups", [])
            if row["logGroupName"] == name
        ]
        if len(found) != 1 or found[0].get("retentionInDays") != 14 or found[0].get("storedBytes") != 0:
            raise ValueError("recovery_log_group_not_empty_reviewed_retention")
    return {"state": state, "inert": True, "iceberg": verify_iceberg(session)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "execute"])
    parser.add_argument("--artifact-receipt", type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare" and not args.artifact_receipt:
        parser.error("prepare requires --artifact-receipt")
    session = boto3.Session(region_name=REGION)
    session._session.set_default_client_config(
        Config(connect_timeout=5, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 3})
    )
    result = (
        prepare(session, args.artifact_receipt, args.receipt)
        if args.action == "prepare"
        else execute(session, args.receipt)
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "stack_id": result.get("stack_id"),
                "inert": result.get("verified", {}).get("inert", False),
            }
        )
    )


if __name__ == "__main__":
    main()
