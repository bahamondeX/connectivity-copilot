# ruff: noqa: F811
"""Local guards only; not an AWS IAM simulator or live isolation test."""

from types import SimpleNamespace as NS

import pytest

from copilot.canary_scope import CanaryTenantStore, PollingAthena
from infra.canary_boundary import boundary
from tests.test_canary_control import armed as armed
from tests.test_canary_control import first
from tests.test_proxy_store import proxy as proxy


def test_poll_pending_to_success_with_three_read_ceiling(armed):
    ledger, rows, now, client, _ = armed
    ledger.claim()
    plan = first(ledger, rows)
    sleeps = []
    analytics = PollingAthena(client, ledger, sleeps.append)
    q = analytics.start(plan, plan.token(ledger.pin.job_id))
    states = iter(["QUEUED", "RUNNING", "SUCCEEDED"])
    client.get_query_execution = lambda **kw: {"QueryExecution": {"Status": {"State": next(states)}}}
    assert analytics.status(q) == "SUCCEEDED"
    assert sleeps == [8, 8]
    assert ledger.load()[1]["counts"]["status"] == 3
    assert ledger.load()[1]["counts"]["start"] == 1


def test_slow_query_stays_pending_without_resubmit(armed):
    ledger, rows, now, client, _ = armed
    ledger.claim()
    plan = first(ledger, rows)
    client.running = True
    analytics = PollingAthena(client, ledger, lambda _: None)
    q = analytics.start(plan, plan.token(ledger.pin.job_id))
    assert analytics.status(q) == "RUNNING"
    assert ledger.load()[1]["counts"]["status"] == 3
    assert len(client.queries) == 1


def test_poll_rechecks_deadline_after_sleep(armed):
    ledger, rows, now, client, _ = armed
    ledger.claim()
    plan = first(ledger, rows)
    client.running = True

    def late(_):
        now[0] = ledger.pin.expires

    analytics = PollingAthena(client, ledger, late)
    q = analytics.start(plan, plan.token(ledger.pin.job_id))
    with pytest.raises(PermissionError, match="expired"):
        analytics.status(q)
    assert ledger.load()[1]["counts"]["status"] == 1


def test_dedicated_budget_never_targets_shared_system_or_user(armed, proxy):
    ledger = armed[0]
    store = CanaryTenantStore(proxy[0].store.db, ledger.pin)
    principal = NS(user_id=ledger.pin.user_id)
    writes = store.budget_updates(principal, 5000, ledger.clock())
    assert writes[0]["Update"]["Key"] == {"pk": "CANARY_BUDGET#" + ledger.pin.run_id, "sk": "META"}
    for _ in range(3):
        store.transact(TransactItems=store.budget_updates(principal, 5000, ledger.clock()))
    with pytest.raises(store.client.exceptions.TransactionCanceledException):
        store.transact(TransactItems=store.budget_updates(principal, 5000, ledger.clock()))
    with pytest.raises(PermissionError):
        store.budget_updates(NS(user_id="foreign"), 5000, ledger.clock())
    with pytest.raises(PermissionError):
        store.budget_updates(principal, 1, ledger.clock())


@pytest.mark.parametrize("kind", ["consumer", "watchdog"])
def test_boundary_exact_write_keys_and_no_destructive_or_model_actions(armed, kind):
    pin = armed[0].pin
    statements = boundary(pin, kind)["Statement"]
    actions = {a for s in statements for a in s["Action"]}
    assert not any("Delete" in a or a.startswith(("iam:", "bedrock:", "sqs:")) for a in actions)
    for s in statements:
        if "dynamodb:UpdateItem" in s["Action"] or "dynamodb:PutItem" in s["Action"]:
            values = s["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
            assert "SYSTEM" not in values and not any(v.startswith("USER#") for v in values)
            assert s["Condition"]["Null"]["dynamodb:LeadingKeys"] == "false"
    lambda_statements = [s for s in statements if any(a.startswith("lambda:") for a in s["Action"])]
    if kind == "consumer":
        assert not lambda_statements
    else:
        assert len(lambda_statements) == 1
        assert lambda_statements[0]["Resource"].endswith(":function:" + pin.function_name)
    # Explicitly acknowledge the non-isolated SQL catalog surface.
    assert "glue:UpdateTable" in actions
