import copy

import pytest

from scripts.active_release_guard import BUCKET, guard_active_release

KEY = "artifacts/phase2/lambda-" + "a" * 64 + ".zip"


def fixture(
    site="TenantApiIntegration",
    parent="TenantApi",
    kind="AWS::ApiGatewayV2::Integration",
    prop="IntegrationUri",
    path=("IntegrationUri",),
):
    resource = {"Type": kind, "Properties": {}}
    value = resource["Properties"]
    for key in path[:-1]:
        value[key] = {}
        value = value[key]
    value[path[-1]] = {"Fn::GetAtt": [parent, "Arn"]}
    current = {
        "Resources": {
            parent: {
                "Type": "AWS::Lambda::Function",
                "Properties": {"Code": {"S3Bucket": BUCKET, "S3Key": "old"}},
            },
            site: resource,
        }
    }
    desired = copy.deepcopy(current)
    desired["Resources"][parent]["Properties"]["Code"] = {
        "S3Bucket": BUCKET,
        "S3Key": KEY,
        "S3ObjectVersion": "pinned-version",
    }
    change = {
        "LogicalResourceId": site,
        "ResourceType": kind,
        "Action": "Modify",
        "Replacement": "False",
        "Scope": ["Properties"],
        "Details": [
            {
                "Target": {"Attribute": "Properties", "Name": prop, "RequiresRecreation": "Never"},
                "Evaluation": "Dynamic",
                "ChangeSource": "ResourceAttribute",
                "CausingEntity": parent + ".Arn",
            }
        ],
    }
    primary = {
        "ResourceChange": {
            "LogicalResourceId": parent,
            "ResourceType": "AWS::Lambda::Function",
            "Action": "Modify",
            "Replacement": "False",
            "Scope": ["Properties"],
        }
    }
    return current, desired, [primary, {"ResourceChange": change}]


def test_real_api_integration_arn_derivation_with_unchanged_template_is_allowed():
    current, desired, changes = fixture()
    assert guard_active_release("ConnectivityCopilotTenants", current, desired, changes)["artifact_only"]


@pytest.mark.parametrize(
    "site,parent", [("TenantSchedule", "TenantDispatcher"), ("TenantRetentionSchedule", "TenantMaintenance")]
)
def test_closed_schedule_arn_sites_are_allowed(site, parent):
    current, desired, changes = fixture(site, parent, "AWS::Scheduler::Schedule", "Target", ("Target", "Arn"))
    role, role_name = (
        ("TenantScheduleRole", "connectivity-copilot-tenant-scheduler")
        if parent == "TenantDispatcher"
        else ("TenantMaintenanceScheduleRole", "connectivity-copilot-tenant-maintenance-scheduler")
    )
    role_resource = {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "RoleName": role_name,
            "Policies": [{"PolicyDocument": {"Statement": [{"Resource": {"Fn::GetAtt": [parent, "Arn"]}}]}}],
        },
    }
    for template in [current, desired]:
        template["Resources"][role] = copy.deepcopy(role_resource)
        template["Resources"][site]["Properties"]["Target"]["RoleArn"] = {"Fn::GetAtt": [role, "Arn"]}
    role_change = copy.deepcopy(changes[1])
    role_change["ResourceChange"].update(LogicalResourceId=role, ResourceType="AWS::IAM::Role")
    role_change["ResourceChange"]["Details"][0]["Target"]["Name"] = "Policies"
    role_detail = copy.deepcopy(changes[1]["ResourceChange"]["Details"][0])
    role_detail["CausingEntity"] = role + ".Arn"
    changes[1]["ResourceChange"]["Details"].append(role_detail)
    changes.insert(1, role_change)
    guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


@pytest.mark.parametrize(
    "field,value",
    [
        ("ChangeSource", "DirectModification"),
        ("CausingEntity", "OtherFunction.Arn"),
        ("Evaluation", "Static"),
        ("ChangeSource", "ResourceReference"),
    ],
)
def test_malicious_or_non_attribute_detail_is_rejected(field, value):
    current, desired, changes = fixture()
    changes[1]["ResourceChange"]["Details"][0][field] = value
    with pytest.raises(ValueError):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


def test_actual_integration_template_change_is_rejected():
    current, desired, changes = fixture()
    desired["Resources"]["TenantApiIntegration"]["Properties"]["TimeoutInMillis"] = 1
    with pytest.raises(ValueError, match="non_artifact_template_change"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


@pytest.mark.parametrize("replacement", ["True", "Conditional"])
def test_replacement_is_rejected(replacement):
    current, desired, changes = fixture()
    changes[1]["ResourceChange"]["Replacement"] = replacement
    with pytest.raises(ValueError, match="replacement_or_nonmodify"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)


def test_unknown_site_and_unchanged_or_unlisted_parent_are_rejected():
    current, desired, changes = fixture(site="UnknownIntegration")
    with pytest.raises(ValueError, match="non_artifact_changeset_change"):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)
    current, desired, changes = fixture()
    with pytest.raises(ValueError):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes[1:])
    desired["Resources"]["TenantApi"] = copy.deepcopy(current["Resources"]["TenantApi"])
    desired["Resources"]["TenantApi"]["Properties"]["Code"] = {
        "S3Bucket": BUCKET,
        "S3Key": KEY,
        "S3ObjectVersion": "same",
    }
    current["Resources"]["TenantApi"]["Properties"]["Code"] = copy.deepcopy(
        desired["Resources"]["TenantApi"]["Properties"]["Code"]
    )
    with pytest.raises(ValueError):
        guard_active_release("ConnectivityCopilotTenants", current, desired, changes)
