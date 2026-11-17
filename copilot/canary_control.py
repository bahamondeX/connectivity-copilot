"""Candidate canary control plane. Inject clients; never creates clients on import.

One durable record pins all identities and request tokens. No deployment/provisioning
or public handler is included. Cloud adapters require explicit future authorization.
"""

import copy
import hashlib
import json
from dataclasses import asdict, dataclass

from .proxy_events import NamespaceMapping, canonical_uuid
from .proxy_queries import plans

LIMITS = {
    "start": 3,
    "status": 9,
    "rows": 2,
    "evidence": 4,
    "restore_start": 3,
    "stop": 3,
    "restore_status": 9,
    "source_ddb": 60,
    "source_s3": 10,
}
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Pin:
    run_id: str
    user_id: str
    namespace_id: str
    host_id: str
    job_id: str
    function_name: str
    mapping: dict
    row_hash: str
    expires: int
    code_sha256: str

    def validate(self):
        for value in (self.run_id, self.user_id, self.namespace_id, self.host_id, self.job_id):
            canonical_uuid(value)
        if self.function_name != "connectivity-canary-" + self.run_id:
            raise ValueError("dedicated_function_name_required")
        mapping = NamespaceMapping(**self.mapping)
        if (mapping.user_id, mapping.namespace_id, mapping.host_id) != (
            self.user_id,
            self.namespace_id,
            self.host_id,
        ):
            raise ValueError("pin_identity_mismatch")
        if type(self.expires) is not int or len(self.row_hash) != 64 or len(self.code_sha256) != 64:
            raise ValueError("invalid_pin")


class DynamoJournal:
    """Conditional single-item CAS; clients must disable implicit SDK retries."""

    def __init__(self, table):
        self.table = table
        if table.name != "connectivity-copilot-control":
            raise ValueError("unexpected_control_table")
        if table.meta.client.meta.config.retries.get("total_max_attempts") != 1:
            raise ValueError("sdk_retries_must_be_disabled")

    def key(self, run_id):
        return {"pk": "CANARY_RUN#" + canonical_uuid(run_id), "sk": "META"}

    def read(self, run_id):
        item = self.table.get_item(Key=self.key(run_id), ConsistentRead=True).get("Item")
        if not item:
            return None
        state = json.loads(item["payload"])
        return int(item["revision"]), state

    def cas(self, run_id, revision, state):
        payload = json.dumps(state, sort_keys=True, separators=(",", ":"))
        if len(payload.encode()) > 200000:
            raise ValueError("journal_size_bound")
        kwargs = {
            "Item": {
                **self.key(run_id),
                "revision": 0 if revision is None else revision + 1,
                "payload": payload,
            },
            "ConditionExpression": "attribute_not_exists(pk)" if revision is None else "#r=:expected",
        }
        if revision is not None:
            kwargs.update(
                ExpressionAttributeNames={"#r": "revision"}, ExpressionAttributeValues={":expected": revision}
            )
        self.table.put_item(**kwargs)  # Lost ACK aborts caller; never blindly repeat effects.


