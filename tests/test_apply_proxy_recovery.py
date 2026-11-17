"""Full split-stack control-plane fakes. No AWS clients/network."""

import copy
import json

import pytest

from scripts import apply_proxy_recovery as runner
from tests.test_apply_inactive_proxy import ARTIFACT, Pages
from tests.test_apply_inactive_proxy import Cloud as OriginalCloud


class Cloud(OriginalCloud):
    def __init__(self):
        super().__init__()
        self.stack_id = f"arn:aws:cloudformation:us-east-1:{runner.ACCOUNT}:stack/{runner.STACK}/id"
        self.full = runner.base.build(ARTIFACT, runner.ROOT)
        self.old = copy.deepcopy(self.full)
        table = self.old["Resources"]["ProxyEventsTable"]["Properties"]
        table.pop("Name")
        table["TableInput"] = {"Name": "proxy_events", "TableType": "EXTERNAL_TABLE"}
        self.foreign_use = False
        self.queue_recreated = False
        self.log_bytes = 0

    def describe_stacks(self, **kwargs):
        if kwargs["StackName"] == runner.audit.FAILED_STACK:
            return {
                "Stacks": [
                    {
                        "StackName": "ConnectivityCopilotProxy",
                        "StackId": runner.audit.FAILED_STACK,
                        "StackStatus": "ROLLBACK_COMPLETE",
                    }
                ]
            }
        response = super().describe_stacks(**kwargs)
        response["Stacks"][0]["StackName"] = runner.STACK
        return response

    def get_template(self, **kwargs):
        if kwargs.get("StackName") == runner.audit.FAILED_STACK:
            return {"TemplateBody": self.old}
        return super().get_template(**kwargs)

    def get_policy(self, **kwargs):
        return {
            "Policy": {
                "Arn": kwargs["PolicyArn"],
                "PolicyId": kwargs["PolicyArn"],
                "DefaultVersionId": "v1",
                "AttachmentCount": 0,
                "PermissionsBoundaryUsageCount": (1 if self.state == "CREATE_COMPLETE" else 0)
                + (1 if self.foreign_use else 0),
            }
        }

    def get_policy_version(self, **kwargs):
        role = kwargs["PolicyArn"].split("proxy-")[1].removesuffix("-boundary")
        return {
            "PolicyVersion": {
                "Document": self.full["Resources"]["Proxy" + role.title() + "Boundary"]["Properties"][
                    "PolicyDocument"
                ]
            }
        }

    def get_queue_attributes(self, **kwargs):
        result = super().get_queue_attributes(**kwargs)
        if kwargs["QueueUrl"].endswith("-dlq"):
            attrs = result["Attributes"]
            attrs.pop("RedrivePolicy")
            attrs.update(
                QueueArn=f"arn:aws:sqs:{runner.REGION}:{runner.ACCOUNT}:connectivity-copilot-proxy-dlq",
                CreatedTimestamp="2" if self.queue_recreated else "1",
                LastModifiedTimestamp="1",
            )
        return result

    def list_objects_v2(self, **kwargs):
        result = super().list_objects_v2(**kwargs)
        result.update(KeyCount=len(result["Contents"]), IsTruncated=False)
        return result

    def get_integrations(self, **kwargs):
        return {"Items": []}

    def get_routes(self, **kwargs):
        return {"Items": []}

    def get_paginator(self, name):
        if name == "list_entities_for_policy":

            def role(kw):
                return kw["PolicyArn"].split("proxy-")[1].removesuffix("-boundary")

            return Pages(
                lambda **kw: [{"PolicyRoles": [{"RoleName": "connectivity-copilot-proxy-" + role(kw)}]}]
            )
        original = super().get_paginator(name)

        def pages(**kwargs):
            for page in original.paginate(**kwargs):
                if name == "list_stack_resources":
                    for item in page["StackResourceSummaries"]:
                        item["ResourceStatus"] = "CREATE_COMPLETE"
                if name == "describe_log_groups":
                    for item in page["logGroups"]:
                        item["storedBytes"] = self.log_bytes
                yield page

        return Pages(pages)


