"""Pure review-only split-stack plan. No cloud clients or execution command."""

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infra"))
from proxy_release import ACCOUNT, REGION, ROLES  # noqa: E402


def retained_identifiers():
    values = {}
    for role in ROLES:
        prefix = "Proxy" + role.title()
        values[prefix + "Boundary"] = (
            f"arn:aws:iam::{ACCOUNT}:policy/connectivity-copilot-proxy-{role}-boundary"
        )
    values["ProxyDeadLetterQueue"] = (
        f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/connectivity-copilot-proxy-dlq"
    )
    return values


def plan(corrected, inventory, *, stack_status, absent_logs):
    """Inventory assertions are inputs to review, not authenticated live proof."""
    expected = retained_identifiers()
    if absent_logs != {"Proxy" + role.title() + "Log" for role in ROLES}:
        raise ValueError("physical_log_absence_required")
    if stack_status != "ROLLBACK_COMPLETE" or set(inventory) != set(expected):
        raise ValueError("exact_terminal_inventory_required")
    for key, physical in expected.items():
        observed = inventory[key]
        flag = "unused" if key.endswith("Boundary") else "empty"
        if (
            observed.get("physical_id") != physical
            or observed.get("properties_match") is not True
            or observed.get(flag) is not True
        ):
            raise ValueError("retained_resource_drift_or_use")
    resources = corrected["Resources"]
    if len(resources) != 26 or not set(expected).issubset(resources):
        raise ValueError("exact_reviewed_resource_set_required")
    if any(
        v.get("DeletionPolicy") != "Retain" or v.get("UpdateReplacePolicy") != "Retain"
        for v in resources.values()
    ):
        raise ValueError("retention_required")
    for value in resources.values():
        kind, props = value["Type"], value["Properties"]
        if kind == "AWS::Lambda::Function" and props.get("ReservedConcurrentExecutions") != 0:
            raise ValueError("activation_forbidden")
        if kind == "AWS::Events::Rule" and props.get("State") != "DISABLED":
            raise ValueError("activation_forbidden")
        if kind == "AWS::Lambda::EventSourceMapping" and props.get("Enabled") is not False:
            raise ValueError("activation_forbidden")
        if kind == "AWS::ApiGatewayV2::Route":
            raise ValueError("activation_forbidden")
    table = resources["ProxyEventsTable"]["Properties"]
    if table.get("Name") != "proxy_events" or "TableInput" in table:
        raise ValueError("corrected_glue_metadata_required")

    def rewrite(value):
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if not isinstance(value, dict):
            return value
        if set(value) == {"Ref"} and value["Ref"] in expected:
            if not value["Ref"].endswith("Boundary"):
                raise ValueError("unexpected_external_ref")
            return expected[value["Ref"]]
        if set(value) == {"Fn::GetAtt"} and value["Fn::GetAtt"] == ["ProxyDeadLetterQueue", "Arn"]:
            return f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-proxy-dlq"
        return {key: rewrite(item) for key, item in value.items()}

    result = copy.deepcopy(corrected)
    result["Resources"] = {k: rewrite(v) for k, v in resources.items() if k not in expected}
    for value in result["Resources"].values():
        dependencies = value.get("DependsOn", [])
        if isinstance(dependencies, str):
            dependencies = [dependencies]
        kept = [item for item in dependencies if item not in expected]
        if kept:
            value["DependsOn"] = kept
        else:
            value.pop("DependsOn", None)
    return {
        "review_only": True,
        "proposed_stack": "ConnectivityCopilotProxyRecovery",
        "old_stack_unchanged": True,
        "retained_external_resources": expected,
        "template": result,
        "requires_fresh_live_validation_and_approval": True,
    }