class Ledger:
    def __init__(self, backend, pin, clock):
        pin.validate()
        self.backend, self.pin, self.clock = backend, pin, clock

    def load(self):
        found = self.backend.read(self.pin.run_id)
        if found is None:
            raise ValueError("run_not_armed")
        revision, state = found
        if state.get("pin") != asdict(self.pin) or state.get("pin_hash") != sha(asdict(self.pin)):
            raise PermissionError("durable_pin_changed")
        counts = state.get("counts", {})
        if set(counts) != set(LIMITS) or any(
            type(counts[k]) is not int or not 0 <= counts[k] <= LIMITS[k] for k in LIMITS
        ):
            raise PermissionError("invalid_durable_counters")
        approved = state.get("approved", {})
        if set(approved) != {"conflicts", "merge", "evidence"} or not set(state.get("intents", {})) <= set(
            approved
        ):
            raise PermissionError("invalid_durable_query_set")
        for phase, value in state["intents"].items():
            if {"sql": value.get("sql"), "token": value.get("token")} != approved[phase]:
                raise PermissionError("durable_query_plan_changed")
        return revision, state

    def change(self, fn):
        revision, state = self.load()
        state = copy.deepcopy(state)
        fn(state)
        self.backend.cas(self.pin.run_id, revision, state)
        return state

    def arm(self, rows):
        if (
            not 0 < self.pin.expires - self.clock() <= 120
            or sha(rows) != self.pin.row_hash
            or len(rows) != 1
            or len(json.dumps(rows).encode()) > 4096
        ):
            raise ValueError("one_small_fresh_event_required")
        approved = {
            p.phase: {"sql": p.sql, "token": p.token(self.pin.job_id)}
            for p in plans(NamespaceMapping(**self.pin.mapping), rows)
        }
        if any(len(v["sql"].encode()) > 32768 for v in approved.values()):
            raise ValueError("canary_sql_size_bound")
        self.backend.cas(
            self.pin.run_id,
            None,
            {
                "pin": asdict(self.pin),
                "pin_hash": sha(asdict(self.pin)),
                "state": "ARMED",
                "counts": dict.fromkeys(LIMITS, 0),
                "approved": approved,
                "intents": {},
                "watchdog_attempts": 0,
            },
        )

    def claim(self):
        def mutate(s):
            if s["state"] != "ARMED" or self.clock() >= self.pin.expires:
                raise PermissionError("run_already_claimed_or_expired")
            s["state"] = "RUNNING"
            s["started_at"] = self.clock()

        self.change(mutate)

    def reserve(self, operation, *, phase=None, sql=None, token=None):
        def mutate(s):
            if s["state"] != "RUNNING" or self.clock() >= self.pin.expires:
                raise PermissionError("run_closed_or_expired")
            if (
                operation not in {"start", "status", "rows", "evidence", "source_ddb", "source_s3"}
                or s["counts"][operation] >= LIMITS[operation]
            ):
                raise RuntimeError("durable_budget_exhausted")
            if operation == "start":
                if s["approved"].get(phase) != {"sql": sql, "token": token} or phase in s["intents"]:
                    raise PermissionError("sql_token_retry_not_approved")
                s["intents"][phase] = {"sql": sql, "token": token, "query_id": None}
            s["counts"][operation] += 1

        self.change(mutate)

    def acknowledge(self, phase, query_id):
        canonical_uuid(query_id)

        def mutate(s):
            if s["state"] != "RUNNING" or phase not in s["intents"] or s["intents"][phase]["query_id"]:
                raise PermissionError("acknowledgement_conflict")
            s["intents"][phase]["query_id"] = query_id

        self.change(mutate)

    def drain(self):
        def mutate(s):
            if s["state"] == "RUNNING":
                s["state"] = "DRAINING"

        self.change(mutate)

    def begin_watchdog(self):
        def mutate(s):
            if s["state"] == "RUNNING" and self.clock() < self.pin.expires:
                raise PermissionError("run_still_within_window")
            if (
                s["state"] not in {"ARMED", "RUNNING", "DRAINING", "UNRESOLVED", "WATCHDOG"}
                or s["watchdog_attempts"] >= 2
            ):
                raise PermissionError("watchdog_not_claimable")
            if s["state"] == "ARMED" and self.clock() < self.pin.expires:
                raise PermissionError("run_not_expired")
            if s["state"] == "WATCHDOG" and self.clock() < s.get("watchdog_until", 0):
                raise PermissionError("watchdog_lease_active")
            s["state"] = "WATCHDOG"
            s["watchdog_attempts"] += 1
            s["watchdog_until"] = self.clock() + 60

        return self.change(mutate)

    def restore_reserve(self, operation, phase, generation):
        def mutate(s):
            if (
                s["state"] != "WATCHDOG"
                or s["watchdog_attempts"] != generation
                or operation not in {"restore_start", "stop", "restore_status"}
                or phase not in s["intents"]
                or s["counts"][operation] >= LIMITS[operation]
            ):
                raise PermissionError("restoration_budget_exhausted")
            # Each reconciliation/stop is issued at most once per intent.
            flag = operation + "_attempted"
            if operation != "restore_status" and s["intents"][phase].get(flag):
                raise PermissionError("restoration_not_replayed")
            s["counts"][operation] += 1
            s["intents"][phase][flag] = True

        self.change(mutate)


