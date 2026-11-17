import copy
import json
from pathlib import Path

import pytest

from scripts.active_release_guard import guard_active_release


def detail(prop, parent):
    return {
        "Target": {"Attribute": "Properties", "Name": prop, "RequiresRecreation": "Never"},
        "Evaluation": "Dynamic",
        "ChangeSource": "ResourceAttribute",
        "CausingEntity": parent + ".Arn",
    }


def graph():
    value = json.loads((Path(__file__).parent / "fixtures/artifact-derived-live-template.json").read_text())
    current, desired = value["original"], value["desired"]
    changes = []
    for name in ["TenantApi", "TenantWorker", "TenantTool", "TenantDispatcher", "TenantMaintenance"]:
        changes.append(
            {
                "ResourceChange": {
                    "LogicalResourceId": name,
                    "ResourceType": "AWS::Lambda::Function",
                    "Action": "Modify",
                    "Replacement": "False",
                    "Scope": ["Properties"],
                }
            }
        )
    sites = {
        "TenantApiIntegration": ("AWS::ApiGatewayV2::Integration", [detail("IntegrationUri", "TenantApi")]),
        "TenantScheduleRole": ("AWS::IAM::Role", [detail("Policies", "TenantDispatcher")]),
        "TenantMaintenanceScheduleRole": ("AWS::IAM::Role", [detail("Policies", "TenantMaintenance")]),
        "TenantSchedule": (
            "AWS::Scheduler::Schedule",
            [detail("Target", "TenantDispatcher"), detail("Target", "TenantScheduleRole")],
        ),
        "TenantRetentionSchedule": (
            "AWS::Scheduler::Schedule",
            [detail("Target", "TenantMaintenance"), detail("Target", "TenantMaintenanceScheduleRole")],
        ),
    }
    for name, (kind, details) in sites.items():
        changes.append(
            {
                "ResourceChange": {
                    "LogicalResourceId": name,
                    "ResourceType": kind,
                    "Action": "Modify",
                    "Replacement": "False",
                    "Scope": ["Properties"],
                    "Details": details,
                }
            }
        )
    return current, desired, changes


def entry(changes, name):
    return next(
        item["ResourceChange"] for item in changes if item["ResourceChange"]["LogicalResourceId"] == name
    )


def test_real_receipt_raw_paths_accept_only_complete_unchanged_graph():
    current, desired, changes = graph()
    assert guard_active_release("ConnectivityCopilotTenants", current, desired, changes)["artifact_only"]
    for name in [
        "TenantScheduleRole",
        "TenantMaintenanceScheduleRole",
        "TenantSchedule",
        "TenantRetentionSchedule",
    ]:
        assert current["Resources"][name] == desired["Resources"][name]
    entry(changes, "TenantSchedule")["Details"].reverse()
    guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


@pytest.mark.parametrize(
    "missing",
    ["TenantScheduleRole", "TenantMaintenanceScheduleRole", "TenantDispatcher", "TenantMaintenance"],
)
def test_missing_graph_parent_entry_is_rejected(missing):
    current, desired, changes = graph()
    changes = [item for item in changes if item["ResourceChange"]["LogicalResourceId"] != missing]
    with pytest.raises(ValueError, match="artifact_graph"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


@pytest.mark.parametrize(
    "field,value",
    [("ChangeSource", "DirectModification"), ("Evaluation", "Static"), ("CausingEntity", "TenantWorker.Arn")],
)
def test_role_detail_cannot_become_direct_or_another_parent(field, value):
    current, desired, changes = graph()
    entry(changes, "TenantScheduleRole")["Details"][0][field] = value
    with pytest.raises(ValueError, match="artifact_graph"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "extra", "wrong_parent", "direct"])
def test_schedule_requires_exact_two_detail_set(mutation):
    current, desired, changes = graph()
    details = entry(changes, "TenantSchedule")["Details"]
    if mutation == "missing":
        details.pop()
    elif mutation == "duplicate":
        details[1] = copy.deepcopy(details[0])
    elif mutation == "extra":
        details.append(copy.deepcopy(details[0]))
    elif mutation == "wrong_parent":
        details[1]["CausingEntity"] = "TenantMaintenanceScheduleRole.Arn"
    else:
        details[1]["ChangeSource"] = "DirectModification"
    with pytest.raises(ValueError, match="artifact_graph"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


def test_role_policy_edit_or_wrong_nested_reference_is_rejected():
    current, desired, changes = graph()
    desired["Resources"]["TenantScheduleRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0][
        "Action"
    ] = ["lambda:*"]
    with pytest.raises(ValueError, match="non_artifact_template_change"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)
    current, desired, changes = graph()
    for template in [current, desired]:
        template["Resources"]["TenantScheduleRole"]["Properties"]["Policies"][0]["PolicyDocument"][
            "Statement"
        ][0]["Resource"] = {"Fn::GetAtt": ["TenantWorker", "Arn"]}
    with pytest.raises(ValueError, match="artifact_graph_role_reference"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


def test_unknown_role_or_replacement_is_rejected():
    current, desired, changes = graph()
    entry(changes, "TenantScheduleRole")["Replacement"] = "Conditional"
    with pytest.raises(ValueError):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)
    current, desired, changes = graph()
    for template in [current, desired]:
        template["Resources"]["UnknownRole"] = copy.deepcopy(template["Resources"]["TenantScheduleRole"])
    extra = copy.deepcopy(
        next(item for item in changes if item["ResourceChange"]["LogicalResourceId"] == "TenantScheduleRole")
    )
    extra["ResourceChange"]["LogicalResourceId"] = "UnknownRole"
    changes.append(extra)
    with pytest.raises(ValueError, match="non_artifact_changeset_change"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)
