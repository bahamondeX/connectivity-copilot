"""Pure IAM-only delta planner for the already active tenant worker.

Identity grants come ONLY from the unedited Autopilot document plus the exact
existing inline policy. A SAR-reviewed permissions boundary caps their union to
the existing policy plus the three requested action/resource pairs. No AWS calls.
"""

import copy
import hashlib
import json
from pathlib import Path

from scripts.derived_reference_guard import guard_unchanged_arn_reference

DERIVED_REFERENCES = {
    "TenantWorker": ("AWS::Lambda::Function", "Role", ("Role",), "TenantWorkerRole"),
    "TenantApiIntegration": (
        "AWS::ApiGatewayV2::Integration",
        "IntegrationUri",
        ("IntegrationUri",),
        "TenantApi",
    ),
}

ACCOUNT = "414135856271"
ROLE = "TenantWorkerRole"
BOUNDARY = "TenantWorkerBaselineBoundary"
ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "infra/worker_iam"
WG = f"arn:aws:athena:us-east-1:{ACCOUNT}:workgroup/connectivity-copilot"
TABLE = f"arn:aws:dynamodb:us-east-1:{ACCOUNT}:table/connectivity-copilot-"
DELTA = [
    {"Sid": "RequestedWorkgroupRead", "Effect": "Allow", "Action": ["athena:GetWorkGroup"], "Resource": WG},
    {
        "Sid": "RequestedRevocationChecks",
        "Effect": "Allow",
        "Action": ["dynamodb:ConditionCheckItem"],
        "Resource": [TABLE + "users", TABLE + "hosts"],
    },
]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_inputs(root=ROOT):
    folder = root / "infra/worker_iam"
    provenance = json.loads((folder / "provenance.json").read_text())
    for filename, field in [
        ("autopilot-baseline.json", "baseline_sha256"),
        ("approved-live-role.json", "approved_role_sha256"),
        ("authorization-review.json", "authorization_review_sha256"),
    ]:
        if hashlib.sha256((folder / filename).read_bytes()).hexdigest() != provenance[field]:
            raise ValueError("reviewed_input_changed:" + filename)
    for filename, expected in provenance["source_sha256"].items():
        if hashlib.sha256((root / filename).read_bytes()).hexdigest() != expected:
            raise ValueError("runtime_source_changed_regenerate_autopilot:" + filename)
    for filename, expected in provenance["sdk_sha256"].items():
        sdk = root / ".venv/lib/python3.12/site-packages" / filename
        if hashlib.sha256(sdk.read_bytes()).hexdigest() != expected:
            raise ValueError("sdk_source_changed_regenerate_autopilot:" + filename)
    bundle = json.loads((folder / "autopilot-baseline.json").read_text())
    if len(bundle["Policies"]) != 1:
        raise ValueError("single_autopilot_document_required")
    generated = bundle["Policies"][0]["Policy"]
    if generated.get("Id") != "IamPolicyAutopilot":
        raise ValueError("autopilot_provenance_required")
    for action in ["athena:GetWorkGroup", "dynamodb:ConditionCheckItem"]:
        if not any(
            action in statement.get("Action", []) and statement.get("Effect") == "Allow"
            for statement in generated["Statement"]
        ):
            raise ValueError("required_action_missing_from_autopilot")
    return json.loads((folder / "approved-live-role.json").read_text()), generated, provenance