def check_workgroup(client):
    value = client.get_work_group(WorkGroup="connectivity-copilot")["WorkGroup"]
    config = value.get("Configuration", {})
    if (
        value.get("State") != "ENABLED"
        or config.get("EnforceWorkGroupConfiguration") is not True
        or config.get("EngineVersion", {}).get("EffectiveEngineVersion") != "Athena engine version 3"
        or type(config.get("BytesScannedCutoffPerQuery")) is not int
        or not 1 <= config["BytesScannedCutoffPerQuery"] <= 100000000
    ):
        raise PermissionError("athena_cost_or_engine_guard_changed")


class BoundedAthena:
    def __init__(self, client, ledger):
        if client.meta.config.retries.get("total_max_attempts") != 1:
            raise ValueError("sdk_retries_must_be_disabled")
        self.client, self.ledger = client, ledger

    def start(self, plan, token):
        self.ledger.reserve("start", phase=plan.phase, sql=plan.sql, token=token)
        check_workgroup(self.client)
        result = self.client.start_query_execution(
            QueryString=plan.sql, WorkGroup="connectivity-copilot", ClientRequestToken=token
        )
        query_id = canonical_uuid(result["QueryExecutionId"])
        self.ledger.acknowledge(plan.phase, query_id)
        return query_id

    def known(self, query_id):
        _, s = self.ledger.load()
        if query_id not in {v["query_id"] for v in s["intents"].values()}:
            raise PermissionError("foreign_query_id")

    def status(self, query_id):
        self.known(query_id)
        self.ledger.reserve("status")
        return self.client.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]["Status"]["State"]

    def rows(self, query_id):
        self.known(query_id)
        self.ledger.reserve("rows")
        result = self.client.get_query_results(QueryExecutionId=query_id, MaxResults=3)
        if result.get("NextToken"):
            raise ValueError("unexpected_result_pagination")
        rows = result["ResultSet"]["Rows"]
        if not 1 <= len(rows) <= 2 or len(json.dumps(rows).encode()) > 16384:
            raise ValueError("result_size_bound")
        names = [v["VarCharValue"] for v in rows[0]["Data"]]
        if len(set(names)) != len(names):
            raise ValueError("duplicate_result_column")
        return [
            {k: v.get("VarCharValue") for k, v in zip(names, row["Data"], strict=True)} for row in rows[1:]
        ]

    def retryable(self, query_id):
        self.known(query_id)
        return False

    def cancel(self, query_id):
        self.known(query_id)
        raise RuntimeError("independent_watchdog_required")


def watchdog(ledger, athena, controls):
    """Injected controller must be separately scheduled; never schedules itself."""
    if athena.meta.config.retries.get("total_max_attempts") != 1:
        raise ValueError("sdk_retries_must_be_disabled")
    state = ledger.begin_watchdog()
    quiet = False
    failures = []
    try:
        controls.quiesce(ledger.pin)
        quiet = controls.verify(ledger.pin) is True
    except Exception:
        failures.append("quiesce_unverified")
    terminal = True
    for phase, intent in state["intents"].items():
        query_id = intent["query_id"]
        try:
            if query_id is None:
                # Exact durable token+SQL only. May create the originally reserved query
                # if first request never arrived; never adds a fourth unique token.
                if state["approved"][phase] != {"sql": intent["sql"], "token": intent["token"]}:
                    raise PermissionError("reconciliation_plan_drift")
                ledger.restore_reserve("restore_start", phase, state["watchdog_attempts"])
                check_workgroup(athena)
                query_id = canonical_uuid(
                    athena.start_query_execution(
                        QueryString=intent["sql"],
                        WorkGroup="connectivity-copilot",
                        ClientRequestToken=intent["token"],
                    )["QueryExecutionId"]
                )

                def record(s):
                    if s["state"] != "WATCHDOG" or s["watchdog_attempts"] != state["watchdog_attempts"]:
                        raise PermissionError("lost_watchdog_claim")
                    s["intents"][phase]["query_id"] = query_id

                ledger.change(record)
            if not intent.get("stop_attempted"):
                ledger.restore_reserve("stop", phase, state["watchdog_attempts"])
                athena.stop_query_execution(QueryExecutionId=query_id)
            ledger.restore_reserve("restore_status", phase, state["watchdog_attempts"])
            status = athena.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]["Status"][
                "State"
            ]
            terminal &= status in TERMINAL
        except Exception:
            terminal = False
            failures.append("query_unresolved:" + phase)
    # Wait out the function's hard execution window plus SDK grace. Concurrency0
    # alone does not terminate already-running work.
    restored = (
        quiet
        and terminal
        and ledger.clock() >= max(ledger.pin.expires, state.get("started_at", ledger.pin.expires) + 120) + 30
    )

    def finish(s):
        if s["state"] != "WATCHDOG" or s["watchdog_attempts"] != state["watchdog_attempts"]:
            raise PermissionError("lost_watchdog_claim")
        s["state"] = "RESTORED" if restored else "UNRESOLVED"
        s["failures"] = failures

    ledger.change(finish)
    return {"restored": restored, "status": "RESTORED" if restored else "UNRESOLVED", "failures": failures}


