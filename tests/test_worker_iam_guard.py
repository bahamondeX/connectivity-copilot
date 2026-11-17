import copy
import json
import shutil

import pytest

from scripts.worker_iam_guard import (
    ACCOUNT,
    BOUNDARY,
    DELTA,
    ROLE,
    ROOT,
    desired_template,
    guard_iam_delta,
    load_inputs,
    rollback_template,
)


@pytest.fixture
def live():
    approved, generated, provenance = load_inputs()
    current = {
        "Resources": {
            ROLE: approved,
            "TenantWorker": {"Type": "AWS::Lambda::Function", "Properties": {"Code": {"S3Key": "old.zip"}}},
        },
        "Outputs": {"Preserved": {"Value": "exact"}},
    }
    role = {
        "Arn": "arn:aws:iam::414135856271:role/connectivity-copilot-tenant-worker",
        "Trust": approved["Properties"]["AssumeRolePolicyDocument"],
        "InlinePolicyNames": ["TenantResources"],
        "Boundary": None,
    }
    inline = approved["Properties"]["Policies"][0]["PolicyDocument"]
    return current, role, inline, generated


def changes():
    return [
        {
            "ResourceChange": {
                "LogicalResourceId": ROLE,
                "Action": "Modify",
                "ResourceType": "AWS::IAM::Role",
                "Replacement": "False",
                "Scope": ["Properties"],
                "Details": [
                    {"Target": {"Attribute": "Properties", "Name": name, "RequiresRecreation": "Never"}}
                    for name in ["Policies", "PermissionsBoundary"]
                ],
            }
        },
        {
            "ResourceChange": {
                "LogicalResourceId": BOUNDARY,
                "Action": "Add",
                "ResourceType": "AWS::IAM::ManagedPolicy",
            }
        },
    ]


def test_exact_old_permissions_and_conditions_preserved_plus_only_three_pairs(live):
    current, role, inline, generated = live
    original = copy.deepcopy(current)
    desired, receipt = desired_template(current, role, inline, [])
    new = desired["Resources"][ROLE]
    assert new["Properties"]["Policies"][0] == current["Resources"][ROLE]["Properties"]["Policies"][0]
    assert new["Properties"]["Policies"][1]["PolicyDocument"] == generated
    assert new["Properties"]["AssumeRolePolicyDocument"] == role["Trust"]
    boundary = desired["Resources"][BOUNDARY]["Properties"]["PolicyDocument"]
    assert boundary["Statement"][:-2] == inline["Statement"]
    assert boundary["Statement"][-2:] == DELTA
    pairs = {
        (action, resource)
        for statement in DELTA
        for action in statement["Action"]
        for resource in (
            [statement["Resource"]] if isinstance(statement["Resource"], str) else statement["Resource"]
        )
    }
    assert len(pairs) == 3
    assert not any("control" in resource or "*" in resource for _, resource in pairs)
    assert guard_iam_delta(current, desired, changes())["validated"]
    assert not receipt["applied"]
    assert current == original


@pytest.mark.parametrize(
    "attack",
    ["code", "trust", "inline", "boundary_wildcard", "new_role", "outputs", "other_worker_environment"],
)
def test_unrelated_or_broadening_template_delta_rejected(live, attack):
    current, role, inline, _ = live
    desired, _ = desired_template(current, role, inline, [])
    if attack == "code":
        desired["Resources"]["TenantWorker"]["Properties"]["Code"]["S3Key"] = "new.zip"
    elif attack == "trust":
        desired["Resources"][ROLE]["Properties"]["AssumeRolePolicyDocument"] = {}
    elif attack == "inline":
        desired["Resources"][ROLE]["Properties"]["Policies"][0]["PolicyDocument"] = {}
    elif attack == "boundary_wildcard":
        desired["Resources"][BOUNDARY]["Properties"]["PolicyDocument"]["Statement"][-1]["Resource"] = "*"
    elif attack == "new_role":
        desired["Resources"]["OtherRole"] = {"Type": "AWS::IAM::Role"}
    elif attack == "outputs":
        desired["Outputs"] = {}
    else:
        desired["Resources"]["TenantWorker"]["Properties"]["Environment"] = {
            "Variables": {"unexpected": "true"}
        }
    with pytest.raises(ValueError, match="unreviewed_delta"):
        guard_iam_delta(current, desired, changes())


