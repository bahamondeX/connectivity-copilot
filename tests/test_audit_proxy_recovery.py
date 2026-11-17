import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from scripts import audit_proxy_recovery as runner
from scripts.plan_proxy_recovery import plan, retained_identifiers


def full():
    return json.loads(Path("infra/proxy/inactive.template.json").read_text())


class Cloud:
    region_name = runner.REGION

    def __init__(self):
        self.account = runner.ACCOUNT
        self.calls = []
        self.override = {}
        self.resources = full()["Resources"]
        self.old = full()
        p = self.old["Resources"]["ProxyEventsTable"]["Properties"]
        p.pop("Name")
        p["TableInput"] = {"Name": "proxy_events", "TableType": "EXTERNAL_TABLE"}
        self.current_log = ""

    def client(self, name):
        return self

    def get_paginator(self, operation):
        assert operation == "describe_log_groups"
        return SimpleNamespace(paginate=lambda **kw: iter([{"logGroups": self.override.get("logs", [])}]))

    def __getattr__(self, method):
        def call(**kwargs):
            self.calls.append(method)
            assert not method.startswith(("create_", "execute_", "delete_", "put_", "update_"))
            if method in self.override:
                value = self.override[method]
                if isinstance(value, Exception):
                    raise value
                return value
            if method == "get_caller_identity":
                return {"Account": self.account}
            if method == "describe_stacks":
                if kwargs["StackName"] == runner.NEW_STACK:
                    raise ClientError(
                        {"Error": {"Code": "ValidationError", "Message": "does not exist"}}, method
                    )
                return {"Stacks": [{"StackId": runner.FAILED_STACK, "StackStatus": "ROLLBACK_COMPLETE"}]}
            if method == "get_template":
                return {"TemplateBody": self.old}
            if method in ("get_policy", "get_policy_version"):
                role = kwargs["PolicyArn"].split("proxy-")[1].split("-boundary")[0]
                if method == "get_policy":
                    return {
                        "Policy": {
                            "Arn": kwargs["PolicyArn"],
                            "PolicyId": role,
                            "DefaultVersionId": "v1",
                            "AttachmentCount": 0,
                            "PermissionsBoundaryUsageCount": 0,
                        }
                    }
                return {
                    "PolicyVersion": {
                        "Document": self.resources["Proxy" + role.title() + "Boundary"]["Properties"][
                            "PolicyDocument"
                        ]
                    }
                }
            missing = {
                "get_role": "NoSuchEntity",
                "get_function_configuration": "ResourceNotFoundException",
                "get_queue_url": "QueueDoesNotExist",
                "describe_rule": "ResourceNotFoundException",
                "get_table": "EntityNotFoundException",
            }
            if method in missing:
                raise ClientError({"Error": {"Code": missing[method], "Message": "absent"}}, method)
            if method == "get_queue_attributes":
                return {
                    "Attributes": {
                        "QueueArn": f"arn:aws:sqs:{runner.REGION}:{runner.ACCOUNT}:connectivity-copilot-proxy-dlq",
                        "MessageRetentionPeriod": "1209600",
                        "SqsManagedSseEnabled": "true",
                        "ApproximateNumberOfMessages": "0",
                        "ApproximateNumberOfMessagesNotVisible": "0",
                        "ApproximateNumberOfMessagesDelayed": "0",
                        "CreatedTimestamp": "1",
                    }
                }
            if method == "list_objects_v2":
                return {"KeyCount": 0, "IsTruncated": False}
            if method == "get_integrations":
                return {"Items": []}
            if method == "get_routes":
                return {"Items": [{"RouteId": "a", "RouteKey": "ANY /v1/{proxy+}"}]}
            if method == "get_work_group":
                return {
                    "WorkGroup": {
                        "State": "ENABLED",
                        "Configuration": {
                            "EnforceWorkGroupConfiguration": True,
                            "EngineVersion": {"EffectiveEngineVersion": "Athena engine version 3"},
                            "BytesScannedCutoffPerQuery": 100000000,
                        },
                    }
                }
            raise AssertionError(method)

        return call


