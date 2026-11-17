"""Pure fake control-plane tests. No boto3 clients or real AWS operations."""

import copy
import json
from types import SimpleNamespace

import pytest

from scripts import apply_worker_iam as runner
from scripts.worker_iam_guard import ACCOUNT, BOUNDARY, ROLE, load_inputs
from tests.test_worker_iam_guard import changes


class Pages:
    def __init__(self, function):
        self.function = function

    def paginate(self, **kwargs):
        yield from self.function(**kwargs)


class IAM:
    def __init__(self):
        approved, _, _ = load_inputs()
        self.arn = f"arn:aws:iam::{ACCOUNT}:role/{runner.ROLE_NAME}"
        self.role = {
            "Arn": self.arn,
            "RoleName": runner.ROLE_NAME,
            "RoleId": "stable-id",
            "Path": "/",
            "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": approved["Properties"]["AssumeRolePolicyDocument"],
        }
        self.inline = {p["PolicyName"]: p["PolicyDocument"] for p in approved["Properties"]["Policies"]}
        self.attached = []
        self.boundary = None

    def get_role(self, **kwargs):
        assert kwargs == {"RoleName": runner.ROLE_NAME}
        return {"Role": copy.deepcopy(self.role)}

    def get_role_policy(self, **kwargs):
        assert kwargs["RoleName"] == runner.ROLE_NAME
        return {"PolicyDocument": copy.deepcopy(self.inline[kwargs["PolicyName"]])}

    def get_paginator(self, name):
        if name == "list_role_policies":
            return Pages(lambda **kwargs: [{"PolicyNames": [n]} for n in sorted(self.inline)])
        assert name == "list_attached_role_policies"
        return Pages(lambda **kwargs: [{"AttachedPolicies": []}, {"AttachedPolicies": self.attached}])

    def get_policy(self, **kwargs):
        assert kwargs["PolicyArn"] == runner.BOUNDARY_ARN
        return {"Policy": {"DefaultVersionId": "v1"}}

    def get_policy_version(self, **kwargs):
        assert kwargs == {"PolicyArn": runner.BOUNDARY_ARN, "VersionId": "v1"}
        return {"PolicyVersion": {"Document": self.boundary}}

    def apply(self, template):
        self.inline = {
            p["PolicyName"]: p["PolicyDocument"]
            for p in template["Resources"][ROLE]["Properties"]["Policies"]
        }
        self.role["PermissionsBoundary"] = {"PermissionsBoundaryArn": runner.BOUNDARY_ARN}
        self.boundary = template["Resources"][BOUNDARY]["Properties"]["PolicyDocument"]


class Analyzer:
    def __init__(self):
        self.findings = []
        self.calls = 0

    def get_paginator(self, name):
        assert name == "validate_policy"

        def pages(**kwargs):
            assert kwargs["policyType"] == "IDENTITY_POLICY"
            self.calls += 1
            return [{"findings": []}, {"findings": self.findings}]

        return Pages(pages)


class CFN:
    def __init__(self, iam):
        approved, _, _ = load_inputs()
        self.iam = iam
        self.template = {
            "Resources": {
                ROLE: approved,
                "TenantApi": {
                    "Type": "AWS::Lambda::Function",
                    "Properties": {
                        "FunctionName": "connectivity-copilot-tenant-api",
                        "Code": {"S3Key": "same.zip"},
                        "Environment": {"Variables": {"EXISTING": "preserved"}},
                    },
                },
            }
        }
        self.nonce = "before"
        self.stack_id = f"arn:aws:cloudformation:us-east-1:{ACCOUNT}:stack/{runner.STACK}/id"
        self.change_id = f"arn:aws:cloudformation:us-east-1:{ACCOUNT}:changeSet/worker-baseline/id"
        self.create_calls, self.execute_calls = [], []
        self.desired = None
        self.mcp_changed = False
        self.execution = "AVAILABLE"
        self.lost_ack = False
        self.extra_changes = []

    def describe_stacks(self, **kwargs):
        return {
            "Stacks": [
                {
                    "StackName": runner.STACK,
                    "StackId": self.stack_id,
                    "StackStatus": "UPDATE_COMPLETE",
                    "CreationTime": "created",
                    "LastUpdatedTime": self.nonce,
                    "Parameters": [{"ParameterKey": "Preserved", "ParameterValue": "never-record-value"}],
                }
            ]
        }

    def get_template(self, **kwargs):
        return {"TemplateBody": copy.deepcopy(self.desired if "ChangeSetName" in kwargs else self.template)}

    def create_change_set(self, **kwargs):
        self.create_calls.append(kwargs)
        assert kwargs["ChangeSetType"] == "UPDATE"
        assert kwargs["Capabilities"] == ["CAPABILITY_NAMED_IAM"]
        assert kwargs["Parameters"] == [{"ParameterKey": "Preserved", "UsePreviousValue": True}]
        self.desired = json.loads(kwargs["TemplateBody"])
        self.mcp_changed = self.template["Resources"]["TenantApi"] != self.desired["Resources"]["TenantApi"]
        return {"Id": self.change_id}

    def get_paginator(self, name):
        assert name == "describe_change_set"

        def pages(**kwargs):
            assert kwargs["ChangeSetName"] == self.change_id
            values = changes()
            if self.mcp_changed:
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
            values += self.extra_changes
            header = {
                "ChangeSetId": self.change_id,
                "StackId": self.stack_id,
                "Status": "CREATE_COMPLETE",
                "ExecutionStatus": self.execution,
            }
            return [{**header, "Changes": [v]} for v in values]

        return Pages(pages)

    def execute_change_set(self, **kwargs):
        assert kwargs["DisableRollback"] is False
        self.execute_calls.append(kwargs)
        self.template = copy.deepcopy(self.desired)
        self.iam.apply(self.template)
        self.execution, self.nonce = "EXECUTE_COMPLETE", "after"
        if self.lost_ack:
            self.lost_ack = False
            raise TimeoutError("simulated lost acknowledgement")