class PinnedControls:
    """Candidate watchdog mutator, only exact synthetic namespace/function pins."""

    def __init__(self, table, lambda_client):
        self.table, self.lambda_client = table, lambda_client
        if table.name != "connectivity-copilot-control":
            raise ValueError("unexpected_control_table")
        for client in (table.meta.client, lambda_client):
            if client.meta.config.retries.get("total_max_attempts") != 1:
                raise ValueError("sdk_retries_must_be_disabled")

    def inspect(self, pin):
        import base64

        pin.validate()
        item = self.table.get_item(
            Key={"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"}, ConsistentRead=True
        ).get("Item", {})
        if (
            item.get("canary_run_id") != pin.run_id
            or item.get("synthetic_canary") is not True
            or item.get("mapping") != pin.mapping
        ):
            raise PermissionError("namespace_not_exact_synthetic_canary")
        job = self.table.get_item(
            Key={"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"}, ConsistentRead=True
        ).get("Item", {})
        if job.get("namespace_id") != pin.namespace_id or job.get("user_id") != pin.user_id:
            raise PermissionError("job_not_exact_canary_scope")
        fn = self.lambda_client.get_function_configuration(FunctionName=pin.function_name)
        if (
            fn.get("FunctionName") != pin.function_name
            or fn.get("Role") != f"arn:aws:iam::414135856271:role/{pin.function_name}"
            or fn.get("CodeSha256") != base64.b64encode(bytes.fromhex(pin.code_sha256)).decode()
            or fn.get("MemorySize") != 512
            or not 1 <= fn.get("Timeout", 0) <= 120
            or fn.get("Environment", {}).get("Variables", {}).get("CANARY_PIN_SHA256") != sha(asdict(pin))
        ):
            raise PermissionError("dedicated_function_pin_changed")
        return item

    def quiesce(self, pin):
        self.inspect(pin)
        failures = []
        # Each target was verified above. Attempt every admission stop independently.
        actions = [
            lambda: self.lambda_client.put_function_concurrency(
                FunctionName=pin.function_name, ReservedConcurrentExecutions=0
            ),
            lambda: self.table.update_item(
                Key={"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"},
                UpdateExpression="SET enabled=:no",
                ConditionExpression="canary_run_id=:run AND synthetic_canary=:yes AND #m=:mapping",
                ExpressionAttributeNames={"#m": "mapping"},
                ExpressionAttributeValues={
                    ":no": False,
                    ":run": pin.run_id,
                    ":yes": True,
                    ":mapping": pin.mapping,
                },
            ),
            lambda: self.table.update_item(
                Key={"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"},
                UpdateExpression="SET canary_quiesced=:yes REMOVE dispatch_state, next_poll_epoch",
                ConditionExpression="attribute_exists(pk) AND namespace_id=:ns AND user_id=:user",
                ExpressionAttributeValues={":yes": True, ":ns": pin.namespace_id, ":user": pin.user_id},
            ),
        ]
        for action in actions:
            try:
                action()
            except Exception:
                failures.append(True)
        if failures:
            raise RuntimeError("canary_admission_stop_incomplete")

    def verify(self, pin):
        item = self.inspect(pin)
        job = self.table.get_item(
            Key={"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"}, ConsistentRead=True
        ).get("Item", {})
        return (
            item.get("enabled") is False
            and job.get("canary_quiesced") is True
            and "dispatch_state" not in job
            and "next_poll_epoch" not in job
            and job.get("namespace_id") == pin.namespace_id
            and job.get("user_id") == pin.user_id
            and self.lambda_client.get_function_concurrency(FunctionName=pin.function_name).get(
                "ReservedConcurrentExecutions"
            )
            == 0
        )