def desired_template(current, role_read, actual_inline, attached, root=ROOT, enable_mcp=False):
    approved, generated, provenance = load_inputs(root)
    if current["Resources"].get(ROLE) != approved:
        raise ValueError("live_worker_role_drift")
    props = approved["Properties"]
    if (
        role_read.get("Arn") != f"arn:aws:iam::{ACCOUNT}:role/connectivity-copilot-tenant-worker"
        or role_read.get("Trust") != props["AssumeRolePolicyDocument"]
        or role_read.get("InlinePolicyNames") != ["TenantResources"]
        or role_read.get("Boundary") is not None
        or attached
        or actual_inline != props["Policies"][0]["PolicyDocument"]
    ):
        raise ValueError("effective_live_role_drift")
    if BOUNDARY in current["Resources"]:
        raise ValueError("boundary_already_exists")
    desired = copy.deepcopy(current)
    old_policy = props["Policies"][0]["PolicyDocument"]
    boundary_doc = copy.deepcopy(old_policy)
    boundary_doc["Statement"].extend(copy.deepcopy(DELTA))
    if len(json.dumps(boundary_doc, separators=(",", ":"))) > 6144:
        raise ValueError("managed_boundary_size_limit")
    if sum(len(json.dumps(p, separators=(",", ":"))) for p in [old_policy, generated]) > 10240:
        raise ValueError("role_inline_aggregate_size_limit")
    desired["Resources"][BOUNDARY] = {
        "Type": "AWS::IAM::ManagedPolicy",
        "Properties": {
            "ManagedPolicyName": "connectivity-copilot-tenant-worker-baseline-boundary",
            "Description": "Existing worker capabilities plus reviewed baseline read guards only",
            "PolicyDocument": boundary_doc,
        },
    }
    new = desired["Resources"][ROLE]["Properties"]
    new["Policies"].append({"PolicyName": "AutopilotGeneratedBaseline", "PolicyDocument": generated})
    new["PermissionsBoundary"] = {"Ref": BOUNDARY}
    if enable_mcp:
        desired = mcp_flag_template(desired)
    guard_iam_delta(current, desired, root=root, enable_mcp=enable_mcp)
    receipt = {
        "schema_version": "worker-iam-plan-1",
        "applied": False,
        "mcp_enabled_requested": enable_mcp,
        "mcp_flag_change": {
            "before_present": "MCP_ENABLED"
            in current["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"],
            "before": current["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"].get(
                "MCP_ENABLED"
            ),
            "after": "1",
        }
        if enable_mcp
        else None,
        "current_template_sha256": digest(current),
        "desired_template_sha256": digest(desired),
        "old_role": copy.deepcopy(approved),
        "new_role": copy.deepcopy(desired["Resources"][ROLE]),
        "new_boundary": copy.deepcopy(desired["Resources"][BOUNDARY]),
        "provenance_sha256": digest(provenance),
        "requested_delta": copy.deepcopy(DELTA),
    }
    return desired, receipt


def guard_iam_delta(current, desired, changes=None, root=ROOT, enable_mcp=False):
    """Validate full templates and, when supplied, ALL CloudFormation change pages."""
    approved, generated, _ = load_inputs(root)
    if current["Resources"].get(ROLE) != approved:
        raise ValueError("live_worker_role_drift")
    if BOUNDARY in current["Resources"]:
        raise ValueError("boundary_already_exists")
    expected = copy.deepcopy(current)
    boundary_doc = copy.deepcopy(approved["Properties"]["Policies"][0]["PolicyDocument"])
    boundary_doc["Statement"].extend(copy.deepcopy(DELTA))
    expected["Resources"][BOUNDARY] = {
        "Type": "AWS::IAM::ManagedPolicy",
        "Properties": {
            "ManagedPolicyName": "connectivity-copilot-tenant-worker-baseline-boundary",
            "Description": "Existing worker capabilities plus reviewed baseline read guards only",
            "PolicyDocument": boundary_doc,
        },
    }
    expected["Resources"][ROLE]["Properties"]["Policies"].append(
        {"PolicyName": "AutopilotGeneratedBaseline", "PolicyDocument": generated}
    )
    expected["Resources"][ROLE]["Properties"]["PermissionsBoundary"] = {"Ref": BOUNDARY}
    if enable_mcp:
        expected = mcp_flag_template(expected)
    mcp_changed = enable_mcp and current["Resources"].get("TenantApi") != expected["Resources"].get(
        "TenantApi"
    )
    if desired != expected:
        raise ValueError("non_iam_or_unreviewed_delta")
    if changes is not None:
        seen = set()
        derived_seen = set()
        required = {ROLE, BOUNDARY, "TenantApi"} if mcp_changed else {ROLE, BOUNDARY}
        for change in changes:
            resource = change.get("ResourceChange", {})
            name = resource.get("LogicalResourceId")
            if name in DERIVED_REFERENCES:
                if name in derived_seen:
                    raise ValueError("duplicate_derived_reference")
                guard_unchanged_arn_reference(
                    current, desired, resource, rules=DERIVED_REFERENCES, changed_parents=required
                )
                derived_seen.add(name)
                continue
            expected_action = (
                "Modify"
                if name == ROLE or (name == "TenantApi" and mcp_changed)
                else "Add"
                if name == BOUNDARY
                else None
            )
            expected_type = (
                "AWS::IAM::Role"
                if name == ROLE
                else "AWS::Lambda::Function"
                if name == "TenantApi"
                else "AWS::IAM::ManagedPolicy"
            )
            if (
                not expected_action
                or name in seen
                or resource.get("Action") != expected_action
                or resource.get("ResourceType") != expected_type
                or resource.get("Replacement") not in {None, "False"}
            ):
                raise ValueError("unexpected_changeset_resource")
            if name in {ROLE, "TenantApi"}:
                if resource.get("Replacement") != "False" or resource.get("Scope") != ["Properties"]:
                    raise ValueError("worker_role_replacement_or_scope")
                for detail in resource.get("Details", []):
                    target = detail.get("Target", {})
                    if (
                        target.get("Attribute") != "Properties"
                        or target.get("Name")
                        not in ({"Policies", "PermissionsBoundary"} if name == ROLE else {"Environment"})
                        or target.get("RequiresRecreation") != "Never"
                    ):
                        raise ValueError("unreviewed_role_property")
            seen.add(name)
        if seen != required:
            raise ValueError("incomplete_changeset")
    return {"validated": True, "template_sha256": digest(desired)}