@pytest.fixture
def environment(monkeypatch):
    iam, analyzer = IAM(), Analyzer()
    cfn = CFN(iam)
    clients = {
        "iam": iam,
        "cloudformation": cfn,
        "accessanalyzer": analyzer,
        "sts": SimpleNamespace(get_caller_identity=lambda: {"Account": ACCOUNT}),
    }
    session = SimpleNamespace(region_name="us-east-1", client=lambda name: clients[name])
    monkeypatch.setattr(runner, "source_pin", lambda root: {"commit": "pinned", "tree_sha256": "source"})
    return session, cfn, iam, analyzer


def test_prepare_execute_exact_template_iam_readback_and_private_receipt(environment, tmp_path):
    session, cfn, iam, analyzer = environment
    path = tmp_path / "receipt.json"
    prepared = runner.prepare(session, path, enable_mcp=True)
    assert prepared["status"] == "prepared" and not cfn.execute_calls
    assert path.stat().st_mode & 0o777 == 0o600
    assert analyzer.calls == 2
    result = runner.execute(session, path)
    assert result["status"] == "complete" and len(cfn.execute_calls) == 1
    assert result["iam_after"]["boundary"]["document"] == iam.boundary
    assert (
        cfn.template["Resources"]["TenantApi"]["Properties"]["Environment"]["Variables"]["MCP_ENABLED"] == "1"
    )
    assert "never-record-value" not in path.read_text()
    assert runner.execute(session, path)["status"] == "complete"
    assert len(cfn.execute_calls) == 1


@pytest.mark.parametrize("drift", ["nonce", "iam", "template", "changes", "source"])
def test_execute_rejects_drift_before_mutation(environment, tmp_path, monkeypatch, drift):
    session, cfn, iam, _ = environment
    path = tmp_path / "receipt.json"
    runner.prepare(session, path)
    if drift == "nonce":
        cfn.nonce = "other update"
    elif drift == "iam":
        iam.inline["unexpected"] = {"Statement": []}
    elif drift == "template":
        cfn.template["Description"] = "out of band"
    elif drift == "changes":
        cfn.extra_changes = [{"ResourceChange": {"LogicalResourceId": "Other"}}]
    else:
        monkeypatch.setattr(runner, "source_pin", lambda root: {"commit": "different"})
    with pytest.raises(ValueError):
        runner.execute(session, path)
    assert not cfn.execute_calls


def test_lost_execute_ack_resumes_saved_intent_without_duplicate_execution(environment, tmp_path):
    session, cfn, _, _ = environment
    path = tmp_path / "receipt.json"
    runner.prepare(session, path)
    cfn.lost_ack = True
    with pytest.raises(TimeoutError):
        runner.execute(session, path)
    intent = json.loads(path.read_text())
    assert intent["execution_intent"] and intent["status"] == "executing"
    assert runner.execute(session, path)["status"] == "complete"
    assert len(cfn.execute_calls) == 1


@pytest.mark.parametrize("finding", ["ERROR", "SECURITY_WARNING", "unknown"])
def test_access_analyzer_later_page_blocks_prepare(environment, tmp_path, finding):
    session, cfn, _, analyzer = environment
    analyzer.findings = [{"findingType": finding, "issueCode": "review-needed"}]
    with pytest.raises(ValueError, match="access_analyzer"):
        runner.prepare(session, tmp_path / "receipt.json")
    assert not cfn.create_calls


def test_attached_managed_policy_on_later_page_rejected(environment, tmp_path):
    session, cfn, iam, _ = environment
    iam.attached = [{"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}]
    with pytest.raises(ValueError, match="effective_live_role_drift"):
        runner.prepare(session, tmp_path / "receipt.json")
    assert not cfn.create_calls


def test_readback_drift_fails_without_claiming_complete(environment, tmp_path, monkeypatch):
    session, cfn, iam, _ = environment
    path = tmp_path / "receipt.json"
    runner.prepare(session, path)
    original = iam.apply

    def altered(template):
        original(template)
        iam.boundary = {"Statement": []}

    monkeypatch.setattr(iam, "apply", altered)
    with pytest.raises(ValueError, match="readback_mismatch"):
        runner.execute(session, path)
    assert json.loads(path.read_text())["status"] == "executing"


def test_wrong_account_region_and_public_receipt_rejected(environment, tmp_path):
    session, cfn, _, _ = environment
    path = tmp_path / "receipt.json"
    runner.prepare(session, path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private_regular_receipt"):
        runner.execute(session, path)
    session.region_name = "eu-west-1"
    with pytest.raises(ValueError, match="account_or_region"):
        runner.execute(session, path)
    assert not cfn.execute_calls


def test_source_pin_hashes_actual_tracked_bytes_and_rejects_links(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "clean_commit", lambda root: "fixed-commit")
    monkeypatch.setattr(runner, "git", lambda *args, **kwargs: b"code.py\x00")
    path = tmp_path / "code.py"
    path.write_text("original")
    original = runner.source_pin(tmp_path)
    path.write_text("changed despite same commit")
    assert runner.source_pin(tmp_path) != original
    path.unlink()
    target = tmp_path / "target.py"
    target.write_text("content")
    path.symlink_to(target)
    with pytest.raises(ValueError, match="regular_file"):
        runner.source_pin(tmp_path)
