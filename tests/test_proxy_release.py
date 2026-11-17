import copy
import fnmatch

import pytest

from infra.proxy_release import ACCOUNT, BUCKET, ROLES, boundary, guard_changes, template
from scripts.active_release_guard import ALLOWED, artifact_template, guard_active_release

KEY = "artifacts/phase2/lambda-" + "a" * 64 + ".zip"
POLICY = {"Version": "2012-10-17", "Statement": []}


@pytest.mark.parametrize("kind", ROLES)
def test_boundary_separates_raw_ingress_writes_from_analytical_evidence(kind):
    for prefix, expected in [("proxy-raw", kind == "ingest"), ("proxy-evidence", kind == "consumer")]:
        target = f"arn:aws:s3:::{BUCKET}/{prefix}/owner/namespace/event.json"
        allowed = any(
            "s3:PutObject" in statement["Action"]
            and any(
                fnmatch.fnmatchcase(target, item)
                for item in (
                    [statement["Resource"]]
                    if isinstance(statement["Resource"], str)
                    else statement["Resource"]
                )
            )
            for statement in boundary(kind)["Statement"]
        )
        assert allowed is expected


def plan():
    return template(dict.fromkeys(ROLES, POLICY), KEY, "version-1")


def test_additive_plan_is_inactive_and_retains_existing_lake():
    resources = plan()["Resources"]
    assert all(name.startswith("Proxy") for name in resources)
    assert not any(
        v["Type"] in {"AWS::S3::Bucket", "AWS::DynamoDB::Table", "AWS::ApiGatewayV2::Route"}
        for v in resources.values()
    )
    for value in resources.values():
        assert value["DeletionPolicy"] == value["UpdateReplacePolicy"] == "Retain"
        if value["Type"] == "AWS::Lambda::Function":
            assert value["Properties"]["ReservedConcurrentExecutions"] == 0
        if value["Type"] == "AWS::Events::Rule":
            assert value["Properties"]["State"] == "DISABLED"
    assert resources["ProxyConsumerMapping"]["Properties"]["Enabled"] is False
    table = resources["ProxyEventsTable"]["Properties"]
    iceberg = table["OpenTableFormatInput"]["IcebergInput"]["IcebergTableInput"]
    assert table["CatalogId"] == ACCOUNT
    assert table["Name"] == "proxy_events"
    assert "TableInput" not in table
    assert iceberg["Location"] == f"s3://{BUCKET}/warehouse/proxy_events/"
    assert {f["Transform"] for f in iceberg["PartitionSpec"]["Fields"]} == {"day", "identity"}
    assert resources["ProxyJobsQueue"]["Properties"]["VisibilityTimeout"] >= 6 * 900


@pytest.mark.parametrize("kind", ROLES)
def test_every_role_has_independent_boundary_and_no_management_privilege(kind):
    resources = plan()["Resources"]
    name = "Proxy" + kind.title()
    assert resources[name + "Role"]["Properties"]["PermissionsBoundary"] == {"Ref": name + "Boundary"}
    actions = {a for statement in boundary(kind)["Statement"] for a in statement["Action"]}
    assert not any(a.startswith(("iam:", "kms:", "s3-object-lambda:")) or "*" in a for a in actions)
    assert "s3:BypassGovernanceRetention" not in actions
    if kind in {"ingest", "dispatcher"}:
        assert not any(a.startswith("athena:") for a in actions)
    if kind != "purge":
        assert "s3:DeleteObjectVersion" not in actions


@pytest.mark.parametrize(
    "change",
    [
        {"LogicalResourceId": "TenantApi", "Action": "Add"},
        {"LogicalResourceId": "ProxyRole", "Action": "Modify", "Replacement": "False"},
        {"LogicalResourceId": "ProxyRole", "Action": "Add", "Replacement": "Conditional"},
        {"LogicalResourceId": "ProxyRole", "Action": "Remove"},
    ],
)
def test_initial_changeset_rejects_mutation_or_replacement(change):
    with pytest.raises(ValueError):
        guard_changes([{"ResourceChange": change}])


