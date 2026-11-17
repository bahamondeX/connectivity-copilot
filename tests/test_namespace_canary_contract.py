import copy
import uuid
from dataclasses import replace

import pytest

from scripts.namespace_canary_contract import Gate, ScopeSource, rehearse
from tests.test_proxy_consumer import accepted
from tests.test_proxy_store import EPOCH
from tests.test_proxy_store import proxy as proxy


class Controls:
    def __init__(self):
        self.quiet = False
        self.calls = []

    def quiesce(self, ns, job):
        self.calls.append((ns, job))
        self.quiet = True

    def is_quiescent(self, ns, job):
        return self.quiet


def execute(backend, **kwargs):
    source, prepared, job_id, analytics = accepted(backend)
    controls = Controls()
    records = []
    result = rehearse(
        source,
        analytics,
        prepared.mapping,
        job_id,
        controls,
        lambda v: records.append(copy.deepcopy(v)),
        clock=lambda: EPOCH,
        **kwargs,
    )
    return result, analytics, controls, records


def test_real_consumer_one_namespace_three_queries(proxy):  # noqa: F811
    result, analytics, controls, records = execute(proxy)
    assert result["query_starts"] == 3 and result["evidence_writes"] == 4 and result["restored"]
    assert analytics.starts == ["conflicts", "merge", "evidence"]
    assert len(controls.calls) == 1 and records[-1]["uncertain_start"] is False
    assert len(records[-1]["restoration"]) == 3


def test_foreign_namespace_rejected_before_sql(proxy):  # noqa: F811
    source, prepared, job_id, analytics = accepted(proxy)
    other = replace(prepared.mapping, namespace_id=str(uuid.uuid4()))
    with pytest.raises(PermissionError):
        rehearse(source, analytics, other, job_id, Controls(), lambda v: None, clock=lambda: EPOCH)
    assert analytics.starts == []


def test_foreign_job_and_evidence_path_rejected(proxy):  # noqa: F811
    source, prepared, job_id, analytics = accepted(proxy)
    scoped = ScopeSource(source, prepared.mapping, job_id, list(prepared.rows))
    with pytest.raises(PermissionError):
        scoped.worker_context(str(uuid.uuid4()))
    with pytest.raises(PermissionError):
        scoped._put_immutable("proxy-evidence/foreign/x.json", {})


def test_lost_start_ack_never_claims_restoration(proxy):  # noqa: F811
    source, prepared, job_id, analytics = accepted(proxy)
    analytics.lose_start_once = True
    controls = Controls()
    with pytest.raises(RuntimeError, match="restoration_unverified"):
        rehearse(source, analytics, prepared.mapping, job_id, controls, lambda v: None, clock=lambda: EPOCH)
    assert len(analytics.starts) == 1 and controls.quiet


def test_pending_query_is_cancelled_but_not_claimed_done(proxy):  # noqa: F811
    source, prepared, job_id, analytics = accepted(proxy)
    analytics.running = True
    with pytest.raises(RuntimeError, match="incomplete"):
        rehearse(source, analytics, prepared.mapping, job_id, Controls(), lambda v: None, clock=lambda: EPOCH)
    assert len(analytics.cancelled) == 1


def test_sql_tampering_retry_and_foreign_queries_blocked(proxy):  # noqa: F811
    from copilot.proxy_queries import QueryPlan, plans

    source, prepared, job_id, analytics = accepted(proxy)
    gate = Gate(analytics, prepared.mapping, list(prepared.rows), job_id, lambda v: None)
    approved = plans(prepared.mapping, list(prepared.rows))[0]
    with pytest.raises(PermissionError):
        gate.start(QueryPlan(approved.phase, approved.sql + " "), approved.token(job_id))
    gate.start(approved, approved.token(job_id))
    with pytest.raises(PermissionError):
        gate.start(approved, approved.token(job_id))
    with pytest.raises(PermissionError):
        gate.status(str(uuid.uuid4()))


def test_control_restore_failure_never_reports_pass(proxy):  # noqa: F811
    source, prepared, job_id, analytics = accepted(proxy)
    control = Controls()
    control.is_quiescent = lambda ns, job: False
    with pytest.raises(RuntimeError, match="restoration_unverified"):
        rehearse(source, analytics, prepared.mapping, job_id, control, lambda v: None, clock=lambda: EPOCH)
    assert len(analytics.cancelled) == 3


def test_deadline_blocks_sql_before_call(proxy):  # noqa: F811
    from copilot.proxy_queries import plans

    source, prepared, job_id, analytics = accepted(proxy)
    ticks = iter([0, 121])
    gate = Gate(
        analytics,
        prepared.mapping,
        list(prepared.rows),
        job_id,
        lambda v: None,
        monotonic=lambda: next(ticks),
    )
    approved = plans(prepared.mapping, list(prepared.rows))[0]
    with pytest.raises(RuntimeError, match="budget"):
        gate.start(approved, approved.token(job_id))
    assert not analytics.starts


def test_restoration_attempts_cancel_even_if_journal_fails(proxy):  # noqa: F811
    from copilot.proxy_queries import plans

    source, prepared, job_id, analytics = accepted(proxy)
    gate = Gate(analytics, prepared.mapping, list(prepared.rows), job_id, lambda v: None)
    approved = plans(prepared.mapping, list(prepared.rows))[0]
    query_id = gate.start(approved, approved.token(job_id))

    def broken(value):
        raise OSError("disk failure")

    gate.persist = broken
    with pytest.raises(OSError):
        gate.restore_queries()
    assert analytics.cancelled == [query_id]


def test_result_count_and_status_call_limit(proxy):  # noqa: F811
    from copilot.proxy_queries import plans

    source, prepared, job_id, analytics = accepted(proxy)
    gate = Gate(analytics, prepared.mapping, list(prepared.rows), job_id, lambda v: None)
    approved = plans(prepared.mapping, list(prepared.rows))[0]
    query_id = gate.start(approved, approved.token(job_id))
    for _ in range(9):
        gate.status(query_id)
    with pytest.raises(RuntimeError, match="budget"):
        gate.status(query_id)
    analytics.rows = lambda q: [{}, {}]
    with pytest.raises(ValueError, match="result_bound"):
        gate.rows(query_id)
