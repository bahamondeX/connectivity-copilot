"""Local durable-state/CAS and SDK fakes; never contact AWS."""

import base64
import copy
import uuid
from dataclasses import asdict, replace
from types import SimpleNamespace as NS

import pytest

from copilot.canary_control import (
    BoundedAthena,
    DynamoJournal,
    Ledger,
    Pin,
    PinnedControls,
    SourceBudget,
    sha,
    watchdog,
)
from copilot.proxy_queries import plans
from tests.test_proxy_consumer import accepted
from tests.test_proxy_store import EPOCH
from tests.test_proxy_store import proxy as proxy


def meta():
    return NS(config=NS(retries={"total_max_attempts": 1}))


class Memory:
    def __init__(self):
        self.value = None
        self.fail = False
        self.table = NS(meta=NS(client=NS(meta=meta())))

    def read(self, run):
        return copy.deepcopy(self.value)

    def cas(self, run, revision, state):
        if self.fail:
            raise RuntimeError("cas_failed")
        if (None if self.value is None else self.value[0]) != revision:
            raise RuntimeError("conflict")
        self.value = (0 if revision is None else revision + 1, copy.deepcopy(state))


class Athena:
    def __init__(self):
        self.meta = meta()
        self.queries = {}
        self.stops = []
        self.lose = False
        self.running = False
        self.cap = 100000000

    def get_work_group(self, **kwargs):
        return {
            "WorkGroup": {
                "State": "ENABLED",
                "Configuration": {
                    "EnforceWorkGroupConfiguration": True,
                    "EngineVersion": {"EffectiveEngineVersion": "Athena engine version 3"},
                    "BytesScannedCutoffPerQuery": self.cap,
                },
            }
        }

    def start_query_execution(self, **kwargs):
        token = kwargs["ClientRequestToken"]
        sql = kwargs["QueryString"]
        if token not in self.queries:
            self.queries[token] = (str(uuid.uuid4()), sql)
        q, old = self.queries[token]
        assert old == sql
        if self.lose:
            self.lose = False
            raise TimeoutError("ack lost")
        return {"QueryExecutionId": q}

    def stop_query_execution(self, **kwargs):
        self.stops.append(kwargs["QueryExecutionId"])

    def get_query_execution(self, **kwargs):
        return {
            "QueryExecution": {
                "Status": {
                    "State": "RUNNING"
                    if self.running
                    else "CANCELLED"
                    if kwargs["QueryExecutionId"] in self.stops
                    else "SUCCEEDED"
                }
            }
        }


class Controls:
    def __init__(self):
        self.quiet = False
        self.fail = False

    def quiesce(self, pin):
        if self.fail:
            raise RuntimeError("failed")
        self.quiet = True

    def verify(self, pin):
        return self.quiet


@pytest.fixture
def armed(proxy):  # noqa: F811
    source, prepared, job, analytics = accepted(proxy)
    rows = list(prepared.rows)
    run = str(uuid.uuid4())
    now = [EPOCH]
    pin = Pin(
        run,
        prepared.mapping.user_id,
        prepared.mapping.namespace_id,
        prepared.mapping.host_id,
        job,
        "connectivity-canary-" + run,
        asdict(prepared.mapping),
        sha(rows),
        EPOCH + 120,
        "a" * 64,
    )
    backend = Memory()
    ledger = Ledger(backend, pin, lambda: now[0])
    ledger.arm(rows)
    return ledger, rows, now, Athena(), Controls()


def first(ledger, rows):
    return plans(
        __import__("copilot.proxy_events", fromlist=["NamespaceMapping"]).NamespaceMapping(
            **ledger.pin.mapping
        ),
        rows,
    )[0]