def test_initial_changeset_accepts_only_proxy_additions():
    guard_changes([{"ResourceChange": {"LogicalResourceId": "ProxyRole", "Action": "Add"}}])
    with pytest.raises(ValueError):
        template(dict.fromkeys(ROLES, POLICY), KEY, "null")


def test_active_release_only_artifact_change_preserves_google_and_flags():
    old = {
        "Resources": {
            "TenantApi": {
                "Type": "AWS::Lambda::Function",
                "Properties": {
                    "Code": {"S3Bucket": BUCKET, "S3Key": "old"},
                    "Environment": {"Variables": {"TenantActive": "1", "GOOGLE": "1"}},
                },
            }
        }
    }
    new = copy.deepcopy(old)
    new["Resources"]["TenantApi"]["Properties"]["Code"] = {
        "S3Bucket": BUCKET,
        "S3Key": KEY,
        "S3ObjectVersion": "v1",
    }
    changes = [
        {"ResourceChange": {"LogicalResourceId": "TenantApi", "Action": "Modify", "Replacement": "False"}}
    ]
    assert guard_active_release("ConnectivityCopilotTenants", old, new, changes)["artifact_only"]
    new["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]["GOOGLE"] = "0"
    with pytest.raises(ValueError, match="non_artifact_template_change"):
        guard_active_release("ConnectivityCopilotTenants", old, new, changes)


def test_active_release_rejects_foreign_mutation_and_conditional_replacement():
    current = {
        "Resources": {
            "AgentRuntime": {
                "Type": "AWS::BedrockAgentCore::Runtime",
                "Properties": {
                    "AgentRuntimeArtifact": {
                        "CodeConfiguration": {"Code": {"S3": {"Bucket": BUCKET, "Prefix": KEY}}}
                    },
                    "EnvironmentVariables": {"REQUIRE_TENANT_SERVICE_CONTEXT": "1"},
                },
            }
        }
    }
    changes = [
        {
            "ResourceChange": {
                "LogicalResourceId": "AgentRuntime",
                "Action": "Modify",
                "Replacement": "Conditional",
            }
        }
    ]
    with pytest.raises(ValueError, match="replacement_or_nonmodify"):
        guard_active_release("ConnectivityCopilotRuntime", current, current, changes)
    desired = copy.deepcopy(current)
    desired["Resources"]["AgentRuntime"]["Properties"]["EnvironmentVariables"] = {}
    with pytest.raises(ValueError, match="non_artifact_template_change"):
        guard_active_release("ConnectivityCopilotRuntime", current, desired, [])


def test_live_artifact_builder_preserves_google_flags_and_foreign_resources():
    stack = "ConnectivityCopilotTenants"
    current = {
        "Resources": {
            name: {
                "Type": "AWS::Lambda::Function",
                "Properties": {
                    "Code": {"S3Bucket": BUCKET, "S3Key": "old"},
                    "Environment": {"Variables": {"TenantActive": "1", "GOOGLE": "verified"}},
                },
            }
            for name in ALLOWED[stack]
        }
    }
    current["Resources"]["TenantApiRole"] = {"Type": "AWS::IAM::Role", "Properties": {"RoleName": "existing"}}
    code = {"S3Bucket": BUCKET, "S3Key": KEY, "S3ObjectVersion": "actual-version"}
    desired = artifact_template(stack, current, code, {})
    assert desired["Resources"]["TenantApiRole"] == current["Resources"]["TenantApiRole"]
    assert (
        desired["Resources"]["TenantApi"]["Properties"]["Environment"]
        == current["Resources"]["TenantApi"]["Properties"]["Environment"]
    )
    assert current["Resources"]["TenantApi"]["Properties"]["Code"]["S3Key"] == "old"
