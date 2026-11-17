"""Executable, guarded artifact release. prepare writes S3/change sets; execute deploys.

No action occurs on import. Run only from a clean reviewed checkout. This never
changes IAM, OAuth, environment flags, public routes or the proxy stack.
"""

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from active_release_guard import ALLOWED, BUCKET, artifact_template, guard_active_release  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "414135856271"
REGION = "us-east-1"
RUNTIME = "connectivity_copilot-335t2IFSMl"
STACKS = ("ConnectivityCopilotRuntime", "ConnectivityCopilotTenants")
REQUIRED_DEPLOY = {
    "cloud_runtime.py",
    "api_runtime.py",
    "safe_probe.py",
    "evidence.py",
    "http_semantics.py",
    "freshness.py",
    "agent_runtime.py",
    "tenant_api.py",
    "auth_triggers.py",
    "tenant_workers.py",
    "proxy_ingest_api.py",
    "proxy_management.py",
    "proxy_runtime.py",
    "mcp_api.py",
    "mcp_readers.py",
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def git(*args, root=ROOT):
    return subprocess.check_output(["git", *args], cwd=root)


def clean_commit(root=ROOT):
    if git("status", "--porcelain", root=root).strip():
        raise ValueError("clean_committed_checkout_required")
    return git("rev-parse", "HEAD", root=root).decode().strip()


def verify_zip(artifact, *, root=ROOT):
    path = Path(artifact["file"]).resolve()
    sha = digest(path.read_bytes())
    if sha != artifact["sha256"] or artifact["key"] != f"artifacts/phase2/{artifact['kind']}-{sha}.zip":
        raise ValueError("artifact_hash_or_key_mismatch")
    if path.stat().st_size > 1024**3:
        raise ValueError("single_put_artifact_size_limit")
    tracked = set(git("ls-files", "-z", "copilot", "deploy", root=root).decode().split("\0")) - {""}
    expected = {name for name in tracked if name.startswith("copilot/")}
    expected |= REQUIRED_DEPLOY
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or not expected.issubset(names):
            raise ValueError("duplicate_or_missing_source")
        for name in names:
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts or any(x in {".git", ".aws", ".env"} for x in parts):
                raise ValueError("unsafe_archive_path")
            source = name if name.startswith("copilot/") else "deploy/" + name
            if name.startswith("copilot/") or source in tracked:
                if source not in tracked or archive.read(name) != git("show", "HEAD:" + source, root=root):
                    raise ValueError("first_party_source_mismatch:" + name)
    return sha


def verify_remote(s3, key, sha, version=None):
    params = {"Bucket": BUCKET, "Key": key, "ExpectedBucketOwner": ACCOUNT, "ChecksumMode": "ENABLED"}
    if version:
        params["VersionId"] = version
    response = s3.get_object(**params)
    state = hashlib.sha256()
    size = 0
    with response["Body"] as body:
        while chunk := body.read(1024 * 1024):
            size += len(chunk)
            if size > 1024**3:
                raise ValueError("remote_artifact_size_limit")
            state.update(chunk)
    found = response.get("VersionId")
    if not found or found == "null" or state.hexdigest() != sha:
        raise ValueError("remote_artifact_hash_or_version_mismatch")
    checksum = response.get("ChecksumSHA256")
    if checksum and checksum != base64.b64encode(bytes.fromhex(sha)).decode():
        raise ValueError("remote_checksum_mismatch")
    if response.get("ServerSideEncryption") != "AES256":
        raise ValueError("unexpected_artifact_encryption")
    return found


def upload_immutable(s3, artifact):
    sha = artifact["sha256"]
    if s3.get_bucket_versioning(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT).get("Status") != "Enabled":
        raise ValueError("versioned_bucket_required")
    try:
        with open(artifact["file"], "rb") as body:
            result = s3.put_object(
                Bucket=BUCKET,
                Key=artifact["key"],
                Body=body,
                ExpectedBucketOwner=ACCOUNT,
                IfNoneMatch="*",
                ServerSideEncryption="AES256",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=base64.b64encode(bytes.fromhex(sha)).decode(),
            )
        version = result.get("VersionId")
        if not version or version == "null":
            raise ValueError("uploaded_version_missing")
    except ClientError as exc:
        # S3's 412 is not modeled as a typed PutObject exception in botocore.
        if exc.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
            raise
        version = None
    actual = verify_remote(s3, artifact["key"], sha, version)
    # AgentCore uses the key, so verify its latest version too, not just the pin.
    if verify_remote(s3, artifact["key"], sha) != actual:
        raise ValueError("artifact_key_changed_during_upload")
    return actual


def stack_state(cfn, name):
    value = cfn.describe_stacks(StackName=name)["Stacks"][0]
    if value["StackName"] != name or value["StackStatus"] not in {
        "CREATE_COMPLETE",
        "UPDATE_COMPLETE",
        "UPDATE_ROLLBACK_COMPLETE",
    }:
        raise ValueError("stack_not_stable:" + name)
    return {
        "stack_id": value["StackId"],
        "last_updated": str(value.get("LastUpdatedTime", value["CreationTime"])),
        "status": value["StackStatus"],
        "parameters": [p["ParameterKey"] for p in value.get("Parameters", [])],
    }


def live_template(cfn, stack):
    value = cfn.get_template(StackName=stack, TemplateStage="Original")["TemplateBody"]
    return json.loads(value) if isinstance(value, str) else value


def changes(cfn, change_set, stack):
    pages = list(cfn.get_paginator("describe_change_set").paginate(ChangeSetName=change_set, StackName=stack))
    return pages[0], [item for page in pages for item in page.get("Changes", [])]


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, default=str) + "\n")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def rollback_artifacts(s3, stack, template):
    result = {}
    for name in sorted(ALLOWED[stack]):
        props = template["Resources"][name]["Properties"]
        code = (
            props["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]["S3"]
            if name == "AgentRuntime"
            else props["Code"]
        )
        key = code.get("Prefix", code.get("S3Key"))
        bucket = code.get("Bucket", code.get("S3Bucket"))
        if bucket != BUCKET or not key.startswith("artifacts/"):
            raise ValueError("unexpected_rollback_artifact")
        params = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": ACCOUNT}
        if code.get("S3ObjectVersion", code.get("VersionId")):
            params["VersionId"] = code.get("S3ObjectVersion", code.get("VersionId"))
        meta = s3.head_object(**params)
        version = meta.get("VersionId")
        if not version or version == "null":
            raise ValueError("rollback_version_missing")
        result[name] = {"bucket": bucket, "key": key, "version_id": version, "original_code": code}
    return result


def agent_snapshot(core):
    runtime = core.get_agent_runtime(agentRuntimeId=RUNTIME)
    endpoint = core.get_agent_runtime_endpoint(agentRuntimeId=RUNTIME, endpointName="DEFAULT")
    return {
        "runtime_version": runtime["agentRuntimeVersion"],
        "runtime_status": runtime["status"],
        "artifact": runtime["agentRuntimeArtifact"],
        "live_version": endpoint["liveVersion"],
        "target_version": endpoint.get("targetVersion"),
        "endpoint_status": endpoint["status"],
        "endpoint_arn": endpoint["agentRuntimeEndpointArn"],
    }


def prepare(session, manifest, receipt_path, *, root=ROOT):
    if receipt_path.exists():
        raise ValueError("receipt_exists_choose_new_path")
    commit = clean_commit(root)
    artifacts = {}
    for kind, entry in (("lambda", manifest["api"]), ("agent", manifest["agent"])):
        artifacts[kind] = {**entry, "kind": kind}
        verify_zip(artifacts[kind], root=root)
    s3, cfn = session.client("s3"), session.client("cloudformation")
    receipt = {
        "schema_version": 1,
        "status": "preparing",
        "source_commit": commit,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifacts": artifacts,
        "stacks": [],
        "prior_agent": agent_snapshot(session.client("bedrock-agentcore-control")),
    }
    prior = receipt["prior_agent"]
    if (
        prior["runtime_status"] != "READY"
        or prior["endpoint_status"] != "READY"
        or str(prior["live_version"]) != str(prior["runtime_version"])
    ):
        raise ValueError("existing_agent_and_DEFAULT_must_be_stable_before_prepare")
    save(receipt_path, receipt)
    for item in artifacts.values():
        item["version_id"] = upload_immutable(s3, item)
        save(receipt_path, receipt)
    lambda_code = {
        "S3Bucket": BUCKET,
        "S3Key": artifacts["lambda"]["key"],
        "S3ObjectVersion": artifacts["lambda"]["version_id"],
    }
    agent_code = {
        "Bucket": BUCKET,
        "Prefix": artifacts["agent"]["key"],
        "VersionId": artifacts["agent"]["version_id"],
    }
    for stack in STACKS:
        state = stack_state(cfn, stack)
        current = live_template(cfn, stack)
        desired = artifact_template(stack, current, lambda_code, agent_code)
        item = {
            "name": stack,
            "state": state,
            "original": current,
            "desired": desired,
            "template_sha256": digest(canonical(desired).encode()),
            "original_sha256": digest(canonical(current).encode()),
            "rollback": rollback_artifacts(s3, stack, current),
            "status": "pending",
            "change_set": None,
        }
        receipt["stacks"].append(item)
        save(receipt_path, receipt)
        if canonical(current) == canonical(desired):
            item["status"] = "complete"
            item["completed_state"] = state
            item["no_op"] = True
            save(receipt_path, receipt)
            continue
        body = canonical(desired)
        if len(body.encode()) > 51200:
            raise ValueError("template_exceeds_inline_limit_no_implicit_upload")
        item["change_set"] = "artifact-" + uuid.uuid4().hex
        save(receipt_path, receipt)
        result = cfn.create_change_set(
            StackName=state["stack_id"],
            ChangeSetName=item["change_set"],
            ChangeSetType="UPDATE",
            TemplateBody=body,
            Capabilities=["CAPABILITY_NAMED_IAM"],
            Parameters=[{"ParameterKey": key, "UsePreviousValue": True} for key in state["parameters"]],
            ClientToken=str(uuid.uuid4()),
        )
        item["change_set"] = result["Id"]
        save(receipt_path, receipt)
        cfn.get_waiter("change_set_create_complete").wait(
            ChangeSetName=result["Id"],
            StackName=state["stack_id"],
            WaiterConfig={"Delay": 3, "MaxAttempts": 100},
        )
        status, entries = changes(cfn, result["Id"], state["stack_id"])
        if status["Status"] != "CREATE_COMPLETE" or status["ExecutionStatus"] != "AVAILABLE":
            raise ValueError("changeset_not_available")
        item["guard"] = guard_active_release(stack, current, desired, entries)
        item["changes_sha256"] = digest(canonical(entries).encode())
        if stack_state(cfn, stack) != state or canonical(live_template(cfn, stack)) != canonical(current):
            raise ValueError("stack_changed_during_prepare")
        save(receipt_path, receipt)
    if clean_commit(root) != commit:
        raise ValueError("source_changed_during_prepare")
    receipt["status"] = "prepared"
    save(receipt_path, receipt)
    return receipt


def wait_agent(core, artifact_key, artifact_version, *, sleep=time.sleep, attempts=180):
    for _ in range(attempts):
        runtime = core.get_agent_runtime(agentRuntimeId=RUNTIME)
        endpoint = core.get_agent_runtime_endpoint(agentRuntimeId=RUNTIME, endpointName="DEFAULT")
        code = (
            runtime.get("agentRuntimeArtifact", {}).get("codeConfiguration", {}).get("code", {}).get("s3", {})
        )
        if (
            runtime["status"] == endpoint["status"] == "READY"
            and code.get("bucket") == BUCKET
            and code.get("prefix") == artifact_key
            and code.get("versionId") == artifact_version
        ):
            if str(endpoint.get("liveVersion")) == str(runtime["agentRuntimeVersion"]) and endpoint.get(
                "targetVersion"
            ) in {None, endpoint["liveVersion"]}:
                return {
                    "runtime_version": runtime["agentRuntimeVersion"],
                    "endpoint": endpoint["agentRuntimeEndpointArn"],
                    "live_version": endpoint["liveVersion"],
                }
        if runtime["status"] in {"CREATE_FAILED", "UPDATE_FAILED", "DELETING"} or endpoint["status"] in {
            "CREATE_FAILED",
            "UPDATE_FAILED",
            "DELETING",
        }:
            raise ValueError("agent_runtime_or_endpoint_failed")
        sleep(5)
    raise TimeoutError("DEFAULT_endpoint_not_ready_for_exact_artifact")


def execute(session, receipt_path, *, root=ROOT):
    receipt = json.loads(receipt_path.read_text())
    if receipt.get("schema_version") != 1 or receipt.get("status") not in {"prepared", "executing"}:
        raise ValueError("prepared_receipt_required")
    if clean_commit(root) != receipt["source_commit"]:
        raise ValueError("source_commit_changed")
    if [item["name"] for item in receipt["stacks"]] != list(STACKS):
        raise ValueError("runtime_first_exact_stack_order_required")
    cfn, s3, core = (
        session.client("cloudformation"),
        session.client("s3"),
        session.client("bedrock-agentcore-control"),
    )
    for artifact in receipt["artifacts"].values():
        verify_zip(artifact, root=root)
        if (
            verify_remote(s3, artifact["key"], artifact["sha256"], artifact["version_id"])
            != artifact["version_id"]
        ):
            raise ValueError("artifact_version_changed")
        if verify_remote(s3, artifact["key"], artifact["sha256"]) != artifact["version_id"]:
            raise ValueError("artifact_latest_version_changed")
    # Reject a stale tenant plan before changing even the backwards-compatible
    # agent. An interrupted execution is recovered through its saved intent.
    for item in receipt["stacks"]:
        if item["status"] == "pending":
            if item["name"] == STACKS[0] and agent_snapshot(core) != receipt["prior_agent"]:
                raise ValueError("agent_or_default_changed_since_prepare")
            if (
                stack_state(cfn, item["name"]) != item["state"]
                or digest(canonical(live_template(cfn, item["name"])).encode()) != item["original_sha256"]
            ):
                raise ValueError("stack_nonce_or_original_template_changed:" + item["name"])
    receipt["status"] = "executing"
    save(receipt_path, receipt)
    for item in receipt["stacks"]:
        name = item["name"]
        if digest(canonical(item["original"]).encode()) != item["original_sha256"]:
            raise ValueError("saved_original_template_changed")
        if digest(canonical(item["desired"]).encode()) != item["template_sha256"]:
            raise ValueError("saved_desired_template_changed")
        if item["status"] != "complete":
            status, entries = changes(cfn, item["change_set"], item["state"]["stack_id"])
            execution = status["ExecutionStatus"]
            if status["StackId"] != item["state"]["stack_id"] or status["Status"] != "CREATE_COMPLETE":
                raise ValueError("saved_changeset_not_available")
            saved = cfn.get_template(
                ChangeSetName=item["change_set"],
                StackName=item["state"]["stack_id"],
                TemplateStage="Original",
            )["TemplateBody"]
            saved = json.loads(saved) if isinstance(saved, str) else saved
            if (
                canonical(saved) != canonical(item["desired"])
                or digest(canonical(entries).encode()) != item["changes_sha256"]
            ):
                raise ValueError("changeset_template_or_changes_changed")
            guard_active_release(name, item["original"], saved, entries)
            if clean_commit(root) != receipt["source_commit"]:
                raise ValueError("source_changed_before_execution")
            if execution == "AVAILABLE":
                if (
                    stack_state(cfn, name) != item["state"]
                    or digest(canonical(live_template(cfn, name)).encode()) != item["original_sha256"]
                ):
                    raise ValueError("stack_nonce_or_original_template_changed:" + name)
                item["status"] = "executing"
                save(receipt_path, receipt)
                cfn.execute_change_set(
                    ChangeSetName=item["change_set"],
                    StackName=item["state"]["stack_id"],
                    ClientRequestToken="execute-" + digest(item["change_set"].encode()),
                )
            elif item["status"] != "executing" or execution not in {
                "EXECUTE_IN_PROGRESS",
                "EXECUTE_COMPLETE",
            }:
                raise ValueError("unexpected_changeset_execution_state")
            cfn.get_waiter("stack_update_complete").wait(
                StackName=item["state"]["stack_id"], WaiterConfig={"Delay": 5, "MaxAttempts": 360}
            )
            item["status"] = "complete"
            item["completed_state"] = stack_state(cfn, name)
            save(receipt_path, receipt)
        elif stack_state(cfn, name) != item["completed_state"]:
            raise ValueError("completed_stack_changed:" + name)
        if digest(canonical(live_template(cfn, name)).encode()) != item["template_sha256"]:
            raise ValueError("deployed_template_mismatch:" + name)
        if name == STACKS[0]:
            receipt["agent_ready"] = wait_agent(
                core, receipt["artifacts"]["agent"]["key"], receipt["artifacts"]["agent"]["version_id"]
            )
            save(receipt_path, receipt)
    receipt["status"] = "complete"
    save(receipt_path, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "execute"])
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=ROOT / ".build/manifest.json")
    args = parser.parse_args()
    config = Config(retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=5, read_timeout=60)
    session = boto3.Session(region_name=REGION)
    # Set default client config on this isolated session, never global state.
    session._session.set_default_client_config(config)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise ValueError("unexpected_aws_account")
    if args.action == "prepare":
        result = prepare(session, json.loads(args.manifest.read_text()), args.receipt)
    else:
        result = execute(session, args.receipt)
    print(
        json.dumps(
            {
                "status": result["status"],
                "source_commit": result["source_commit"],
                "receipt": str(args.receipt),
            }
        )
    )


if __name__ == "__main__":
    main()