@pytest.fixture
def environment(monkeypatch, tmp_path):
    cloud = Cloud()

    def pin(root):
        return {"commit": "fixed", "tree_sha256": "fixed"}

    monkeypatch.setattr(runner, "source_pin", pin)
    monkeypatch.setattr(runner.audit, "source_pin", pin)
    monkeypatch.setattr(runner.base, "artifact", lambda *a, **k: copy.deepcopy(ARTIFACT))
    artifact = tmp_path / "artifact.json"
    artifact.write_text("{}")
    return cloud, artifact, tmp_path / "receipt.json"


def test_full_prepare_execute_composite_inert_readback(environment):
    cloud, artifact, path = environment
    prepared = runner.prepare(cloud, artifact, path)
    assert len(prepared["desired"]["Resources"]) == 21
    assert len(prepared["full"]["Resources"]) == 26
    assert len(prepared["review"]["checks"]) == 100
    assert not cloud.execute_calls
    result = runner.execute(cloud, path)
    assert result["status"] == "complete" and result["verified"]["inert"]
    assert len(cloud.create_calls) == len(cloud.execute_calls) == 1
    runner.execute(cloud, path)
    assert len(cloud.execute_calls) == 1


def test_lost_execute_ack_resumes_exact_receipt_without_reexecute(environment):
    cloud, artifact, path = environment
    runner.prepare(cloud, artifact, path)
    cloud.lost_ack = True
    with pytest.raises(TimeoutError):
        runner.execute(cloud, path)
    assert json.loads(path.read_text())["execution_intent"]
    result = runner.execute(cloud, path)
    assert result["status"] == "complete" and len(cloud.execute_calls) == 1


@pytest.mark.parametrize(
    "drift", ["source", "policy", "changes", "template", "queue", "external", "old_stack"]
)
def test_preexecute_drift_prevents_mutation(environment, monkeypatch, drift):
    cloud, artifact, path = environment
    runner.prepare(cloud, artifact, path)
    if drift == "source":
        monkeypatch.setattr(runner, "source_pin", lambda root: {"commit": "changed"})
    elif drift == "policy":
        receipt = json.loads(path.read_text())
        receipt["review"]["policy_hashes"] = {}
        runner.save(path, receipt)
    elif drift == "changes":
        cloud.extra_change = True
    elif drift == "template":
        cloud.desired["Description"] = "changed"
    elif drift == "queue":
        cloud.queue_recreated = True
    elif drift == "external":
        cloud.foreign_use = True
    else:
        cloud.old["Description"] = "changed"
    with pytest.raises(ValueError):
        runner.execute(cloud, path)
    assert not cloud.execute_calls


@pytest.mark.parametrize("failure", ["concurrency", "route", "metadata", "foreign_use", "log_bytes"])
def test_postcreate_fault_never_reports_success(environment, failure):
    cloud, artifact, path = environment
    runner.prepare(cloud, artifact, path)
    original = cloud.execute_change_set

    def execute(**kwargs):
        original(**kwargs)
        setattr(cloud, failure, {"snapshots": [{"snapshot-id": 1}]} if failure == "metadata" else 1)

    cloud.execute_change_set = execute
    with pytest.raises(ValueError):
        runner.execute(cloud, path)
    assert json.loads(path.read_text())["status"] == "executing"


def test_existing_receipt_never_overwritten(environment):
    cloud, artifact, path = environment
    path.write_text("ambiguous")
    with pytest.raises(FileExistsError):
        runner.prepare(cloud, artifact, path)
    assert path.read_text() == "ambiguous" and not cloud.create_calls


def test_prepare_unknown_change_on_second_page_rejected(environment):
    cloud, artifact, path = environment
    cloud.extra_change = True
    with pytest.raises(ValueError):
        runner.prepare(cloud, artifact, path)
    assert not cloud.execute_calls
