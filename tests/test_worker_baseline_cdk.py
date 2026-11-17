import copy
import json
from pathlib import Path

import pytest

from scripts.worker_iam_guard import BOUNDARY, ROLE, ROOT, load_inputs


def render(config, tmp_path, monkeypatch):
    monkeypatch.setenv("JSII_RUNTIME_PACKAGE_CACHE", "disabled")
    monkeypatch.syspath_prepend(str(ROOT / "infra"))
    import aws_cdk as cdk
    from aws_cdk.assertions import Template
    from tenant_services import services

    app = cdk.App(outdir=str(tmp_path / "cdk"))
    stack = cdk.Stack(app, "ReconcileTest", env=cdk.Environment(account="414135856271", region="us-east-1"))
    services(stack, config)
    return Template.from_stack(stack).to_json()


@pytest.fixture
def config():
    value = json.loads((ROOT / "infra/auth-config.json").read_text())
    value.pop("WorkerBaselineEnabled", None)
    value.pop("ProxyManagementEnabled", None)
    return value


def test_preflag_cdk_preserves_exact_approved_original_identity(config, tmp_path, monkeypatch):
    approved, _, _ = load_inputs()
    rendered = render(config, tmp_path, monkeypatch)
    assert rendered["Resources"][ROLE] == approved
    assert BOUNDARY not in rendered["Resources"]
    actions = [
        a
        for p in rendered["Resources"][ROLE]["Properties"]["Policies"]
        for s in p["PolicyDocument"]["Statement"]
        for a in s["Action"]
    ]
    assert "athena:GetWorkGroup" not in actions
    assert "dynamodb:ConditionCheckItem" not in actions


def test_postflag_cdk_matches_iam_guard_without_other_resource_changes(config, tmp_path, monkeypatch):
    before = render(config, tmp_path / "before", monkeypatch)
    config["WorkerBaselineEnabled"] = True
    after = render(config, tmp_path / "after", monkeypatch)
    from worker_baseline import reviewed_worker_resources

    expected = reviewed_worker_resources()
    assert after["Resources"][ROLE] == expected[ROLE]
    assert after["Resources"][BOUNDARY] == expected[BOUNDARY]
    assert (
        after["Resources"][ROLE]["Properties"]["Policies"][0]
        == before["Resources"][ROLE]["Properties"]["Policies"][0]
    )
    assert set(after["Resources"]) - set(before["Resources"]) == {BOUNDARY}
    for name, value in before["Resources"].items():
        if name != ROLE:
            assert after["Resources"][name] == value
    assert (
        "PROXY_MANAGEMENT_ENABLED"
        not in after["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]
    )


def test_existing_identity_drift_is_rejected_instead_of_overwritten(config, tmp_path, monkeypatch):
    render(config, tmp_path, monkeypatch)
    from worker_baseline import reconcile_worker_properties, reviewed_worker_resources

    approved, _, _ = load_inputs()
    changed = copy.deepcopy(approved["Properties"])
    changed["Policies"][0]["PolicyDocument"]["Statement"].append(
        {"Effect": "Allow", "Action": ["s3:*"], "Resource": "*"}
    )
    with pytest.raises(ValueError, match="worker_base_identity_drift"):
        reconcile_worker_properties(changed, reviewed_worker_resources())


def test_baseline_flag_does_not_authorize_proxy_management(config, tmp_path, monkeypatch):
    config.update(WorkerBaselineEnabled=True, ProxyManagementEnabled=True)
    with pytest.raises(ValueError, match="does_not_approve_proxy"):
        render(config, tmp_path, monkeypatch)


def test_review_input_hashes_are_enforced(tmp_path, monkeypatch, config):
    render(config, tmp_path / "setup", monkeypatch)
    from worker_baseline import reviewed_worker_resources

    folder = tmp_path / "tampered" / "infra/worker_iam"
    folder.mkdir(parents=True)
    for file in (ROOT / "infra/worker_iam").iterdir():
        if file.is_file():
            (folder / file.name).write_bytes(file.read_bytes())
    (folder / "autopilot-baseline.json").write_text("{}")
    with pytest.raises(ValueError, match="reviewed_input_changed"):
        reviewed_worker_resources(root=Path(tmp_path / "tampered"))
