"""Positive/negative candidate intersection; actual AWS receipt is separate."""

import ast
from pathlib import Path

import pytest

from scripts.audit_canary_permissions import permits
from scripts.simulate_canary_permissions import cases, policies, review_pin

PARAMS = [(kind, case) for kind in ["consumer", "watchdog"] for case in cases(review_pin(), kind)]


@pytest.mark.parametrize("kind,case", PARAMS, ids=[k + ":" + c["case"] for k, c in PARAMS])
def test_identity_plus_supplement_and_boundary(kind, case):
    identities, cap = policies(review_pin(), kind)
    args = (case["action"], case["resource"], case["context"])
    allowed = permits(cap, *args) and any(permits(doc, *args) for doc in identities)
    assert allowed == case["expected"]


def test_supplement_does_not_expand_outside_boundary():
    pin = review_pin()
    for kind in ["consumer", "watchdog"]:
        identities, cap = policies(pin, kind)
        for statement in identities[1]["Statement"]:
            actions = statement["Action"]
            assert not any(a.startswith("iam:") or "Delete" in a for a in actions)
        # Positive SDK policy alone must remain insufficient for these missing
        # transitive grants; this proves the supplement is actually exercised.
        resource = "arn:aws:glue:us-east-1:414135856271:table/connectivity_copilot/proxy_events"
        assert not permits(identities[0], "glue:UpdateTable", resource)
        assert permits(identities[1], "glue:UpdateTable", resource)


def test_simulation_script_contains_only_read_only_aws_calls():
    tree = ast.parse(Path("scripts/simulate_canary_permissions.py").read_text())
    actual = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in {"iam", "analyzer"}
    }
    assert actual == {"validate_policy", "simulate_custom_policy"}
