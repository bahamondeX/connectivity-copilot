"""Local completeness guards; deployed readback evidence is kept separately."""

import ast
from pathlib import Path

import pytest

from scripts.read_canary_readiness import inactive


def complete():
    return {
        "stack": {"status": "CREATE_COMPLETE"},
        "resources": [None] * 21,
        "functions": [{"concurrency": 0} for _ in range(4)],
        "schedules": [{"state": "DISABLED"} for _ in range(2)],
        "event_mappings": [{"state": "Disabled"}],
    }


def test_only_exact_complete_inactive_inventory_is_green():
    assert inactive(complete())
    facts = complete()
    facts["functions"][0]["concurrency"] = 1
    assert not inactive(facts)
    facts = complete()
    facts["schedules"][0]["state"] = "ENABLED"
    assert not inactive(facts)


@pytest.mark.parametrize("key", ["resources", "functions", "schedules", "event_mappings"])
def test_missing_inventory_never_vacuously_green(key):
    facts = complete()
    facts[key] = []
    assert not inactive(facts)


def test_readiness_script_has_no_cloud_mutation_calls():
    tree = ast.parse(Path("scripts/read_canary_readiness.py").read_text())
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not any(
        name.startswith(("put_", "create_", "delete_", "update_", "attach_", "publish", "invoke"))
        for name in calls
    )
