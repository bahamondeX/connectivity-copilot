"""Read-only recovery preflight and private local receipt. Never creates/executes CFN.

No calls on import. 'audit' reads AWS; 'check' re-reads and rejects any drift.
This is not a live deployment runner. Apply remains intentionally unavailable.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "infra"))
import apply_inactive_proxy as base  # noqa: E402
from apply_worker_iam import document, identity, save, source_pin  # noqa: E402
from plan_proxy_recovery import plan, retained_identifiers  # noqa: E402
from proxy_release import ACCOUNT, BUCKET, REGION, ROLES  # noqa: E402
from worker_iam_guard import digest  # noqa: E402

FAILED_STACK = (
    "arn:aws:cloudformation:us-east-1:414135856271:stack/ConnectivityCopilotProxy/"
    "eefe4d00-e28f-11f1-ae9a-0effc48c0505"
)
NEW_STACK = "ConnectivityCopilotProxyRecovery"


def absent(client, method, kwargs, codes):
    if base.probe(client, method, kwargs, codes) is not None:
        raise ValueError("new_resource_collision:" + method)


def pages(client, operation, **kwargs):
    for index, page in enumerate(client.get_paginator(operation).paginate(**kwargs)):
        if index >= 100:
            raise ValueError("pagination_limit")
        yield page


def snapshot(session, full, *, preview_stack_id=None):
    """Service facts, never CFN DELETE_SKIPPED interpreted as physical existence."""
    identity(session)
    cfn = session.client("cloudformation")
    stacks = cfn.describe_stacks(StackName=FAILED_STACK)["Stacks"]
    if (
        len(stacks) != 1
        or stacks[0]["StackId"] != FAILED_STACK
        or stacks[0]["StackStatus"] != "ROLLBACK_COMPLETE"
    ):
        raise ValueError("failed_stack_identity_or_state_changed")
    if preview_stack_id is None:
        absent(cfn, "describe_stacks", {"StackName": NEW_STACK}, {"ValidationError"})
    else:
        preview = cfn.describe_stacks(StackName=NEW_STACK)["Stacks"]
        if (
            len(preview) != 1
            or preview[0]["StackId"] != preview_stack_id
            or preview[0]["StackStatus"] != "REVIEW_IN_PROGRESS"
        ):
            raise ValueError("unexpected_recovery_preview")
    old_template = document(
        cfn.get_template(StackName=FAILED_STACK, TemplateStage="Original")["TemplateBody"]
    )
    expected_old = json.loads(json.dumps(full))
    table = expected_old["Resources"]["ProxyEventsTable"]["Properties"]
    table.pop("Name")
    table["TableInput"] = {"Name": "proxy_events", "TableType": "EXTERNAL_TABLE"}
    if old_template != expected_old:
        raise ValueError("failed_stack_template_changed")
    iam = session.client("iam")
    inventory, policies = {}, {}
    expected = retained_identifiers()
    for role in ROLES:
        prefix, name = "Proxy" + role.title(), "connectivity-copilot-proxy-" + role
        arn = expected[prefix + "Boundary"]
        value = iam.get_policy(PolicyArn=arn)["Policy"]
        if (
            value["Arn"] != arn
            or value.get("AttachmentCount") != 0
            or value.get("PermissionsBoundaryUsageCount") != 0
        ):
            raise ValueError("retained_boundary_identity_or_use")
        version = value["DefaultVersionId"]
        policy = document(
            iam.get_policy_version(PolicyArn=arn, VersionId=version)["PolicyVersion"]["Document"]
        )
        if policy != full["Resources"][prefix + "Boundary"]["Properties"]["PolicyDocument"]:
            raise ValueError("retained_boundary_policy_drift")
        again = iam.get_policy(PolicyArn=arn)["Policy"]
        if any(
            again.get(key) != value.get(key)
            for key in (
                "PolicyId",
                "Arn",
                "DefaultVersionId",
                "AttachmentCount",
                "PermissionsBoundaryUsageCount",
                "UpdateDate",
            )
        ):
            raise ValueError("retained_boundary_changed_during_read")
        policies[prefix + "Boundary"] = {
            "arn": arn,
            "policy_id": value["PolicyId"],
            "version": version,
            "sha256": digest(policy),
        }
        inventory[prefix + "Boundary"] = {"physical_id": arn, "properties_match": True, "unused": True}
        absent(iam, "get_role", {"RoleName": name}, {"NoSuchEntity", "NoSuchEntityException"})
        absent(
            session.client("lambda"),
            "get_function_configuration",
            {"FunctionName": name},
            {"ResourceNotFoundException"},
        )
        for page in pages(
            session.client("logs"), "describe_log_groups", logGroupNamePrefix="/aws/lambda/" + name
        ):
            if any(v["logGroupName"] == "/aws/lambda/" + name for v in page.get("logGroups", [])):
                raise ValueError("new_log_group_collision")
    sqs = session.client("sqs")
    url = expected["ProxyDeadLetterQueue"]
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
    arn = f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-proxy-dlq"
    if (
        attrs.get("QueueArn") != arn
        or attrs.get("MessageRetentionPeriod") != "1209600"
        or attrs.get("SqsManagedSseEnabled") != "true"
        or any(attrs.get(key) for key in ("Policy", "RedrivePolicy", "RedriveAllowPolicy", "KmsMasterKeyId"))
        or any(
            attrs.get(key) != "0"
            for key in (
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
                "ApproximateNumberOfMessagesDelayed",
            )
        )
        or not attrs.get("CreatedTimestamp")
    ):
        raise ValueError("retained_queue_drift_or_activity")
    inventory["ProxyDeadLetterQueue"] = {"physical_id": url, "properties_match": True, "empty": True}
    absent(
        sqs,
        "get_queue_url",
        {"QueueName": "connectivity-copilot-proxy-jobs", "QueueOwnerAWSAccountId": ACCOUNT},
        {"AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"},
    )
    for role in ("dispatcher", "purge"):
        absent(
            session.client("events"),
            "describe_rule",
            {"Name": "connectivity-copilot-proxy-" + role},
            {"ResourceNotFoundException"},
        )
    absent(
        session.client("glue"),
        "get_table",
        {"DatabaseName": "connectivity_copilot", "Name": "proxy_events"},
        {"EntityNotFoundException"},
    )
    objects = session.client("s3").list_objects_v2(
        Bucket=BUCKET, Prefix="warehouse/proxy_events/", MaxKeys=1, ExpectedBucketOwner=ACCOUNT
    )
    if objects.get("Contents") or objects.get("KeyCount") != 0 or objects.get("IsTruncated") is not False:
        raise ValueError("warehouse_absence_not_proven")
    api = session.client("apigatewayv2")
    token = None
    routes = []
    for _ in range(100):
        response = api.get_routes(ApiId=base.API, **({"NextToken": token} if token else {}))
        routes.extend(response.get("Items", []))
        token = response.get("NextToken")
        if not token:
            break
    else:
        raise ValueError("route_pagination_limit")
    if any("/ingest" in value["RouteKey"] for value in routes):
        raise ValueError("ingest_route_already_exists")
    integrations = []
    token = None
    for _ in range(100):
        response = api.get_integrations(ApiId=base.API, **({"NextToken": token} if token else {}))
        integrations.extend(response.get("Items", []))
        token = response.get("NextToken")
        if not token:
            break
    else:
        raise ValueError("integration_pagination_limit")
    ingress_arn = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:connectivity-copilot-proxy-ingest"
    if any(ingress_arn in value.get("IntegrationUri", "") for value in integrations):
        raise ValueError("existing_unowned_proxy_integration")
    base.engine_guard(session)
    identity(session)
    return {
        "failed_stack_id": FAILED_STACK,
        "failed_template_hash": digest(old_template),
        "inventory": inventory,
        "policies": policies,
        "queue": {
            key: attrs.get(key)
            for key in (
                "QueueArn",
                "CreatedTimestamp",
                "LastModifiedTimestamp",
                "MessageRetentionPeriod",
                "SqsManagedSseEnabled",
            )
        },
        "absent_logs": sorted("Proxy" + role.title() + "Log" for role in ROLES),
        "routes_sha256": digest(sorted(routes, key=lambda x: x["RouteId"])),
        "integrations_sha256": digest(sorted(integrations, key=lambda x: x["IntegrationId"])),
    }


def collect(session, artifact_receipt, root):
    identity(session)
    source = source_pin(root)
    artifact = base.artifact(session, artifact_receipt, root=root)
    full = base.build(artifact, root)
    before = snapshot(session, full)
    desired = plan(
        full, before["inventory"], stack_status="ROLLBACK_COMPLETE", absent_logs=set(before["absent_logs"])
    )["template"]
    review = base.review(session, full)
    if review.get("passed") is not True or len(review.get("checks", [])) != 100:
        raise ValueError("complete_iam_review_required")
    after = snapshot(session, full)
    if before != after or source_pin(root) != source:
        raise ValueError("preflight_changed_during_review")
    return {
        "schema_version": "proxy-recovery-audit-1",
        "status": "audited_not_prepared",
        "source": source,
        "artifact_receipt": str(artifact_receipt.resolve()),
        "artifact": artifact,
        "snapshot": before,
        "snapshot_sha256": digest(before),
        "desired": desired,
        "template_sha256": digest(desired),
        "review": review,
        "cloud_mutations": False,
        "apply_supported": False,
    }


def audit(session, artifact_receipt, receipt_path, *, root=ROOT):
    # Claim a new receipt before any remote reads. Failures leave a non-replayable marker.
    fd = os.open(receipt_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    save(receipt_path, {"status": "auditing_not_prepared", "apply_supported": False})
    result = collect(session, artifact_receipt, root)
    save(receipt_path, result)
    return result


def check(session, receipt_path, *, root=ROOT):
    if receipt_path.is_symlink() or receipt_path.stat().st_mode & 0o077:
        raise ValueError("private_receipt_required")
    saved = json.loads(receipt_path.read_text())
    if (
        saved.get("schema_version") != "proxy-recovery-audit-1"
        or saved.get("status") != "audited_not_prepared"
    ):
        raise ValueError("audited_receipt_required")
    fresh = collect(session, Path(saved["artifact_receipt"]), root)
    for key in ("source", "artifact", "snapshot", "snapshot_sha256", "desired", "template_sha256"):
        if saved.get(key) != fresh[key]:
            raise ValueError("recovery_receipt_drift:" + key)
    return fresh


def validate_changes(receipt, changes, actual_template):
    """Offline guard for a FUTURE reviewed CREATE plan; not permission to execute."""
    desired = receipt["desired"]
    if actual_template != desired or digest(desired) != receipt["template_sha256"]:
        raise ValueError("changeset_template_drift")
    if len(desired["Resources"]) != 21 or set(desired["Resources"]) & set(retained_identifiers()):
        raise ValueError("exact_21_resource_plan_required")
    seen = set()
    for item in changes:
        change = item["ResourceChange"]
        name = change["LogicalResourceId"]
        if (
            name in seen
            or name not in desired["Resources"]
            or change["Action"] != "Add"
            or change.get("Replacement") not in (None, "False")
            or change.get("ResourceType") != desired["Resources"][name]["Type"]
            or change.get("Scope")
            or change.get("Details")
        ):
            raise ValueError("unexpected_recovery_change")
        seen.add(name)
    if seen != set(desired["Resources"]):
        raise ValueError("incomplete_recovery_changes")


def execute(*args, **kwargs):
    raise ValueError("apply_disabled_pending_composite_readback_review_and_approval")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["audit", "check"])
    parser.add_argument("--artifact-receipt", type=Path)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "audit" and not args.artifact_receipt:
        parser.error("audit requires --artifact-receipt")
    session = boto3.Session(region_name=REGION)
    session._session.set_default_client_config(
        Config(connect_timeout=5, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 3})
    )
    result = (
        audit(session, args.artifact_receipt, args.receipt)
        if args.action == "audit"
        else check(session, args.receipt)
    )
    print(
        json.dumps(
            {key: result[key] for key in ("status", "cloud_mutations", "apply_supported", "template_sha256")}
        )
    )


if __name__ == "__main__":
    main()