@pytest.mark.parametrize("attack", ["attached", "boundary", "inline", "extra_inline", "foreign_role"])
def test_live_effective_role_drift_fails_closed(live, attack):
    current, role, inline, _ = live
    attached = []
    if attack == "attached":
        attached = ["arn:aws:iam::aws:policy/AdministratorAccess"]
    elif attack == "boundary":
        role["Boundary"] = {"PermissionsBoundaryArn": "foreign"}
    elif attack == "inline":
        inline = {}
    elif attack == "extra_inline":
        role["InlinePolicyNames"].append("Unreviewed")
    else:
        role["Arn"] += "foreign"
    with pytest.raises(ValueError, match="effective_live_role_drift"):
        desired_template(current, role, inline, attached)


@pytest.mark.parametrize(
    "attack",
    ["missing_page", "hidden_code", "replacement", "conditional_replacement", "trust_detail", "duplicate"],
)
def test_changeset_rejects_omissions_replacement_and_extra_resources(live, attack):
    current, role, inline, _ = live
    desired, _ = desired_template(current, role, inline, [])
    values = changes()
    if attack == "missing_page":
        values = values[:1]
    elif attack == "hidden_code":
        values.append({"ResourceChange": {"LogicalResourceId": "TenantWorker", "Action": "Modify"}})
    elif attack == "replacement":
        values[0]["ResourceChange"]["Replacement"] = "True"
    elif attack == "conditional_replacement":
        values[0]["ResourceChange"]["Replacement"] = "Conditional"
    elif attack == "trust_detail":
        values[0]["ResourceChange"]["Details"][0]["Target"]["Name"] = "AssumeRolePolicyDocument"
    else:
        values.append(copy.deepcopy(values[0]))
    with pytest.raises(ValueError):
        guard_iam_delta(current, desired, values)


def test_rollback_rebased_on_fresh_template_preserves_later_code(live):
    current, role, inline, _ = live
    desired, receipt = desired_template(current, role, inline, [])
    assert rollback_template(desired, receipt) == current
    desired["Resources"]["TenantWorker"]["Properties"]["Code"]["S3Key"] = "subsequent-reviewed-release.zip"
    rolled = rollback_template(desired, receipt)
    assert (
        rolled["Resources"]["TenantWorker"]["Properties"]["Code"]["S3Key"]
        == "subsequent-reviewed-release.zip"
    )
    assert rolled["Resources"][ROLE] == current["Resources"][ROLE]
    assert BOUNDARY not in rolled["Resources"]
    receipt["new_boundary"]["Properties"]["PolicyDocument"]["Statement"][-1]["Resource"] = "*"
    with pytest.raises(ValueError, match="rollback"):
        rollback_template(desired, receipt)