def rollback_template(current, receipt, root=ROOT):
    """Rebase the role-only rollback on FRESH current state; preserve new artifacts."""
    approved, _, provenance = load_inputs(root)
    if (
        receipt.get("schema_version") != "worker-iam-plan-1"
        or receipt.get("provenance_sha256") != digest(provenance)
        or receipt.get("old_role") != approved
        or current["Resources"].get(ROLE) != receipt.get("new_role")
        or current["Resources"].get(BOUNDARY) != receipt.get("new_boundary")
    ):
        raise ValueError("rollback_role_or_receipt_drift")
    rolled = copy.deepcopy(current)
    rolled["Resources"][ROLE] = copy.deepcopy(approved)
    del rolled["Resources"][BOUNDARY]
    # Rebuilding the planned forward delta also verifies unmodified receipt data.
    # MCP is a separate flag; this rollback removes the IAM delta only and
    # preserves whatever authenticated API flag the current release has.
    guard_iam_delta(rolled, current, root=root)
    return rolled


def mcp_flag_template(current):
    """Permit exactly the approved private API flag, preserving ALL other fields."""
    desired = copy.deepcopy(current)
    api = desired["Resources"].get("TenantApi", {})
    props = api.get("Properties", {})
    if (
        api.get("Type") != "AWS::Lambda::Function"
        or props.get("FunctionName") != "connectivity-copilot-tenant-api"
    ):
        raise ValueError("expected_private_api_required")
    env = props.get("Environment", {}).get("Variables")
    if not isinstance(env, dict) or env.get("MCP_ENABLED") not in {None, "0", "1"}:
        raise ValueError("unexpected_mcp_environment")
    env["MCP_ENABLED"] = "1"
    return desired


def guard_mcp_flag(current, desired):
    if desired != mcp_flag_template(current):
        raise ValueError("unreviewed_mcp_or_other_flag_delta")
    return {"validated": True, "flag": "MCP_ENABLED", "value": "1"}


def rollback_mcp_flag(current, receipt):
    """Restore only the previously reviewed MCP flag; preserve newer API code."""
    change = receipt.get("mcp_flag_change")
    if (
        not isinstance(change, dict)
        or change.get("before") not in {None, "0", "1"}
        or change.get("after") != "1"
    ):
        raise ValueError("mcp_rollback_receipt_required")
    # Reuse private API validation without changing any other property.
    if current != mcp_flag_template(current):
        raise ValueError("mcp_current_flag_drift")
    rolled = copy.deepcopy(current)
    env = rolled["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]
    if change.get("before_present") is True:
        if change.get("before") not in {"0", "1"}:
            raise ValueError("mcp_rollback_prior_value")
        env["MCP_ENABLED"] = change["before"]
    elif change.get("before_present") is False and change.get("before") is None:
        env.pop("MCP_ENABLED", None)
    else:
        raise ValueError("mcp_rollback_prior_presence")
    return rolled