def test_snapshot_read_only_exact_five():
    cloud = Cloud()
    result = runner.snapshot(cloud, full())
    assert len(result["inventory"]) == 5
    assert len(result["absent_logs"]) == 4
    assert len(result["policies"]) == 4


@pytest.mark.parametrize(
    "method,value",
    [
        ("describe_stacks", {"Stacks": [{"StackId": "foreign", "StackStatus": "ROLLBACK_COMPLETE"}]}),
        ("get_role", {"Role": {}}),
        ("get_function_configuration", {"FunctionName": "existing"}),
        ("get_queue_url", {"QueueUrl": "existing"}),
        ("describe_rule", {"Name": "existing"}),
        ("get_table", {"Table": {"Name": "existing"}}),
        ("list_objects_v2", {"KeyCount": 1, "Contents": [{"Key": "metadata"}], "IsTruncated": False}),
        ("list_objects_v2", {}),
        ("get_routes", {"Items": [{"RouteId": "a", "RouteKey": "POST /ingest"}]}),
        ("get_work_group", {"WorkGroup": {"State": "DISABLED"}}),
    ],
)
def test_snapshot_rejects_collisions_unknown_and_activation(method, value):
    cloud = Cloud()
    cloud.override[method] = value
    with pytest.raises(ValueError):
        runner.snapshot(cloud, full())


def test_access_denied_never_means_absence():
    cloud = Cloud()
    cloud.override["get_role"] = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "GetRole"
    )
    with pytest.raises(ClientError):
        runner.snapshot(cloud, full())


def test_wrong_account():
    cloud = Cloud()
    cloud.account = "000000000000"
    with pytest.raises(ValueError):
        runner.snapshot(cloud, full())


def test_existing_log_rejected():
    cloud = Cloud()
    cloud.override["logs"] = [{"logGroupName": "/aws/lambda/connectivity-copilot-proxy-ingest"}]
    with pytest.raises(ValueError):
        runner.snapshot(cloud, full())


@pytest.mark.parametrize(
    "attribute,value",
    [
        ("ApproximateNumberOfMessages", "1"),
        ("ApproximateNumberOfMessagesDelayed", None),
        ("Policy", "{}"),
        ("KmsMasterKeyId", "key"),
        ("CreatedTimestamp", None),
        ("SqsManagedSseEnabled", "false"),
    ],
)
def test_queue_drift_and_unknown_counts_rejected(attribute, value):
    cloud = Cloud()
    attrs = cloud.get_queue_attributes()["Attributes"]
    attrs[attribute] = value
    cloud.override["get_queue_attributes"] = {"Attributes": attrs}
    with pytest.raises(ValueError):
        runner.snapshot(cloud, full())


def fixture_receipt():
    cloud = Cloud()
    snap = runner.snapshot(cloud, full())
    desired = plan(
        full(), snap["inventory"], stack_status="ROLLBACK_COMPLETE", absent_logs=set(snap["absent_logs"])
    )["template"]
    return {
        "schema_version": "proxy-recovery-audit-1",
        "status": "audited_not_prepared",
        "source": {"commit": "a"},
        "artifact_receipt": "artifact.json",
        "artifact": {"sha256": "a"},
        "snapshot": snap,
        "snapshot_sha256": runner.digest(snap),
        "desired": desired,
        "template_sha256": runner.digest(desired),
    }


def test_receipt_exclusive_and_private(tmp_path, monkeypatch):
    receipt = fixture_receipt()
    monkeypatch.setattr(runner, "collect", lambda *args: receipt)
    path = tmp_path / "r.json"
    runner.audit(None, Path("a"), path)
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        runner.audit(None, Path("a"), path)
    assert runner.check(None, path) == receipt


