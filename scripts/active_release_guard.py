"""Offline artifact-only release guard for an already active tenant deployment.

This does not relax stage_tenant_agent's pre-cutover guard and never calls AWS.
Pass complete original templates and all change-set pages for BOTH stacks.
"""

import copy
import hashlib
import json
import re
from importlib import import_module

BUCKET = "connectivity-copilot-414135856271-us-east-1"
ALLOWED = {
    "ConnectivityCopilotTenants": {
        "TenantApi",
        "TenantWorker",
        "TenantTool",
        "TenantDispatcher",
        "TenantMaintenance",
    },
    "ConnectivityCopilotRuntime": {"AgentRuntime"},
}

# Closed, concrete ARN sites already present in the live tenant template.
# Ref-based permissions/mappings are not exceptions. Scheduler role/target
# propagation is validated separately as one closed, raw-unchanged graph.
DERIVED_ARN_SITES = {
    "TenantApiIntegration": (
        "AWS::ApiGatewayV2::Integration",
        "IntegrationUri",
        ("IntegrationUri",),
        "TenantApi",
    ),
}


def validate_artifact(value, *, agent=False):
    key = "Prefix" if agent else "S3Key"
    bucket = "Bucket" if agent else "S3Bucket"
    if value.get(bucket) != BUCKET:
        raise ValueError("foreign_artifact_bucket")
    if not re.fullmatch(r"artifacts/[a-zA-Z0-9/_-]+[a-f0-9]{64}\.zip", value.get(key, "")):
        raise ValueError("content_addressed_artifact_required")
    allowed = ({bucket, key}, {bucket, key, "VersionId"}) if agent else ({bucket, key, "S3ObjectVersion"},)
    if set(value) not in allowed:
        raise ValueError("unexpected_artifact_properties")
    if agent and "VersionId" in value and (not value["VersionId"] or value["VersionId"] == "null"):
        raise ValueError("artifact_version_required")
    if not agent:
        version = value["S3ObjectVersion"]
        if not isinstance(version, str) or not version.strip() or version == "null" or len(version) > 1024:
            raise ValueError("artifact_version_required")


def selected_resources(stack, resources):
    if stack not in ALLOWED:
        raise ValueError("foreign_stack")
    if resources is None:
        return ALLOWED[stack]
    selected = set(resources)
    if stack != "ConnectivityCopilotTenants" or not selected or not selected <= {"TenantApi", "TenantWorker"}:
        raise ValueError("invalid_minimal_release_selection")
    return selected


def artifact_template(stack, current, lambda_code, agent_code, *, resources=None):
    """Start from a fresh LIVE template, preserving OAuth and all live settings.

    This deliberately does not use stale auth-config.json or synthesize a CDK
    stack. The caller must reconcile the accepted artifacts into IaC afterwards.
    """
    if stack not in ALLOWED:
        raise ValueError("foreign_stack")
    selected = selected_resources(stack, resources)
    desired = copy.deepcopy(current)
    for name in selected:
        if name not in desired["Resources"]:
            raise ValueError("required_active_resource_missing:" + name)
        props = desired["Resources"][name]["Properties"]
        if name == "AgentRuntime":
            validate_artifact(agent_code, agent=True)
            props["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]["S3"] = copy.deepcopy(agent_code)
        else:
            validate_artifact(lambda_code)
            props["Code"] = copy.deepcopy(lambda_code)
    guard_active_release(stack, current, desired, [], resources=resources)
    return desired


def guard_active_release(stack, current, desired, changes, *, resources=None):
    """Reject all changes except exact artifacts; preserve OAuth, roles and flags."""
    if stack not in ALLOWED:
        raise ValueError("foreign_stack")
    selected = selected_resources(stack, resources)
    old, new = current["Resources"], desired["Resources"]
    if set(old) != set(new):
        raise ValueError("resource_set_changed")
    # Old Lambda artifacts may predate version pinning: compare property shapes
    # after replacing only Code, while validating the NEW code strictly.
    for name in old:
        before, after = copy.deepcopy(old[name]), copy.deepcopy(new[name])
        before.pop("Metadata", None)
        after.pop("Metadata", None)
        if name in selected:
            if after["Type"] == "AWS::Lambda::Function":
                validate_artifact(after["Properties"]["Code"])
                before["Properties"]["Code"] = after["Properties"]["Code"] = "ARTIFACT"
            elif after["Type"] == "AWS::BedrockAgentCore::Runtime":
                a = after["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]
                b = before["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]
                validate_artifact(a["S3"], agent=True)
                a["S3"] = b["S3"] = "ARTIFACT"
            else:
                raise ValueError("unexpected_allowed_resource_type")
        if before != after:
            raise ValueError("non_artifact_template_change:" + name)
    # Freeze parameters, outputs, conditions, mappings and other top-level state.
    a = {k: v for k, v in current.items() if k not in {"Resources", "Metadata"}}
    b = {k: v for k, v in desired.items() if k not in {"Resources", "Metadata"}}
    if a != b:
        raise ValueError("top_level_template_change")
    changed_parents = {
        item.get("ResourceChange", {}).get("LogicalResourceId")
        for item in changes
        if item.get("ResourceChange", {}).get("Action") == "Modify"
        and item.get("ResourceChange", {}).get("Replacement") == "False"
    }
    changed_parents &= {
        name for name in selected if name in old and old[name]["Properties"] != new[name]["Properties"]
    }
    module_prefix = __package__ + "." if __package__ else ""
    graph = import_module(module_prefix + "artifact_reference_guard")
    graph_nodes = (
        graph.validated_graph_nodes(current, desired, changes, changed_parents)
        if stack == "ConnectivityCopilotTenants"
        else set()
    )
    for item in changes:
        change = item.get("ResourceChange", {})
        name = change.get("LogicalResourceId")
        if change.get("Action") != "Modify" or change.get("Replacement") != "False":
            raise ValueError("replacement_or_nonmodify_change")
        if name not in old:
            raise ValueError("unrecognized_change")
        if name not in selected and change.get("Scope") != ["Metadata"]:
            if name in graph_nodes:
                continue
            # Works both as scripts.active_release_guard and as a sibling
            # module imported by the executable release CLI, without loading
            # the same module twice under competing static namespace names.
            helper_name = (__package__ + "." if __package__ else "") + "derived_reference_guard"
            helper = import_module(helper_name)
            rules = DERIVED_ARN_SITES if stack == "ConnectivityCopilotTenants" else {}
            if not helper.guard_unchanged_arn_reference(
                current, desired, change, rules=rules, changed_parents=changed_parents
            ):
                raise ValueError("non_artifact_changeset_change")
    return {
        "stack": stack,
        "template_sha256": hashlib.sha256(json.dumps(desired, sort_keys=True).encode()).hexdigest(),
        "artifact_only": True,
        "changes": len(changes),
    }
