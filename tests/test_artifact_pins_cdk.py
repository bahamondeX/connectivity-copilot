import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from infra.artifact_pins import agent_code, services_code

ROOT = Path(__file__).resolve().parents[1]
AGENT_KEY = "artifacts/phase2/agent-" + "a" * 64 + ".zip"


def synth(tmp_path, pins):
    workspace = tmp_path / "fixture"
    shutil.copytree(
        ROOT / "infra", workspace / "infra", ignore=shutil.ignore_patterns("node_modules", "__pycache__")
    )
    config_path = workspace / "infra/auth-config.json"
    config = json.loads(config_path.read_text())
    config.pop("WorkerBaselineEnabled", None)
    # The synthetic manifest is deliberately independent of today's live pins.
    for name in (
        "AgentArtifactVersion",
        "AgentArtifactKey",
        "ServicesArtifactVersion",
        "ApiArtifact",
        "ApiArtifactVersion",
        "WorkerArtifact",
        "WorkerArtifactVersion",
    ):
        config.pop(name, None)
    config.update(pins)
    config_path.write_text(json.dumps(config))
    (workspace / ".build").mkdir()
    manifest = {
        name: {"key": AGENT_KEY if name == "agent" else "artifacts/phase2/lambda-" + "b" * 64 + ".zip"}
        for name in ("agent", "api", "tool", "collector")
    }
    (workspace / ".build/manifest.json").write_text(json.dumps(manifest))
    env = {
        **os.environ,
        "JSII_RUNTIME_PACKAGE_CACHE": "disabled",
        "AWS_EC2_METADATA_DISABLED": "true",
        "PYTHONPATH": str(workspace),
    }
    result = subprocess.run(
        [sys.executable, "infra/app.py"], cwd=workspace, env=env, capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError(result.stderr)
    return {
        name: json.loads((workspace / "cdk.out" / (name + ".template.json")).read_text())
        for name in (
            "ConnectivityCopilotRuntime",
            "ConnectivityCopilotIdentity",
            "ConnectivityCopilotTenants",
        )
    }


def test_actual_cdk_pins_tenant_and_agent_only_preserving_hooks_and_legacy(tmp_path):
    before = synth(tmp_path / "before", {})
    after = synth(
        tmp_path / "after",
        {
            "ServicesArtifactVersion": "lambda-version-123",
            "AgentArtifactVersion": "agent-version-456",
            "AgentArtifactKey": AGENT_KEY,
        },
    )
    assert before["ConnectivityCopilotIdentity"] == after["ConnectivityCopilotIdentity"]
    old_runtime = before["ConnectivityCopilotRuntime"]["Resources"]
    new_runtime = after["ConnectivityCopilotRuntime"]["Resources"]
    for name, value in old_runtime.items():
        if name != "AgentRuntime":
            assert new_runtime[name] == value
    old_agent = copy.deepcopy(old_runtime["AgentRuntime"])
    new_agent = copy.deepcopy(new_runtime["AgentRuntime"])
    old_code = old_agent["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]["S3"]
    new_code = new_agent["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]["S3"]
    assert new_code["VersionId"] == "agent-version-456"
    assert new_code["Prefix"] == AGENT_KEY
    del new_code["VersionId"]
    assert new_code == old_code
    assert new_agent == old_agent
    old_tenants = before["ConnectivityCopilotTenants"]["Resources"]
    new_tenants = after["ConnectivityCopilotTenants"]["Resources"]
    for name, old in old_tenants.items():
        new = copy.deepcopy(new_tenants[name])
        if old["Type"] == "AWS::Lambda::Function":
            assert new["Properties"]["Code"].pop("S3ObjectVersion") == "lambda-version-123"
        assert new == old


def test_actual_cdk_rejects_stale_agent_version_after_new_manifest(tmp_path):
    with pytest.raises(ValueError, match="agent_artifact_version_key_mismatch"):
        synth(
            tmp_path, {"AgentArtifactVersion": "old-version", "AgentArtifactKey": "artifacts/old-build.zip"}
        )


@pytest.mark.parametrize("value", [None, "", "null", {}, 42])
def test_invalid_optional_version_fails_closed(value):
    with pytest.raises(ValueError, match="invalid_artifact_version"):
        services_code({"ServicesArtifact": "artifact.zip", "ServicesArtifactVersion": value}, "bucket")
    with pytest.raises(ValueError, match="invalid_artifact_version"):
        agent_code(
            {"Bucket": "bucket"},
            {"agent": {"key": "new.zip"}},
            {"AgentArtifactVersion": value, "AgentArtifactKey": "new.zip"},
        )


def test_unconfigured_version_keeps_original_optional_behavior_without_stale_pin():
    source = {"Bucket": "bucket", "Prefix": "old.zip", "VersionId": "old-version"}
    assert agent_code(source, {"agent": {"key": "new.zip"}}, {}) == {"Bucket": "bucket", "Prefix": "new.zip"}
    assert source["VersionId"] == "old-version"
    assert services_code({"ServicesArtifact": "services.zip"}, "bucket") == {
        "S3Bucket": "bucket",
        "S3Key": "services.zip",
    }


def test_actual_cdk_per_resource_pins_change_only_api_worker_code(tmp_path):
    from scripts.active_release_guard import guard_active_release

    before = synth(tmp_path / "before", {})
    key = "artifacts/phase2/lambda-" + "c" * 64 + ".zip"
    after = synth(
        tmp_path / "after",
        {
            "ApiArtifact": key,
            "ApiArtifactVersion": "api-version",
            "WorkerArtifact": key,
            "WorkerArtifactVersion": "worker-version",
        },
    )
    assert before["ConnectivityCopilotIdentity"] == after["ConnectivityCopilotIdentity"]
    assert before["ConnectivityCopilotRuntime"] == after["ConnectivityCopilotRuntime"]
    old, new = (doc["ConnectivityCopilotTenants"] for doc in [before, after])
    guard_active_release("ConnectivityCopilotTenants", old, new, [], resources=["TenantApi", "TenantWorker"])
    for name, resource in old["Resources"].items():
        actual = copy.deepcopy(new["Resources"][name])
        if name in {"TenantApi", "TenantWorker"}:
            assert actual["Properties"]["Code"]["S3Key"] == key
            assert actual["Properties"]["Code"]["S3ObjectVersion"] == (
                "api-version" if name == "TenantApi" else "worker-version"
            )
            actual["Properties"]["Code"] = resource["Properties"]["Code"]
        assert actual == resource
