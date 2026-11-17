"""Guarded named-worker IAM change set. prepare creates a plan; execute applies it.

No calls on import, artifact upload, direct IAM mutations, or general IAM editor.
Use only a clean committed checkout; receipts contain rollback state, not secrets.
"""

import argparse
import copy
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import unquote

import boto3
from botocore.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_artifacts import clean_commit, git, live_template, stack_state  # noqa: E402
from worker_iam_guard import (  # noqa: E402
    ACCOUNT,
    BOUNDARY,
    ROLE,
    ROOT,
    desired_template,
    digest,
    guard_iam_delta,
    rollback_template,
)

REGION = "us-east-1"
STACK = "ConnectivityCopilotTenants"
ROLE_NAME = "connectivity-copilot-tenant-worker"
BOUNDARY_ARN = f"arn:aws:iam::{ACCOUNT}:policy/connectivity-copilot-tenant-worker-baseline-boundary"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as output:
            json.dump(value, output, indent=2, default=str)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def source_pin(root):
    commit = clean_commit(root)
    records = {}
    for name in git("ls-files", "-z", root=root).decode().split("\0"):
        if not name:
            continue
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("tracked_source_must_be_regular_file")
        records[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"commit": commit, "tree_sha256": digest(records)}


def identity(session):
    if session.region_name != REGION or session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise ValueError("unexpected_account_or_region")


def document(value):
    return json.loads(unquote(value)) if isinstance(value, str) else value


def iam_snapshot(iam):
    role = iam.get_role(RoleName=ROLE_NAME)["Role"]
    names = sorted(
        name
        for page in iam.get_paginator("list_role_policies").paginate(RoleName=ROLE_NAME)
        for name in page.get("PolicyNames", [])
    )
    if len(names) != len(set(names)):
        raise ValueError("duplicate_inline_policy_names")
    attached = sorted(
        (
            policy
            for page in iam.get_paginator("list_attached_role_policies").paginate(RoleName=ROLE_NAME)
            for policy in page.get("AttachedPolicies", [])
        ),
        key=lambda value: value["PolicyArn"],
    )
    inline = {
        name: document(iam.get_role_policy(RoleName=ROLE_NAME, PolicyName=name)["PolicyDocument"])
        for name in names
    }
    boundary_arn = role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn")
    boundary = None
    if boundary_arn:
        policy = iam.get_policy(PolicyArn=boundary_arn)["Policy"]
        version = iam.get_policy_version(PolicyArn=boundary_arn, VersionId=policy["DefaultVersionId"])[
            "PolicyVersion"
        ]
        if iam.get_policy(PolicyArn=boundary_arn)["Policy"]["DefaultVersionId"] != policy["DefaultVersionId"]:
            raise ValueError("boundary_version_changed_during_read")
        boundary = {
            "arn": boundary_arn,
            "version_id": policy["DefaultVersionId"],
            "document": document(version["Document"]),
        }
    normalized = {
        "Arn": role["Arn"],
        "Trust": document(role["AssumeRolePolicyDocument"]),
        "InlinePolicyNames": names,
        "Boundary": boundary_arn,
    }
    stable_role = {key: role.get(key) for key in ("Arn", "RoleName", "RoleId", "Path", "MaxSessionDuration")}
    stable_role["Tags"] = sorted(role.get("Tags", []), key=lambda tag: (tag["Key"], tag["Value"]))
    return {
        "role": normalized,
        "stable_role": stable_role,
        "inline": inline,
        "attached": attached,
        "boundary": boundary,
    }


def review_policies(analyzer, desired):
    policies = {
        "generated": desired["Resources"][ROLE]["Properties"]["Policies"][-1]["PolicyDocument"],
        "boundary": desired["Resources"][BOUNDARY]["Properties"]["PolicyDocument"],
    }
    result = {}
    for name, policy in policies.items():
        pages = analyzer.get_paginator("validate_policy").paginate(
            policyDocument=json.dumps(policy), policyType="IDENTITY_POLICY", locale="EN"
        )
        findings = []
        for index, page in enumerate(pages):
            if index >= 100:
                raise ValueError("policy_review_pagination_bound")
            findings.extend(page.get("findings", []))
        result[name] = {"policy_sha256": digest(policy), "findings": findings}
        if any(f.get("findingType") not in {"WARNING", "SUGGESTION"} for f in findings):
            raise ValueError("access_analyzer_error_or_security_warning:" + name)
    return result


def all_changes(cfn, change_set, stack_id):
    headers, result = None, []
    for index, page in enumerate(
        cfn.get_paginator("describe_change_set").paginate(ChangeSetName=change_set, StackName=stack_id)
    ):
        if index >= 100:
            raise ValueError("changeset_pagination_bound")
        current = {key: page.get(key) for key in ("ChangeSetId", "StackId", "Status", "ExecutionStatus")}
        if headers is not None and headers != current:
            raise ValueError("inconsistent_changeset_pages")
        headers = current
        result.extend(page.get("Changes", []))
    if not headers or headers["StackId"] != stack_id:
        raise ValueError("changeset_stack_mismatch")
    return headers, result


