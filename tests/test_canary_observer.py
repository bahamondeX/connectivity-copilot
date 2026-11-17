import copy
import json
from dataclasses import asdict
from types import SimpleNamespace as NS

import pytest
from canary_observer import inspect

from copilot.canary_control import sha
from scripts.simulate_canary_permissions import review_pin


@pytest.fixture
def fixture():
    p = review_pin()
    items = {
        "INGEST_NS#" + p.namespace_id: {
            "enabled": False,
            "synthetic_canary": True,
            "canary_run_id": p.run_id,
            "mapping": p.mapping,
        },
        "INGEST_JOB#" + p.job_id: {"namespace_id": p.namespace_id, "user_id": p.user_id},
        "CANARY_RUN#" + p.run_id: {
            "payload": json.dumps(
                {
                    "pin": asdict(p),
                    "pin_hash": sha(asdict(p)),
                    "state": "UNRESOLVED",
                    "counts": {"start": 1},
                    "intents": {"conflicts": {"query_id": "00000000-0000-4000-8000-000000000099"}},
                }
            )
        },
    }
    table = NS(get_item=lambda **kw: {"Item": items[kw["Key"]["pk"]]})
    lam = NS(get_function_concurrency=lambda **kw: {"ReservedConcurrentExecutions": 0})
    athena = NS(
        get_query_execution=lambda **kw: {
            "QueryExecution": {"WorkGroup": "connectivity-copilot", "Status": {"State": "SUCCEEDED"}}
        }
    )
    sqs = NS(get_queue_attributes=lambda **kw: {"Attributes": {k: "0" for k in kw["AttributeNames"]}})
    return p, items, table, lam, athena, sqs


def run(f):
    p, _, table, lam, athena, sqs = f
    return inspect(p, table, lam, athena, sqs, clock=lambda: p.expires + 360)


def test_uses_actual_controls_not_ledger_status(fixture):
    assert run(fixture)["status"] == "QUIESCENT"
    fixture[3].get_function_concurrency = lambda **kw: {"ReservedConcurrentExecutions": 1}
    assert "consumer_still_admitted" in run(fixture)["issues"]


@pytest.mark.parametrize(
    "field,value", [("enabled", True), ("synthetic_canary", False), ("canary_run_id", "foreign")]
)
def test_namespace_mismatch_is_incident(fixture, field, value):
    fixture[1]["INGEST_NS#" + fixture[0].namespace_id][field] = value
    assert run(fixture)["status"] == "INCIDENT"


def test_dispatchable_job_and_live_query_are_incident(fixture):
    fixture[1]["INGEST_JOB#" + fixture[0].job_id]["dispatch_state"] = "pending"
    fixture[4].get_query_execution = lambda **kw: {
        "QueryExecution": {"WorkGroup": "connectivity-copilot", "Status": {"State": "RUNNING"}}
    }
    issues = run(fixture)["issues"]
    assert "job_not_verified_quiescent" in issues
    assert "query_not_verified_terminal" in issues


@pytest.mark.parametrize(
    "change", ["missing_id", "missing_intents", "pin_changed", "count_mismatch", "unknown_phase"]
)
def test_corrupt_or_incomplete_discovery_never_success(fixture, change):
    row = fixture[1]["CANARY_RUN#" + fixture[0].run_id]
    state = json.loads(row["payload"])
    if change == "missing_id":
        state["intents"]["conflicts"]["query_id"] = None
    elif change == "missing_intents":
        del state["intents"]
    elif change == "pin_changed":
        state["pin_hash"] = "bad"
    elif change == "count_mismatch":
        state["counts"]["start"] = 2
    else:
        state["intents"] = {"foreign": copy.deepcopy(state["intents"]["conflicts"])}
    row["payload"] = json.dumps(state)
    assert run(fixture)["status"] == "INCIDENT"


def test_read_failure_and_queue_messages_are_incidents(fixture):
    def fail(**kw):
        raise RuntimeError("unavailable")

    fixture[3].get_function_concurrency = fail
    fixture[5].get_queue_attributes = lambda **kw: {"Attributes": {k: "1" for k in kw["AttributeNames"]}}
    issues = run(fixture)["issues"]
    assert "concurrency_unreadable" in issues
    assert "failure_queue_not_empty_or_unknown" in issues


def test_early_observer_rejected(fixture):
    p, _, table, lam, athena, sqs = fixture
    with pytest.raises(ValueError, match="deadline"):
        inspect(p, table, lam, athena, sqs, clock=lambda: p.expires)
