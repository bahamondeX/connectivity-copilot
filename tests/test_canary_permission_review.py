# ruff: noqa: F811
"""Review tests do not contact AWS or attest effective permissions/delivery."""

import json
from pathlib import Path

import pytest

from infra.canary_alerts import specification
from scripts.audit_canary_permissions import matrix, permits
from tests.test_canary_control import armed as armed
from tests.test_proxy_store import proxy as proxy


@pytest.mark.parametrize("kind", ["consumer", "watchdog"])
def test_candidate_boundary_matrix_and_missing_identity_gate(armed, kind):
    baseline = json.loads(Path("docs/CANARY_IAM_BASELINE_UNAPPROVED.json").read_text())["Policies"][0][
        "Policy"
    ]
    result = matrix(armed[0].pin, kind, baseline)
    assert result["boundary_checks_pass"]
    assert result["aws_effective_permissions_verified"] is False
    assert "shared_table_update" in result["missing_identity_allowances"]
    assert not any(r["candidate_intersection"] for r in result["cases"] if not r["expected"])


def test_unsupported_policy_features_fail_closed():
    for statement in [
        {"Effect": "Deny", "Action": "*", "Resource": "*"},
        {"Effect": "Allow", "NotAction": "iam:*", "Resource": "*"},
        {"Effect": "Allow", "Action": "*", "Resource": "*", "Condition": {"Unsupported": {"key": "value"}}},
    ]:
        assert not permits({"Statement": [statement]}, "s3:GetObject", "arn:aws:s3:::example/key")


def test_alert_spec_no_silent_activation_or_claimed_delivery(armed):
    config = specification(armed[0].pin, "arn:aws:sns:us-east-1:414135856271:approved-existing-topic")
    assert config["delivery_verified"] is False
    assert len(config["Alarms"]) == 3
    for alarm in config["Alarms"].values():
        assert alarm["ActionsEnabled"] is False
        assert alarm["Period"] == 60
    assert "DefaultValue" not in config["MetricFilter"]["MetricTransformations"][0]
    assert "external deadline" in config["required_live_evidence"][-1]


@pytest.mark.parametrize(
    "topic",
    [
        "https://example.com",
        "arn:aws:sns:us-west-2:414135856271:test",
        "arn:aws:sns:us-east-1:000000000000:test",
    ],
)
def test_wrong_alert_destination_fails_closed(armed, topic):
    with pytest.raises(ValueError):
        specification(armed[0].pin, topic)
