import copy
import json
from pathlib import Path

import pytest

from scripts.plan_proxy_recovery import plan as raw_plan
from scripts.plan_proxy_recovery import retained_identifiers


def plan(*args, **kwargs):
    return raw_plan(
        *args,
        **kwargs,
        absent_logs={"Proxy" + role + "Log" for role in ["Ingest", "Dispatcher", "Consumer", "Purge"]},
    )


def inputs():
    template = json.loads(Path("infra/proxy/inactive.template.json").read_text())
    inventory = {
        k: {"physical_id": v, "properties_match": True, "unused": True, "empty": True}
        for k, v in retained_identifiers().items()
    }
    return template, inventory


def test_only_missing_resources_no_mutation_or_external_recreation():
    template, inventory = inputs()
    original = copy.deepcopy(template)
    result = plan(template, inventory, stack_status="ROLLBACK_COMPLETE")
    resources = result["template"]["Resources"]
    assert len(resources) == 21
    assert set(resources).isdisjoint(inventory)
    assert template == original
    assert result["review_only"]
    assert (
        resources["ProxyIngestRole"]["Properties"]["PermissionsBoundary"]
        == inventory["ProxyIngestBoundary"]["physical_id"]
    )
    assert resources["ProxyIngestFunction"]["DependsOn"] == ["ProxyIngestLog"]
    assert isinstance(resources["ProxyJobsQueue"]["Properties"]["RedrivePolicy"]["deadLetterTargetArn"], str)
    for key in inventory:
        assert '"Ref": "' + key + '"' not in json.dumps(resources)
        assert '"Fn::GetAtt": ["' + key + '"' not in json.dumps(resources)


@pytest.mark.parametrize(
    "field,value", [("properties_match", False), ("unused", False), ("physical_id", "foreign")]
)
def test_policy_drift_use_and_wrong_identity_rejected(field, value):
    template, inventory = inputs()
    inventory["ProxyIngestBoundary"][field] = value
    with pytest.raises(ValueError):
        plan(template, inventory, stack_status="ROLLBACK_COMPLETE")


@pytest.mark.parametrize("status", ["CREATE_FAILED", "ROLLBACK_IN_PROGRESS", "UPDATE_COMPLETE"])
def test_unknown_state_rejected(status):
    with pytest.raises(ValueError):
        plan(*inputs(), stack_status=status)


def test_inventory_omissions_rejected():
    template, inventory = inputs()
    inventory.pop("ProxyDeadLetterQueue")
    with pytest.raises(ValueError):
        plan(template, inventory, stack_status="ROLLBACK_COMPLETE")


@pytest.mark.parametrize(
    "resource,property,value",
    [
        ("ProxyIngestFunction", "ReservedConcurrentExecutions", 1),
        ("ProxyConsumerMapping", "Enabled", True),
        ("ProxyPurgeSchedule", "State", "ENABLED"),
    ],
)
def test_activation_rejected(resource, property, value):
    template, inventory = inputs()
    template["Resources"][resource]["Properties"][property] = value
    with pytest.raises(ValueError):
        plan(template, inventory, stack_status="ROLLBACK_COMPLETE")


def test_old_glue_shape_rejected():
    template, inventory = inputs()
    template["Resources"]["ProxyEventsTable"]["Properties"]["TableInput"] = {"Name": "proxy_events"}
    with pytest.raises(ValueError):
        plan(template, inventory, stack_status="ROLLBACK_COMPLETE")


def test_requires_exact_live_log_absence():
    with pytest.raises(ValueError, match="physical_log_absence"):
        raw_plan(*inputs(), stack_status="ROLLBACK_COMPLETE", absent_logs=set())