@pytest.mark.parametrize(
    "field", ["source", "artifact", "snapshot", "snapshot_sha256", "desired", "template_sha256"]
)
def test_check_rejects_drift(tmp_path, monkeypatch, field):
    receipt = fixture_receipt()
    path = tmp_path / "r.json"
    runner.save(path, receipt)
    fresh = copy.deepcopy(receipt)
    fresh[field] = "changed"
    monkeypatch.setattr(runner, "collect", lambda *args: fresh)
    with pytest.raises(ValueError, match="drift"):
        runner.check(None, path)


def test_exact_add_only_changes_and_rejections():
    receipt = fixture_receipt()
    desired = receipt["desired"]
    changes = [
        {"ResourceChange": {"LogicalResourceId": name, "ResourceType": value["Type"], "Action": "Add"}}
        for name, value in desired["Resources"].items()
    ]
    runner.validate_changes(receipt, changes, desired)
    for bad in [changes[:-1], changes + [changes[0]]]:
        with pytest.raises(ValueError):
            runner.validate_changes(receipt, bad, desired)
    for field, value in [
        ("Action", "Modify"),
        ("Replacement", "True"),
        ("LogicalResourceId", "Foreign"),
        ("Details", [{}]),
    ]:
        bad = copy.deepcopy(changes)
        bad[0]["ResourceChange"][field] = value
        with pytest.raises(ValueError):
            runner.validate_changes(receipt, bad, desired)


def test_execute_unconditionally_disabled():
    with pytest.raises(ValueError, match="apply_disabled"):
        runner.execute(None)


@pytest.mark.parametrize("change", ["source", "snapshot", "review"])
def test_collect_requires_stable_source_snapshot_and_full_review(monkeypatch, change, tmp_path):
    monkeypatch.setattr(runner, "identity", lambda session: None)
    pins = iter([{"commit": "a"}, {"commit": "b" if change == "source" else "a"}])
    monkeypatch.setattr(runner, "source_pin", lambda root: next(pins))
    monkeypatch.setattr(runner.base, "artifact", lambda *a, **k: {"sha256": "a"})
    monkeypatch.setattr(runner.base, "build", lambda *a: full())
    snap = fixture_receipt()["snapshot"]
    after = copy.deepcopy(snap)
    if change == "snapshot":
        after["queue"]["CreatedTimestamp"] = "recreated"
    snapshots = iter([snap, after])
    monkeypatch.setattr(runner, "snapshot", lambda *a: next(snapshots))
    monkeypatch.setattr(
        runner.base,
        "review",
        lambda *a: {"passed": True, "checks": [{}] * (99 if change == "review" else 100)},
    )
    with pytest.raises(ValueError):
        runner.collect(None, tmp_path / "artifact.json", tmp_path)


def test_private_receipt_and_template_drift(tmp_path):
    receipt = fixture_receipt()
    path = tmp_path / "r.json"
    path.write_text(json.dumps(receipt))
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private_receipt"):
        runner.check(None, path)
    with pytest.raises(ValueError, match="template_drift"):
        runner.validate_changes(receipt, [], {})


def test_policy_document_drift_rejected():
    cloud = Cloud()
    cloud.override["get_policy_version"] = {
        "PolicyVersion": {"Document": {"Version": "2012-10-17", "Statement": []}}
    }
    with pytest.raises(ValueError, match="policy_drift"):
        runner.snapshot(cloud, full())


def test_policy_in_use_rejected():
    cloud = Cloud()
    arn = retained_identifiers()["ProxyIngestBoundary"]
    cloud.override["get_policy"] = {
        "Policy": {"Arn": arn, "AttachmentCount": 1, "PermissionsBoundaryUsageCount": 0}
    }
    with pytest.raises(ValueError, match="identity_or_use"):
        runner.snapshot(cloud, full())


def test_failed_historical_template_drift_rejected():
    cloud = Cloud()
    cloud.old["Description"] = "unexpected change"
    with pytest.raises(ValueError, match="failed_stack_template_changed"):
        runner.snapshot(cloud, full())