def progress(phase, status):
    print(json.dumps({"operation": "worker-iam", "phase": phase, "status": status}), flush=True)


def check_saved_change(cfn, receipt, root):
    status, entries = all_changes(cfn, receipt["change_set"], receipt["state"]["stack_id"])
    if status["ChangeSetId"] != receipt["change_set"] or status["Status"] != "CREATE_COMPLETE":
        raise ValueError("saved_changeset_unavailable")
    saved = document(
        cfn.get_template(
            ChangeSetName=receipt["change_set"],
            StackName=receipt["state"]["stack_id"],
            TemplateStage="Original",
        )["TemplateBody"]
    )
    if saved != receipt["desired"] or digest(entries) != receipt["changes_sha256"]:
        raise ValueError("changeset_template_or_changes_changed")
    guard_iam_delta(receipt["original"], saved, entries, root=root, enable_mcp=receipt["enable_mcp"])
    return status


def prepare(session, receipt_path, *, enable_mcp=False, root=ROOT, sleep=time.sleep, polls=30):
    identity(session)
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ValueError("receipt_exists_choose_new_path")
    source = source_pin(root)
    cfn, iam = session.client("cloudformation"), session.client("iam")
    state, original = stack_state(cfn, STACK), live_template(cfn, STACK)
    before = iam_snapshot(iam)
    desired, plan = desired_template(
        original,
        before["role"],
        before["inline"].get("TenantResources"),
        before["attached"],
        root=root,
        enable_mcp=enable_mcp,
    )
    review = review_policies(session.client("accessanalyzer"), desired)
    body = json.dumps(desired, separators=(",", ":"))
    if len(body.encode()) > 51200:
        raise ValueError("template_exceeds_inline_limit_no_implicit_upload")
    name, token = "worker-baseline-" + uuid.uuid4().hex, str(uuid.uuid4())
    receipt = {
        "schema_version": "worker-iam-execution-1",
        "status": "preparing",
        "source": source,
        "account": ACCOUNT,
        "region": REGION,
        "enable_mcp": enable_mcp,
        "state": state,
        "original": original,
        "desired": desired,
        "original_sha256": digest(original),
        "desired_sha256": digest(desired),
        "iam_before": before,
        "iam_before_sha256": digest(before),
        "plan": plan,
        "review": review,
        "change_set": name,
        "create_token": token,
        "rollback": {
            "role_only_template": rollback_template(desired, plan, root=root),
            "original_template": original,
        },
        "execution_intent": False,
    }
    save(receipt_path, receipt)
    response = cfn.create_change_set(
        StackName=state["stack_id"],
        ChangeSetName=name,
        ChangeSetType="UPDATE",
        TemplateBody=body,
        Capabilities=["CAPABILITY_NAMED_IAM"],
        Parameters=[{"ParameterKey": key, "UsePreviousValue": True} for key in state["parameters"]],
        ClientToken=token,
    )
    receipt["change_set"] = response["Id"]
    save(receipt_path, receipt)
    for _ in range(polls):
        status, entries = all_changes(cfn, receipt["change_set"], state["stack_id"])
        progress("prepare", status["Status"])
        if status["Status"] == "CREATE_COMPLETE":
            break
        if status["Status"] not in {"CREATE_PENDING", "CREATE_IN_PROGRESS"}:
            raise ValueError("changeset_creation_failed")
        sleep(2)
    else:
        raise TimeoutError("changeset_creation_not_complete_receipt_preserved")
    if status["ExecutionStatus"] != "AVAILABLE":
        raise ValueError("changeset_not_available")
    guard_iam_delta(original, desired, entries, root=root, enable_mcp=enable_mcp)
    receipt["changes_sha256"] = digest(entries)
    check_saved_change(cfn, receipt, root)
    if (
        stack_state(cfn, STACK) != state
        or live_template(cfn, STACK) != original
        or iam_snapshot(iam) != before
        or source_pin(root) != source
    ):
        raise ValueError("state_changed_during_prepare")
    receipt["status"] = "prepared"
    save(receipt_path, receipt)
    return receipt


def final_iam(iam, receipt):
    actual = iam_snapshot(iam)
    expected_inline = {
        policy["PolicyName"]: policy["PolicyDocument"]
        for policy in receipt["desired"]["Resources"][ROLE]["Properties"]["Policies"]
    }
    expected_role = copy.deepcopy(receipt["iam_before"]["role"])
    expected_role.update(InlinePolicyNames=sorted(expected_inline), Boundary=BOUNDARY_ARN)
    if (
        actual["role"] != expected_role
        or actual["stable_role"] != receipt["iam_before"]["stable_role"]
        or actual["inline"] != expected_inline
        or actual["attached"]
        or not actual["boundary"]
        or actual["boundary"]["arn"] != BOUNDARY_ARN
        or actual["boundary"]["document"]
        != receipt["desired"]["Resources"][BOUNDARY]["Properties"]["PolicyDocument"]
    ):
        raise ValueError("deployed_iam_readback_mismatch")
    return actual