class SourceBudget:
    """Count underlying source SDK calls; ledger uses a distinct unhooked client."""

    def __init__(self, source, ledger):
        self.source, self.ledger = source, ledger
        self.clients = [(source.store.client, "dynamodb", "source_ddb"), (source.s3, "s3", "source_s3")]
        self.registered = []

    def __enter__(self):
        ledger_client = self.ledger.backend.table.meta.client
        for client, service, operation in self.clients:
            if client is ledger_client or client.meta.config.retries.get("total_max_attempts") != 1:
                raise ValueError("distinct_no_retry_source_clients_required")
        try:
            for client, service, operation in self.clients:
                event = "before-call." + service
                identifier = "canary-" + self.ledger.pin.run_id + "-" + service

                def reserve(operation=operation, **kwargs):
                    self.ledger.reserve(operation)

                client.meta.events.register(event, reserve, unique_id=identifier)
                self.registered.append((client, event, identifier))
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        for client, event, identifier in self.registered:
            client.meta.events.unregister(event, unique_id=identifier)
        self.registered.clear()


class PinnedSource:
    def __init__(self, source, ledger):
        self.source, self.ledger, self.store = source, ledger, source.store

    def worker_context(self, job_id):
        pin = self.ledger.pin
        if job_id != pin.job_id:
            raise PermissionError("foreign_job")
        mapping, job = self.source.worker_context(job_id)
        if asdict(mapping) != pin.mapping:
            raise PermissionError("mapping_drift")
        return mapping, job

    def worker_guards(self, mapping, now):
        if asdict(mapping) != self.ledger.pin.mapping:
            raise PermissionError("mapping_drift")
        return self.source.worker_guards(mapping, now)

    def _read_accepted(self, mapping, batch_id):
        if asdict(mapping) != self.ledger.pin.mapping:
            raise PermissionError("mapping_drift")
        rows = self.source._read_accepted(mapping, batch_id)
        if len(rows) != 1 or sha(rows) != self.ledger.pin.row_hash:
            raise PermissionError("row_drift")
        return rows

    def _put_immutable(self, key, value):
        pin = self.ledger.pin
        prefix = f"proxy-evidence/{pin.user_id}/{pin.namespace_id}/"
        if (
            not (key == prefix + pin.job_id + ".json" or key.startswith(prefix + "plans/" + pin.job_id + "/"))
            or len(json.dumps(value).encode()) > 32768
        ):
            raise PermissionError("canary_evidence_scope_or_size")
        self.ledger.reserve("evidence")
        return self.source._put_immutable(key, value)


def run_pinned(event, ledger, source, athena, *, analytics=None):
    """Candidate dedicated invocation adapter; no event-controlled scope or SQL."""
    from .proxy_consumer import ProxyConsumer

    if event != {"run_id": ledger.pin.run_id}:
        raise PermissionError("exact_run_event_required")
    ledger.claim()
    try:
        with SourceBudget(source, ledger):
            namespace = source.store.control.get_item(
                Key={"pk": "INGEST_NS#" + ledger.pin.namespace_id, "sk": "META"}, ConsistentRead=True
            ).get("Item", {})
            if (
                namespace.get("canary_run_id") != ledger.pin.run_id
                or namespace.get("synthetic_canary") is not True
                or namespace.get("mapping") != ledger.pin.mapping
                or namespace.get("enabled") is not True
            ):
                raise PermissionError("namespace_not_armed_for_exact_synthetic_run")
            scoped = PinnedSource(source, ledger)
            _, job = scoped.worker_context(ledger.pin.job_id)
            if job.get("status") != "queued" or job.get("phase", 0) != 0:
                raise PermissionError("fresh_canary_job_required")
            return ProxyConsumer(scoped, analytics or BoundedAthena(athena, ledger), clock=ledger.clock).run(
                {"job_id": ledger.pin.job_id}
            )
    finally:
        ledger.drain()  # Independent watchdog still required after process death.