def test_durable_one_claim_and_restart_preserves_budget(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    api = BoundedAthena(athena, ledger)
    p = first(ledger, rows)
    q = api.start(p, p.token(ledger.pin.job_id))
    fresh = Ledger(ledger.backend, ledger.pin, ledger.clock)
    with pytest.raises(PermissionError):
        fresh.claim()
    with pytest.raises(PermissionError):
        BoundedAthena(athena, fresh).start(p, p.token(ledger.pin.job_id))
    assert fresh.load()[1]["counts"]["start"] == 1
    ledger.drain()
    now[0] = EPOCH + 150
    assert watchdog(fresh, athena, controls)["restored"] and athena.stops == [q]


def test_lost_start_ack_reconciles_same_token_no_duplicate_query(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    athena.lose = True
    p = first(ledger, rows)
    with pytest.raises(TimeoutError):
        BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    now[0] = EPOCH + 150
    assert watchdog(ledger, athena, controls)["restored"]
    assert len(athena.queries) == len(athena.stops) == 1
    assert ledger.load()[1]["counts"]["restore_start"] == 1


def test_cas_failure_prevents_external_query(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    ledger.backend.fail = True
    p = first(ledger, rows)
    with pytest.raises(RuntimeError):
        BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    assert not athena.queries


def test_expired_run_and_foreign_pin_rejected(armed):
    ledger, rows, now, athena, controls = armed
    now[0] = EPOCH + 121
    with pytest.raises(PermissionError):
        ledger.claim()
    bad = replace(ledger.pin, job_id=str(uuid.uuid4()))
    with pytest.raises(PermissionError):
        Ledger(ledger.backend, bad, ledger.clock).load()


def test_watchdog_waits_for_execution_window_and_no_repeat_stop(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    p = first(ledger, rows)
    BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    ledger.drain()
    assert not watchdog(ledger, athena, controls)["restored"]
    now[0] = EPOCH + 150
    assert watchdog(ledger, athena, controls)["restored"]
    assert len(athena.stops) == 1


def test_crashed_watchdog_lease_fences_old_generation(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    p = first(ledger, rows)
    BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    now[0] = EPOCH + 150
    ledger.begin_watchdog()
    with pytest.raises(PermissionError):
        ledger.begin_watchdog()
    now[0] += 61
    state = ledger.begin_watchdog()
    assert state["watchdog_attempts"] == 2
    with pytest.raises(PermissionError):
        ledger.restore_reserve("stop", p.phase, 1)


@pytest.mark.parametrize("fault", ["controls", "query", "cost"])
def test_unknown_state_never_reports_restored(armed, fault):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    p = first(ledger, rows)
    if fault == "cost":
        athena.lose = True
    try:
        BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    except TimeoutError:
        pass
    now[0] = EPOCH + 150
    if fault == "controls":
        controls.fail = True
    if fault == "query":
        athena.running = True
    if fault == "cost":
        athena.cap = 100000001
    assert not watchdog(ledger, athena, controls)["restored"]


def test_retry_configuration_and_cost_guard(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    athena.meta.config.retries["total_max_attempts"] = 3
    with pytest.raises(ValueError):
        BoundedAthena(athena, ledger)
    athena.meta.config.retries["total_max_attempts"] = 1
    athena.cap = 100000001
    p = first(ledger, rows)
    with pytest.raises(PermissionError):
        BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    assert not athena.queries


def test_persistent_source_budget(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    for _ in range(60):
        ledger.reserve("source_ddb")
    with pytest.raises(RuntimeError):
        Ledger(ledger.backend, ledger.pin, ledger.clock).reserve("source_ddb")


def test_dynamo_cas_serialization_and_conditions(armed):
    ledger, rows, now, athena, controls = armed

    class Table:
        name = "connectivity-copilot-control"
        meta = NS(client=NS(meta=meta()))
        item = None

        def get_item(self, **kw):
            assert kw["ConsistentRead"]
            return {"Item": self.item} if self.item else {}

        def put_item(self, **kw):
            if self.item is None:
                assert kw["ConditionExpression"] == "attribute_not_exists(pk)"
            else:
                assert kw["ExpressionAttributeValues"][":expected"] == self.item["revision"]
            self.item = kw["Item"]

    backend = DynamoJournal(Table())
    fresh = Ledger(backend, ledger.pin, ledger.clock)
    fresh.arm(rows)
    fresh.claim()
    assert fresh.load()[1]["state"] == "RUNNING"


def test_pinned_controls_reject_foreign_marker_before_mutation(armed):
    ledger, rows, now, athena, controls = armed
    writes = []
    table = NS(
        name="connectivity-copilot-control",
        meta=NS(client=NS(meta=meta())),
        get_item=lambda **kw: {"Item": {"synthetic_canary": True, "canary_run_id": "foreign"}},
        update_item=lambda **kw: writes.append(kw),
    )
    client = NS(meta=meta())
    with pytest.raises(PermissionError):
        PinnedControls(table, client).quiesce(ledger.pin)
    assert not writes


def test_pinned_controls_exact_function_and_namespace_only(armed):
    ledger, rows, now, athena, controls = armed
    pin = ledger.pin
    writes = []
    state = {"enabled": True}
    job = {"namespace_id": pin.namespace_id, "user_id": pin.user_id, "dispatch_state": "proxy_pending"}
    item = {"synthetic_canary": True, "canary_run_id": pin.run_id, "mapping": pin.mapping}

    def update(**kw):
        writes.append(kw)
        if kw["Key"]["pk"].startswith("INGEST_NS#"):
            state["enabled"] = False
        else:
            job.pop("dispatch_state", None)
            job["canary_quiesced"] = True

    table = NS(
        name="connectivity-copilot-control",
        meta=NS(client=NS(meta=meta())),
        get_item=lambda **kw: {
            "Item": {**item, **state} if kw["Key"]["pk"].startswith("INGEST_NS#") else job
        },
        update_item=update,
    )
    fn = {
        "FunctionName": pin.function_name,
        "Role": "arn:aws:iam::414135856271:role/" + pin.function_name,
        "CodeSha256": base64.b64encode(bytes.fromhex(pin.code_sha256)).decode(),
        "MemorySize": 512,
        "Timeout": 120,
        "Environment": {"Variables": {"CANARY_PIN_SHA256": sha(asdict(pin))}},
    }
    client = NS(
        meta=meta(),
        get_function_configuration=lambda **kw: fn,
        put_function_concurrency=lambda **kw: writes.append(kw),
        get_function_concurrency=lambda **kw: {"ReservedConcurrentExecutions": 0},
    )
    control = PinnedControls(table, client)
    control.quiesce(pin)
    assert control.verify(pin)
    assert writes[1]["Key"]["pk"] == "INGEST_NS#" + pin.namespace_id
    assert writes[2]["Key"]["pk"] == "INGEST_JOB#" + pin.job_id
    assert writes[0] == {"FunctionName": pin.function_name, "ReservedConcurrentExecutions": 0}


def test_source_budget_installs_and_removes_hooks(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()

    class Events:
        def __init__(self):
            self.handlers = {}

        def register(self, event, handler, unique_id):
            self.handlers[unique_id] = handler

        def unregister(self, event, unique_id):
            self.handlers.pop(unique_id)

    def client():
        return NS(meta=NS(config=NS(retries={"total_max_attempts": 1}), events=Events()))

    db, s3 = client(), client()
    source = NS(store=NS(client=db), s3=s3)
    with SourceBudget(source, ledger):
        next(iter(db.meta.events.handlers.values()))()
        next(iter(s3.meta.events.handlers.values()))()
    assert ledger.load()[1]["counts"]["source_ddb"] == ledger.load()[1]["counts"]["source_s3"] == 1
    assert not db.meta.events.handlers and not s3.meta.events.handlers


def test_late_start_waits_out_full_function_window(armed):
    ledger, rows, now, athena, controls = armed
    now[0] = EPOCH + 119
    ledger.claim()
    ledger.drain()
    now[0] = EPOCH + 150
    assert not watchdog(ledger, athena, controls)["restored"]
    now[0] = EPOCH + 269
    assert watchdog(ledger, athena, controls)["restored"]


@pytest.mark.parametrize("pending", [False, True])
def test_candidate_adapter_runs_real_consumer_with_durable_gate(armed, proxy, monkeypatch, pending):  # noqa: F811
    from contextlib import nullcontext

    from copilot import canary_control as cc
    from copilot.canary_scope import CanaryTenantStore, PollingAthena
    from copilot.proxy_queries import QueryPlan
    from tests.test_proxy_consumer import FakeAthena

    ledger, rows, now, athena, controls = armed
    # Reuse the already-accepted fixture job behind the pinned run.
    source = proxy[0]
    source.store = CanaryTenantStore(source.store.db, ledger.pin)
    shared_before = [
        i for i in source.store.control.scan()["Items"] if i["pk"] == "SYSTEM" or i["pk"].startswith("USER#")
    ]
    mapping, _ = source.worker_context(ledger.pin.job_id)
    key = {"pk": "INGEST_NS#" + ledger.pin.namespace_id, "sk": "META"}
    namespace = source.store.control.get_item(Key=key)["Item"]
    namespace.update(canary_run_id=ledger.pin.run_id, synthetic_canary=True)
    source.store.control.put_item(Item=namespace)
    engine = FakeAthena(mapping, rows)
    approved = plans(mapping, rows)

    def start(**kw):
        p = next(p for p in approved if p.sql == kw["QueryString"])
        return {"QueryExecutionId": engine.start(QueryPlan(p.phase, p.sql), kw["ClientRequestToken"])}

    def results(**kw):
        values = engine.rows(kw["QueryExecutionId"])
        names = list(values[0])
        return {
            "ResultSet": {
                "Rows": [{"Data": [{"VarCharValue": name} for name in names]}]
                + [
                    {"Data": [{} if row[name] is None else {"VarCharValue": row[name]} for name in names]}
                    for row in values
                ]
            }
        }

    athena.start_query_execution = start
    checks = {}

    def status(**kw):
        q = kw["QueryExecutionId"]
        checks[q] = checks.get(q, 0) + 1
        value = "RUNNING" if pending and checks[q] < 3 else engine.status(q)
        return {"QueryExecution": {"Status": {"State": value}}}

    athena.get_query_execution = status
    athena.get_query_results = results
    athena.stop_query_execution = lambda **kw: engine.cancel(kw["QueryExecutionId"])
    # SDK hook accounting is tested independently; this store is a local fake.
    monkeypatch.setattr(cc, "SourceBudget", lambda *args: nullcontext())
    result = cc.run_pinned(
        {"run_id": ledger.pin.run_id},
        ledger,
        source,
        athena,
        analytics=PollingAthena(athena, ledger, lambda _: None),
    )
    assert result["status"] == "done" and ledger.load()[1]["counts"]["start"] == 3
    assert ledger.load()[1]["counts"]["evidence"] == 4
    assert ledger.load()[1]["counts"]["status"] == (9 if pending else 3)
    assert shared_before == [
        i for i in source.store.control.scan()["Items"] if i["pk"] == "SYSTEM" or i["pk"].startswith("USER#")
    ]
    assert (
        source.store.control.get_item(Key={"pk": "CANARY_BUDGET#" + ledger.pin.run_id, "sk": "META"})["Item"][
            "used_microusd"
        ]
        == 15000
    )
    assert ledger.load()[1]["state"] == "DRAINING"
    now[0] = EPOCH + 150
    assert watchdog(ledger, athena, controls)["restored"]
    assert len(engine.cancelled) == 3


def test_corrupt_durable_counters_fail_closed(armed):
    ledger, rows, now, athena, controls = armed
    ledger.backend.value[1]["counts"]["start"] = -1
    with pytest.raises(PermissionError, match="counters"):
        ledger.claim()


def test_new_pin_cannot_replace_existing_run(armed):
    ledger, rows, now, athena, controls = armed
    with pytest.raises(RuntimeError, match="conflict"):
        ledger.arm(rows)


def test_unknown_ack_does_not_authorize_changed_sql(armed):
    ledger, rows, now, athena, controls = armed
    ledger.claim()
    athena.lose = True
    p = first(ledger, rows)
    with pytest.raises(TimeoutError):
        BoundedAthena(athena, ledger).start(p, p.token(ledger.pin.job_id))
    ledger.backend.value[1]["intents"][p.phase]["sql"] = "SELECT 1"
    now[0] = EPOCH + 150
    with pytest.raises(PermissionError, match="plan_changed"):
        watchdog(ledger, athena, controls)
    assert len(athena.queries) == 1
