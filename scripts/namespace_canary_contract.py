"""Local contract rehearsal for one namespace/job, using the real ProxyConsumer.

No CLI, SDK clients, deployment, activation or cleanup. Injected test doubles only
in tests. A production adapter/watchdog is deliberately not supplied here.
"""

import copy
import hashlib
import json
import time

from copilot.proxy_consumer import ProxyConsumer
from copilot.proxy_events import canonical_uuid
from copilot.proxy_queries import plans

LIMITS = {"start": 3, "status": 9, "rows": 2, "retryable": 3}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Gate:
    def __init__(self, analytics, mapping, rows, job_id, persist, *, monotonic=time.monotonic):
        self.backend = analytics
        self.allowed = {p.phase: (p.sql, p.token(job_id)) for p in plans(mapping, rows)}
        self.calls = dict.fromkeys(LIMITS, 0)
        self.started = {}
        self.attempted = set()
        self.uncertain = False
        self.persist = persist
        self.clock = monotonic
        self.deadline = monotonic() + 120
        self.restoration = []

    def save(self):
        self.persist(
            {
                "calls": copy.deepcopy(self.calls),
                "query_ids": list(self.started),
                "attempted_phases": sorted(self.attempted),
                "uncertain_start": self.uncertain,
                "restoration": copy.deepcopy(self.restoration),
            }
        )

    def reserve(self, operation):
        if self.clock() >= self.deadline or self.calls[operation] >= LIMITS[operation]:
            raise RuntimeError("canary_budget_exhausted")
        self.calls[operation] += 1
        self.save()  # Failure aborts BEFORE the backend call, never retries.

    def start(self, plan, token):
        if self.allowed.get(plan.phase) != (plan.sql, token) or plan.phase in self.attempted:
            raise PermissionError("unapproved_sql_token_or_retry")
        self.attempted.add(plan.phase)
        self.uncertain = True
        self.reserve("start")
        query_id = canonical_uuid(self.backend.start(plan, token))
        if query_id in self.started:
            raise ValueError("duplicate_query_identity")
        self.started[query_id] = plan.phase
        self.uncertain = False
        self.save()
        return query_id

    def known(self, query_id):
        if query_id not in self.started:
            raise PermissionError("foreign_query_id")

    def status(self, query_id):
        self.known(query_id)
        self.reserve("status")
        return self.backend.status(query_id)

    def rows(self, query_id):
        self.known(query_id)
        self.reserve("rows")
        values = self.backend.rows(query_id)
        if len(values) > 1 or len(json.dumps(values).encode()) > 16384:
            raise ValueError("canary_result_bound")
        return values

    def retryable(self, query_id):
        self.known(query_id)
        self.reserve("retryable")
        return False  # Never permit the ordinary consumer's automatic retries.

    def cancel(self, query_id):
        # Consumer-driven cancellation is deferred to the one bounded restoration pass.
        self.known(query_id)
        raise RuntimeError("restore_required")

    def restore_queries(self):
        # Independent restoration allowance: <=3 known IDs, one stop/read each.
        # Does not issue SQL or deletion, even after deadline exhaustion.
        okay = not self.uncertain
        for query_id in self.started:
            entry = {"query_id": query_id, "stop_attempted": True, "terminal": False}
            self.restoration.append(entry)
            try:
                self.save()
            except BaseException:
                okay = False
            try:
                self.backend.cancel(query_id)
                entry["terminal"] = self.backend.status(query_id) in {"SUCCEEDED", "FAILED", "CANCELLED"}
                okay &= entry["terminal"]
            except BaseException:
                okay = False
        self.save()
        return okay


class ScopeSource:
    def __init__(self, source, mapping, job_id, rows):
        self.source, self.mapping, self.job_id = source, mapping, job_id
        self.row_hash = digest(rows)
        self.store = source.store
        self.writes = 0

    def worker_context(self, job_id):
        if job_id != self.job_id:
            raise PermissionError("foreign_job")
        mapping, job = self.source.worker_context(job_id)
        if (
            mapping != self.mapping
            or job.get("namespace_id") != mapping.namespace_id
            or job.get("user_id") != mapping.user_id
        ):
            raise PermissionError("canary_identity_changed")
        return mapping, job

    def worker_guards(self, mapping, now):
        if mapping != self.mapping:
            raise PermissionError("foreign_mapping")
        return self.source.worker_guards(mapping, now)

    def _read_accepted(self, mapping, batch_id):
        if mapping != self.mapping:
            raise PermissionError("foreign_mapping")
        rows = self.source._read_accepted(mapping, batch_id)
        if digest(rows) != self.row_hash:
            raise PermissionError("accepted_rows_changed")
        return rows

    def _put_immutable(self, key, value):
        prefix = f"proxy-evidence/{self.mapping.user_id}/{self.mapping.namespace_id}/"
        if (
            not (
                key == prefix + self.job_id + ".json" or key.startswith(prefix + "plans/" + self.job_id + "/")
            )
            or self.writes >= 4
            or len(json.dumps(value).encode()) > 32768
        ):
            raise PermissionError("evidence_scope_or_bound")
        self.writes += 1
        return self.source._put_immutable(key, value)


def rehearse(
    source, analytics, mapping, job_id, controls, persist, *, clock=time.time, monotonic=time.monotonic
):
    """One call only; controls are local doubles, not AWS restoration implementation."""
    canonical_uuid(job_id)
    current, job = source.worker_context(job_id)
    if current != mapping or job.get("status") != "queued" or job.get("phase", 0) != 0:
        raise PermissionError("fresh_exact_owned_job_required")
    rows = source._read_accepted(mapping, job["batch_id"])
    if len(rows) != 1 or len(json.dumps(rows).encode()) > 4096:
        raise ValueError("one_small_synthetic_event_required")
    scoped = ScopeSource(source, mapping, job_id, rows)
    gate = Gate(analytics, mapping, rows, job_id, persist, monotonic=monotonic)
    gate.save()
    result = None
    primary = None
    restored = False
    try:
        result = ProxyConsumer(scoped, gate, clock=clock).run({"job_id": job_id})
    except BaseException as error:
        primary = error
    finally:
        # Quiesce first. Failure must not skip known-query cancellation attempts.
        quiet = False
        try:
            controls.quiesce(mapping.namespace_id, job_id)
            quiet = controls.is_quiescent(mapping.namespace_id, job_id) is True
        except BaseException:
            pass
        try:
            restored = gate.restore_queries() and quiet
        except BaseException:
            restored = False
    if not restored:
        raise RuntimeError("canary_restoration_unverified") from primary
    if primary:
        raise primary
    if result is None or result.get("status") != "done":
        raise RuntimeError("canary_incomplete_no_auto_resume")
    return {
        "status": "local_scoped_passed",
        "restored": True,
        "query_starts": gate.calls["start"],
        "evidence_writes": scoped.writes,
        "limitations": ["not_live_AWS_isolation", "not_a_USD_cap", "no_production_adapter_or_watchdog"],
    }