def test_generator_inputs_cannot_be_substituted(tmp_path):
    folder = tmp_path / "infra/worker_iam"
    shutil.copytree(ROOT / "infra/worker_iam", folder)
    data = json.loads((folder / "autopilot-baseline.json").read_text())
    data["Policies"][0]["Policy"]["Statement"].append(
        {"Effect": "Allow", "Action": "iam:PassRole", "Resource": "*"}
    )
    (folder / "autopilot-baseline.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="reviewed_input_changed"):
        load_inputs(tmp_path)


def add_api(current):
    current["Resources"]["TenantApi"] = {
        "Type": "AWS::Lambda::Function",
        "Properties": {
            "FunctionName": "connectivity-copilot-tenant-api",
            "Code": {"S3Key": "old-api.zip"},
            "Environment": {"Variables": {"PROXY_MANAGEMENT_ENABLED": "0", "OTHER": "preserved"}},
        },
    }


def test_combined_change_allows_only_approved_mcp_flag_and_keeps_proxy_disabled(live):
    from scripts.worker_iam_guard import guard_mcp_flag, mcp_flag_template, rollback_mcp_flag

    current, role, inline, _ = live
    add_api(current)
    desired, receipt = desired_template(current, role, inline, [], enable_mcp=True)
    assert receipt["mcp_enabled_requested"] is True
    assert receipt["mcp_flag_change"] == {"before_present": False, "before": None, "after": "1"}
    values = changes() + [
        {
            "ResourceChange": {
                "LogicalResourceId": "TenantApi",
                "ResourceType": "AWS::Lambda::Function",
                "Action": "Modify",
                "Replacement": "False",
                "Scope": ["Properties"],
                "Details": [
                    {
                        "Target": {
                            "Attribute": "Properties",
                            "Name": "Environment",
                            "RequiresRecreation": "Never",
                        }
                    }
                ],
            }
        }
    ]
    assert guard_iam_delta(current, desired, values, enable_mcp=True)["validated"]
    env = desired["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]
    assert env == {"PROXY_MANAGEMENT_ENABLED": "0", "OTHER": "preserved", "MCP_ENABLED": "1"}
    assert guard_mcp_flag(current, mcp_flag_template(current))["validated"]
    # Separate IAM rollback preserves the API flag. Separate flag rollback
    # preserves newer artifact code and independently restores the absent flag.
    rolled = rollback_template(desired, receipt)
    assert rolled["Resources"]["TenantApi"] == desired["Resources"]["TenantApi"]
    rolled["Resources"]["TenantApi"]["Properties"]["Code"]["S3Key"] = "later-release.zip"
    without_flag = rollback_mcp_flag(rolled, receipt)
    assert (
        "MCP_ENABLED" not in without_flag["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]
    )
    assert without_flag["Resources"]["TenantApi"]["Properties"]["Code"]["S3Key"] == "later-release.zip"
    desired["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"][
        "PROXY_MANAGEMENT_ENABLED"
    ] = "1"
    with pytest.raises(ValueError, match="unreviewed_delta"):
        guard_iam_delta(current, desired, values, enable_mcp=True)


@pytest.mark.parametrize("attack", ["proxy_flag", "api_code", "api_timeout", "role_trust"])
def test_mcp_flag_guard_cannot_modify_other_capabilities(live, attack):
    from scripts.worker_iam_guard import guard_mcp_flag, mcp_flag_template

    current, _, _, _ = live
    add_api(current)
    desired = mcp_flag_template(current)
    if attack == "proxy_flag":
        desired["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"][
            "PROXY_MANAGEMENT_ENABLED"
        ] = "1"
    elif attack == "api_code":
        desired["Resources"]["TenantApi"]["Properties"]["Code"]["S3Key"] = "unreviewed.zip"
    elif attack == "api_timeout":
        desired["Resources"]["TenantApi"]["Properties"]["Timeout"] = 300
    else:
        desired["Resources"][ROLE]["Properties"]["AssumeRolePolicyDocument"] = {}
    with pytest.raises(ValueError, match="unreviewed_mcp"):
        guard_mcp_flag(current, desired)


def derived_change(name, *, parent, property_name, resource_type):
    """Exact detail shape observed in the rejected real 2026-11-17 change set."""
    return {
        "ResourceChange": {
            "LogicalResourceId": name,
            "ResourceType": resource_type,
            "Action": "Modify",
            "Replacement": "False",
            "Scope": ["Properties"],
            "Details": [
                {
                    "Target": {
                        "Attribute": "Properties",
                        "Name": property_name,
                        "RequiresRecreation": "Never",
                    },
                    "Evaluation": "Dynamic",
                    "ChangeSource": "ResourceAttribute",
                    "CausingEntity": parent + ".Arn",
                }
            ],
        }
    }


def live_derived(live, *, enable_mcp):
    current, role, inline, _ = live
    current["Resources"]["TenantWorker"]["Properties"]["Role"] = {"Fn::GetAtt": [ROLE, "Arn"]}
    values = changes()
    dependencies = [
        derived_change(
            "TenantWorker", parent=ROLE, property_name="Role", resource_type="AWS::Lambda::Function"
        )
    ]
    if enable_mcp:
        add_api(current)
        current["Resources"]["TenantApiIntegration"] = {
            "Type": "AWS::ApiGatewayV2::Integration",
            "Properties": {
                "IntegrationType": "AWS_PROXY",
                "IntegrationUri": {"Fn::GetAtt": ["TenantApi", "Arn"]},
                "ApiId": "unchanged-private-api",
            },
        }
        values.append(
            {
                "ResourceChange": {
                    "LogicalResourceId": "TenantApi",
                    "Action": "Modify",
                    "ResourceType": "AWS::Lambda::Function",
                    "Replacement": "False",
                    "Scope": ["Properties"],
                    "Details": [
                        {
                            "Target": {
                                "Attribute": "Properties",
                                "Name": "Environment",
                                "RequiresRecreation": "Never",
                            }
                        }
                    ],
                }
            }
        )
        dependencies.append(
            derived_change(
                "TenantApiIntegration",
                parent="TenantApi",
                property_name="IntegrationUri",
                resource_type="AWS::ApiGatewayV2::Integration",
            )
        )
    desired, _ = desired_template(current, role, inline, [], enable_mcp=enable_mcp)
    return current, desired, values, dependencies


@pytest.mark.parametrize("enable_mcp", [False, True])
def test_exact_real_dynamic_arn_dependencies_are_allowed_only_unchanged(live, enable_mcp):
    current, desired, values, dependencies = live_derived(live, enable_mcp=enable_mcp)
    assert guard_iam_delta(current, desired, values + dependencies, enable_mcp=enable_mcp)["validated"]
    for dep in dependencies:
        name = dep["ResourceChange"]["LogicalResourceId"]
        assert current["Resources"][name] == desired["Resources"][name]


@pytest.mark.parametrize("dependency_index", [0, 1])
@pytest.mark.parametrize(
    "attack",
    [
        "entity",
        "source",
        "direct",
        "evaluation",
        "replacement",
        "scope",
        "property",
        "recreation",
        "extra_detail",
        "missing_detail",
        "duplicate",
        "template",
        "arn",
        "getatt_string",
    ],
)
def test_dynamic_dependencies_reject_any_unreviewed_shape(live, dependency_index, attack):
    current, desired, values, dependencies = live_derived(live, enable_mcp=True)
    item = dependencies[dependency_index]["ResourceChange"]
    detail = item["Details"][0]
    if attack == "entity":
        detail["CausingEntity"] = "OtherResource.Arn"
    elif attack == "source":
        detail["ChangeSource"] = "ResourceReference"
    elif attack == "direct":
        detail["ChangeSource"] = "DirectModification"
    elif attack == "evaluation":
        detail["Evaluation"] = "Static"
    elif attack == "replacement":
        item["Replacement"] = "Conditional"
    elif attack == "scope":
        item["Scope"] = ["Properties", "Metadata"]
    elif attack == "property":
        detail["Target"]["Name"] = "Code"
    elif attack == "recreation":
        detail["Target"]["RequiresRecreation"] = "Always"
    elif attack == "extra_detail":
        item["Details"].append(copy.deepcopy(detail))
    elif attack == "missing_detail":
        item["Details"] = []
    elif attack == "duplicate":
        dependencies.append(copy.deepcopy(dependencies[dependency_index]))
    elif attack == "template":
        desired["Resources"][item["LogicalResourceId"]]["Metadata"] = {"unreviewed": True}
    else:
        name = item["LogicalResourceId"]
        property_name = detail["Target"]["Name"]
        # Even unchanged current/desired resources must contain the exact reviewed
        # GetAtt(parent, Arn), never a foreign ARN, Fn::Sub or shorthand shape.
        replacement = (
            "arn:aws:iam::000000000000:role/foreign"
            if attack == "arn"
            else {"Fn::GetAtt": detail["CausingEntity"]}
        )
        current["Resources"][name]["Properties"][property_name] = replacement
        desired["Resources"][name]["Properties"][property_name] = copy.deepcopy(replacement)
    with pytest.raises(ValueError):
        guard_iam_delta(current, desired, values + dependencies, enable_mcp=True)


def test_api_dependency_requires_actually_planned_mcp_parent_change(live):
    current, desired, values, dependencies = live_derived(live, enable_mcp=True)
    current["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]["MCP_ENABLED"] = "1"
    # Recreate a valid IAM plan where MCP is already set: TenantApi isn't changed.
    approved, _, _ = load_inputs()
    role = {
        "Arn": f"arn:aws:iam::{ACCOUNT}:role/connectivity-copilot-tenant-worker",
        "Trust": approved["Properties"]["AssumeRolePolicyDocument"],
        "InlinePolicyNames": ["TenantResources"],
        "Boundary": None,
    }
    desired, _ = desired_template(
        current, role, approved["Properties"]["Policies"][0]["PolicyDocument"], [], enable_mcp=True
    )
    with pytest.raises(ValueError, match="parent_changed"):
        guard_iam_delta(current, desired, changes() + dependencies, enable_mcp=True)
