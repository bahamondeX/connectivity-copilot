import copy

import pytest

from infra.artifact_pins import services_code
from scripts.active_release_guard import ALLOWED, artifact_template, guard_active_release

STACK = "ConnectivityCopilotTenants"
CODE = {
    "S3Bucket": "connectivity-copilot-414135856271-us-east-1",
    "S3Key": "artifacts/phase2/lambda-" + "a" * 64 + ".zip",
    "S3ObjectVersion": "v1",
}


def current():
    return {
        "Resources": {
            name: {
                "Type": "AWS::Lambda::Function",
                "Properties": {
                    "Code": {"S3Bucket": CODE["S3Bucket"], "S3Key": "old.zip"},
                    "Role": "unchanged",
                    "Environment": {"Variables": {"ENABLED": "1"}},
                },
            }
            for name in ALLOWED[STACK]
        }
    }


@pytest.mark.parametrize("selection", [["TenantWorker"], ["TenantApi"], ["TenantApi", "TenantWorker"]])
def test_selected_artifact_only_preserves_every_other_resource(selection):
    before = current()
    after = artifact_template(STACK, before, CODE, None, resources=selection)
    for name in before["Resources"]:
        expected = copy.deepcopy(before["Resources"][name])
        if name in selection:
            expected["Properties"]["Code"] = CODE
        assert after["Resources"][name] == expected
    assert before == current()
    guard_active_release(STACK, before, after, [], resources=selection)


@pytest.mark.parametrize(
    "selection", [[], ["TenantTool"], ["TenantWorker", "TenantDispatcher"], ["AgentRuntime"]]
)
def test_rejects_selection_widening(selection):
    with pytest.raises(ValueError, match="selection"):
        artifact_template(STACK, current(), CODE, None, resources=selection)


@pytest.mark.parametrize(
    "name,field",
    [
        ("TenantWorker", "Role"),
        ("TenantApi", "Environment"),
        ("TenantTool", "Code"),
        ("TenantDispatcher", "Code"),
    ],
)
def test_rejects_unselected_code_and_selected_settings(name, field):
    before = current()
    after = artifact_template(STACK, before, CODE, None, resources=["TenantApi", "TenantWorker"])
    after["Resources"][name]["Properties"][field] = "changed"
    with pytest.raises(ValueError):
        guard_active_release(STACK, before, after, [], resources=["TenantApi", "TenantWorker"])


def test_resource_specific_pins_never_leak_to_other_functions():
    config = {
        "ServicesArtifact": "old.zip",
        "ServicesArtifactVersion": "old",
        "ApiArtifact": CODE["S3Key"],
        "ApiArtifactVersion": "api-v",
        "WorkerArtifact": CODE["S3Key"],
        "WorkerArtifactVersion": "worker-v",
    }
    for name in ALLOWED[STACK]:
        code = services_code(config, CODE["S3Bucket"], name)
        assert code["S3ObjectVersion"] == {"TenantApi": "api-v", "TenantWorker": "worker-v"}.get(name, "old")


@pytest.mark.parametrize(
    "pin",
    [
        {"WorkerArtifact": CODE["S3Key"]},
        {"WorkerArtifactVersion": "v"},
        {"WorkerArtifact": "latest.zip", "WorkerArtifactVersion": "v"},
        {"WorkerArtifact": CODE["S3Key"], "WorkerArtifactVersion": "null"},
    ],
)
def test_partial_or_unpinned_override_rejected(pin):
    with pytest.raises(ValueError):
        services_code({"ServicesArtifact": "old.zip", **pin}, CODE["S3Bucket"], "TenantWorker")
