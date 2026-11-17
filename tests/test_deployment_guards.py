import importlib.util
import json
from pathlib import Path

import pytest


def load_deploy():
    spec = importlib.util.spec_from_file_location("deploy_script", Path("scripts/deploy.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "action,replacement", [("Remove", "False"), ("Modify", "True"), ("Modify", "Conditional")]
)
def test_deployment_refuses_removal_or_possible_replacement(action, replacement):
    with pytest.raises(RuntimeError):
        load_deploy().reject_unsafe_changes(
            [{"ResourceChange": {"Action": action, "Replacement": replacement}}]
        )


def test_tools_have_no_data_write_or_list_permission():
    policies = json.loads(Path("infra/cdk/policy-tool.json").read_text())
    statements = policies[0]["PolicyDocument"]["Statement"]
    actions = {a for s in statements for a in s["Action"]}
    assert actions == {"logs:CreateLogStream", "logs:PutLogEvents", "s3:GetObject"}
    resources = [r for s in statements if s["Action"] == ["s3:GetObject"] for r in s["Resource"]]
    assert all("/evidence/" in r for r in resources)


def test_collector_cannot_delete_raw_or_evidence_or_read_deployment_artifacts():
    policies = json.loads(Path("infra/cdk/policy-collector.json").read_text())
    for statement in policies[0]["PolicyDocument"]["Statement"]:
        resources = statement["Resource"]
        resources = [resources] if isinstance(resources, str) else resources
        if "s3:DeleteObject" in statement["Action"]:
            assert all(r.endswith("/warehouse/measurements/*") for r in resources)
        assert all("/artifacts/" not in r for r in resources)


def test_reenable_old_rate_schedule_omits_past_start_but_keeps_cadence():
    from datetime import datetime, timezone
    from unittest.mock import Mock

    client = Mock()
    client.get_schedule.side_effect = [
        {
            "Name": name,
            "GroupName": "connectivity-copilot",
            "State": "DISABLED",
            "ScheduleExpression": "rate(5 minutes)",
            "StartDate": datetime(2020, 1, 1, tzinfo=timezone.utc),
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {"Arn": "project-lambda"},
        }
        for name in ["connectivity-probes", "connectivity-analysis"]
    ]
    load_deploy().schedules(
        client, "restore", {"connectivity-probes": "ENABLED", "connectivity-analysis": "ENABLED"}
    )
    for call in client.update_schedule.call_args_list:
        assert "StartDate" not in call.kwargs
        assert call.kwargs["State"] == "ENABLED"
        assert call.kwargs["ScheduleExpression"] == "rate(5 minutes)"


def test_future_schedule_start_is_preserved():
    from datetime import datetime, timezone
    from unittest.mock import Mock

    client = Mock()
    future = datetime(2099, 1, 1, tzinfo=timezone.utc)
    client.get_schedule.side_effect = [
        {
            "Name": name,
            "GroupName": "connectivity-copilot",
            "State": "DISABLED",
            "ScheduleExpression": "rate(5 minutes)",
            "StartDate": future,
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {"Arn": "project-lambda"},
        }
        for name in ["connectivity-probes", "connectivity-analysis"]
    ]
    load_deploy().schedules(client, "ENABLED")
    assert all(call.kwargs["StartDate"] == future for call in client.update_schedule.call_args_list)


def test_only_stateless_cdk_telemetry_marker_can_be_removed():
    load_deploy().reject_unsafe_changes(
        [{"ResourceChange": {"Action": "Remove", "ResourceType": "AWS::CDK::Metadata"}}]
    )
    with pytest.raises(RuntimeError):
        load_deploy().reject_unsafe_changes(
            [{"ResourceChange": {"Action": "Remove", "ResourceType": "AWS::S3::Bucket"}}]
        )