def execute(session, receipt_path, *, root=ROOT, sleep=time.sleep, polls=180):
    identity(session)
    if receipt_path.is_symlink() or os.stat(receipt_path).st_mode & 0o077:
        raise ValueError("private_regular_receipt_required")
    receipt = json.loads(receipt_path.read_text())
    if (
        receipt.get("schema_version") != "worker-iam-execution-1"
        or receipt.get("status") not in {"prepared", "executing", "complete"}
        or receipt.get("account") != ACCOUNT
        or receipt.get("region") != REGION
        or type(receipt.get("enable_mcp")) is not bool
    ):
        raise ValueError("prepared_execution_receipt_required")
    if source_pin(root) != receipt["source"]:
        raise ValueError("source_changed_since_prepare")
    for name in ("original", "desired", "iam_before"):
        if digest(receipt[name]) != receipt[name + "_sha256"]:
            raise ValueError("saved_snapshot_changed")
    before = receipt["iam_before"]
    desired, plan = desired_template(
        receipt["original"],
        before["role"],
        before["inline"].get("TenantResources"),
        before["attached"],
        root=root,
        enable_mcp=receipt["enable_mcp"],
    )
    if desired != receipt["desired"] or plan != receipt["plan"]:
        raise ValueError("saved_plan_changed")
    cfn, iam = session.client("cloudformation"), session.client("iam")
    if receipt["status"] == "complete":
        if stack_state(cfn, STACK) != receipt["completed_state"] or live_template(cfn, STACK) != desired:
            raise ValueError("completed_stack_changed")
        final_iam(iam, receipt)
        return receipt
    # Fresh validation cannot be replaced by a saved 'approved' flag.
    review_policies(session.client("accessanalyzer"), desired)
    status = check_saved_change(cfn, receipt, root)
    execution = status["ExecutionStatus"]
    if execution == "AVAILABLE":
        if (
            stack_state(cfn, STACK) != receipt["state"]
            or live_template(cfn, STACK) != receipt["original"]
            or iam_snapshot(iam) != before
        ):
            raise ValueError("stack_nonce_template_or_iam_drift")
        if source_pin(root) != receipt["source"]:
            raise ValueError("source_changed_before_execution")
        receipt.update(
            status="executing",
            execution_intent=True,
            execute_token="execute-" + hashlib.sha256(receipt["change_set"].encode()).hexdigest(),
        )
        save(receipt_path, receipt)  # Persist intent BEFORE the operation; recover lost ACK safely.
        cfn.execute_change_set(
            ChangeSetName=receipt["change_set"],
            StackName=receipt["state"]["stack_id"],
            ClientRequestToken=receipt["execute_token"],
            DisableRollback=False,
        )
    elif not receipt["execution_intent"] or execution not in {"EXECUTE_IN_PROGRESS", "EXECUTE_COMPLETE"}:
        raise ValueError("unexpected_changeset_execution_state")
    for _ in range(polls):
        state = cfn.describe_stacks(StackName=receipt["state"]["stack_id"])["Stacks"][0]
        if state["StackId"] != receipt["state"]["stack_id"]:
            raise ValueError("stack_identity_changed")
        progress("execute", state["StackStatus"])
        if state["StackStatus"] == "UPDATE_COMPLETE":
            break
        if state["StackStatus"] != "UPDATE_IN_PROGRESS":
            raise ValueError("stack_update_failed_or_rolled_back")
        sleep(5)
    else:
        raise TimeoutError("stack_update_in_progress_resume_same_receipt")
    if live_template(cfn, STACK) != desired:
        raise ValueError("deployed_template_mismatch")
    status = check_saved_change(cfn, receipt, root)
    if status["ExecutionStatus"] != "EXECUTE_COMPLETE":
        raise ValueError("changeset_not_executed_to_completion")
    receipt["iam_after"] = final_iam(iam, receipt)
    receipt.update(status="complete", completed_state=stack_state(cfn, STACK))
    save(receipt_path, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "execute"])
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--enable-mcp", action="store_true", help="prepare ONLY: set TenantApi MCP_ENABLED=1")
    args = parser.parse_args()
    if args.action == "execute" and args.enable_mcp:
        parser.error("execute uses the pinned MCP choice from its receipt")
    session = boto3.Session(region_name=REGION)
    session._session.set_default_client_config(
        Config(retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=5, read_timeout=30)
    )
    result = (
        prepare(session, args.receipt, enable_mcp=args.enable_mcp)
        if args.action == "prepare"
        else execute(session, args.receipt)
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "receipt": str(args.receipt),
                "source_commit": result["source"]["commit"],
            }
        )
    )


if __name__ == "__main__":
    main()
