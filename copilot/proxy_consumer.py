"""Recoverable Athena consumer, deliberately not wired into production.

One namespace writer stays assigned across asynchronous query polls. A separate
execution lease fences overlapping invocations of that writer. Only server job
UUIDs are accepted, never user IDs, object keys, SQL or machine credentials.
"""

import math
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from boto3.dynamodb.conditions import Attr

from .identity import Principal
from .proxy_events import canonical_uuid
from .proxy_queries import COLUMNS, plans, scoped_rows, stamp

LEASE_SECONDS = 1020  # Must exceed the deployed Lambda hard timeout + SDK grace.
QUERY_RESERVATION_MICROUSD = 5000  # Guard, not a provider price or invoice.
TERMINAL = {"done", "empty", "failed", "cancelled"}


class AthenaProxy:
    def __init__(self, client):
        self.client = client

    def start(self, plan, token):
        return self.client.start_query_execution(
            QueryString=plan.sql, WorkGroup="connectivity-copilot", ClientRequestToken=token
        )["QueryExecutionId"]

    def status(self, query_id):
        return self.client.get_query_execution(QueryExecutionId=canonical_uuid(query_id))["QueryExecution"][
            "Status"
        ]["State"]

    def cancel(self, query_id):
        self.client.stop_query_execution(QueryExecutionId=canonical_uuid(query_id))

    def retryable(self, query_id):
        status = self.client.get_query_execution(QueryExecutionId=canonical_uuid(query_id))["QueryExecution"][
            "Status"
        ]
        return status.get("AthenaError", {}).get("Retryable") is True

    def rows(self, query_id):
        names, result = None, []
        for page in self.client.get_paginator("get_query_results").paginate(
            QueryExecutionId=canonical_uuid(query_id)
        ):
            for row in page["ResultSet"]["Rows"]:
                if names is None:
                    names = [value["VarCharValue"] for value in row["Data"]]
                    if len(set(names)) != len(names):
                        raise ValueError("duplicate_result_column")
                    continue
                if len(row["Data"]) != len(names):
                    raise ValueError("result_shape_mismatch")
                result.append(
                    {key: value.get("VarCharValue") for key, value in zip(names, row["Data"], strict=True)}
                )
                if len(result) > 129:
                    raise ValueError("result_limit")
        return result


def verified_evidence(mapping, expected, actual, query_ids):
    records = {row["id"]: row for row in scoped_rows(mapping, expected)}
    if len(actual) != len(records) or len({row.get("id") for row in actual}) != len(records):
        raise ValueError("evidence_count_mismatch")
    decoded = []
    for row in actual:
        if set(row) != set(COLUMNS) or row.get("id") not in records:
            raise ValueError("evidence_schema_mismatch")
        result: dict[str, Any] = {}
        for name, kind in COLUMNS.items():
            value = row[name]
            if value is None:
                result[name] = None
            elif kind in {"int", "bigint"}:
                result[name] = int(value)
            elif kind == "double":
                result[name] = float(value)
                if not math.isfinite(result[name]):
                    raise ValueError("invalid_evidence_number")
            elif kind == "boolean":
                if value not in {"true", "false"}:
                    raise ValueError("invalid_evidence_boolean")
                result[name] = value == "true"
            elif kind == "timestamp":
                dt = datetime.fromisoformat(value)
                result[name] = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            else:
                result[name] = value
        wanted = records[row["id"]]
        for name in COLUMNS:
            target = wanted[name]
            if name == "observed_at":
                target = stamp(target)
                target = target.replace(microsecond=target.microsecond // 1000 * 1000)
            if result[name] != target:
                raise ValueError("evidence_content_mismatch")
        # Original UTC precision remains in observed_at_text; Athena is millis.
        result["observed_at"] = result.pop("observed_at_text")
        decoded.append(result)
    durations = [row["duration_ms"] for row in decoded]
    return {
        "user_id": mapping.user_id,
        "namespace_id": mapping.namespace_id,
        "host_id": mapping.host_id,
        "query_id": query_ids[-1],
        "query_ids": query_ids,
        "source": "cauce_client_reported_access_logs",
        "facts": {
            "unique_events": len(decoded),
            "http_5xx": sum(row["http_status"] >= 500 for row in decoded),
            "incomplete_transfers": sum(row["outcome"] != "complete" for row in decoded),
            "mean_duration_ms": sum(durations) / len(durations),
            "dns_observed": sum(row["dns_state"] == "observed" for row in decoded),
            "dns_unknown": sum(row["dns_state"] == "unknown" for row in decoded),
            "dns_not_applicable": sum(row["dns_state"] == "not_applicable" for row in decoded),
        },
        "items": sorted(decoded, key=lambda row: row["id"]),
        "limitations": [
            "Accepted events only; total request coverage and pre-JSONL loss are unknown.",
            "HTTP success and transfer completion do not prove business or gRPC success.",
        ],
    }


class ProxyConsumer:
    def __init__(self, source, analytics, *, clock=time.time):
        self.source, self.analytics, self.clock = source, analytics, clock
        self.store = source.store

    def _guards(self, mapping):
        return self.source.worker_guards(mapping, int(self.clock()))

    def _acquire(self, mapping, job_id, owner):
        guards = self._guards(mapping)
        ns = guards[2]
        operations = [
            {"ConditionCheck": {"TableName": table.name, "Key": key, "ConditionExpression": condition}}
            for i, (table, key, condition) in enumerate(guards)
            if i != 2
        ]
        operations.append(
            {
                "Update": {
                    "TableName": ns[0].name,
                    "Key": ns[1],
                    "UpdateExpression": "SET analytics_job=:job, analytics_owner=:owner, analytics_until=:until",
                    "ExpressionAttributeValues": {
                        ":job": job_id,
                        ":owner": owner,
                        ":until": int(self.clock()) + LEASE_SECONDS,
                    },
                    "ConditionExpression": ns[2]
                    & (Attr("analytics_job").not_exists() | Attr("analytics_job").eq(job_id))
                    & (Attr("analytics_owner").not_exists() | Attr("analytics_until").lte(int(self.clock()))),
                }
            }
        )
        try:
            self.store.transact(TransactItems=operations)
        except self.store.client.exceptions.TransactionCanceledException:
            raise PermissionError("namespace_blocked_or_busy") from None

    def _checkpoint(self, mapping, job_id, owner, changes, *, reserve=False, finish=False):
        fields = {
            "phase",
            "query_id",
            "query_token",
            "query_hash",
            "plan_ref",
            "phase_started_epoch",
            "status",
            "evidence_ref",
            "query_ids",
            "error_code",
            "processing_epoch",
            "retention_excluded",
            "phase_attempt",
            "failed_query_ids",
        }
        if not set(changes) <= fields:
            raise ValueError("unknown_checkpoint_field")
        key = {"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"}
        condition = Attr("analytics_owner").eq(owner) & Attr("analytics_job").eq(job_id)
        ops: list[dict[str, Any]] = []
        if finish or reserve:
            guards = self._guards(mapping)
            condition &= guards[2][2]
            ops.extend(
                {"ConditionCheck": {"TableName": table.name, "Key": k, "ConditionExpression": guard}}
                for i, (table, k, guard) in enumerate(guards)
                if i != 2
            )
        if reserve:
            ops.extend(
                self.store.budget_updates(
                    Principal(mapping.user_id), QUERY_RESERVATION_MICROUSD, int(self.clock())
                )
            )
        if finish:
            ops.append(
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": key,
                        "UpdateExpression": "REMOVE analytics_owner, analytics_until, analytics_job",
                        "ConditionExpression": condition,
                    }
                }
            )
        else:
            ops.append(
                {
                    "ConditionCheck": {
                        "TableName": self.store.control.name,
                        "Key": key,
                        "ConditionExpression": condition,
                    }
                }
            )
        names = {"#" + name: name for name in changes}
        values = {":" + name: value for name, value in changes.items()}
        expression = "SET " + ",".join("#" + name + "=:" + name for name in changes)
        if finish:
            expression += " REMOVE dispatch_state"
        ops.append(
            {
                "Update": {
                    "TableName": self.store.control.name,
                    "Key": {"pk": "INGEST_JOB#" + job_id, "sk": "META"},
                    "UpdateExpression": expression,
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": values,
                    "ConditionExpression": Attr("user_id").eq(mapping.user_id)
                    & Attr("namespace_id").eq(mapping.namespace_id),
                }
            }
        )
        self.store.transact(TransactItems=ops)

    def run(self, message):
        if set(message) != {"job_id"}:
            raise ValueError("server_job_id_required")
        job_id = canonical_uuid(message["job_id"])
        mapping, job = self.source.worker_context(job_id)
        if job["status"] in TERMINAL:
            return {"status": "duplicate", "job_id": job_id}
        owner = str(uuid.uuid4())
        self._acquire(mapping, job_id, owner)
        try:
            # The first read resolves the namespace, but is not protected by the
            # execution lease. A previous delivery may checkpoint or finish in
            # between that read and acquisition. Resume only the fenced snapshot.
            current_mapping, job = self.source.worker_context(job_id)
            if current_mapping != mapping:
                raise PermissionError("job_mapping_changed_after_acquisition")
            if job["status"] in TERMINAL:
                # We just reacquired an already completed assignment; release it
                # without reserving budget, reissuing SQL or rewriting evidence.
                self._checkpoint(mapping, job_id, owner, {"status": job["status"]}, finish=True)
                return {"status": "duplicate", "job_id": job_id}
            rows = self.source._read_accepted(mapping, job["batch_id"])
            if "processing_epoch" not in job:
                changes: dict[str, Any] = {"processing_epoch": int(self.clock())}
                self._checkpoint(mapping, job_id, owner, changes)
                job.update(changes)
            retained = [
                row
                for row in rows
                if stamp(row["observed_at"]).timestamp() >= int(job["processing_epoch"]) - 30 * 86400
            ]
            excluded = len(rows) - len(retained)
            rows = retained
            if rows and any(
                stamp(row["observed_at"]).timestamp() < int(self.clock()) - 30 * 86400 for row in rows
            ):
                # A retry must not resurrect expired events using an old frozen
                # plan. Unknown lost-start intents are reconciled only under a
                # revoked namespace, where deletion can safely drain and DELETE.
                query_id = job.get("query_id")
                if job.get("query_token") and not query_id:
                    return {"status": "retention_reconciliation_required", "job_id": job_id}
                if query_id:
                    status = self.analytics.status(query_id)
                    if status in {"QUEUED", "RUNNING"}:
                        self.analytics.cancel(query_id)
                        return {"status": "cancelling_retention", "job_id": job_id}
                    if status not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                        raise ValueError("unknown_query_state")
                self._checkpoint(
                    mapping,
                    job_id,
                    owner,
                    {"status": "cancelled", "error_code": "retention_window_elapsed"},
                    finish=True,
                )
                return {"status": "cancelled", "job_id": job_id}
            if not rows:
                self._checkpoint(
                    mapping, job_id, owner, {"status": "empty", "retention_excluded": excluded}, finish=True
                )
                return {"status": "empty", "job_id": job_id}
            ordered = plans(mapping, rows)
            phase = int(job.get("phase", 0))
            query_ids = list(job.get("query_ids", []))
            while phase < len(ordered):
                plan = ordered[phase]
                attempt = int(job.get("phase_attempt", 0))
                if job.get("query_token"):
                    if job["query_hash"] != plan.digest or job["query_token"] != plan.token(job_id, attempt):
                        raise ValueError("persisted_plan_mismatch")
                else:
                    ref = self.source._put_immutable(
                        f"proxy-evidence/{mapping.user_id}/{mapping.namespace_id}/plans/{job_id}/{plan.phase}-{attempt}-{plan.digest}.json",
                        {"phase": plan.phase, "sql": plan.sql, "token": plan.token(job_id, attempt)},
                    )
                    changes = {
                        "phase": phase,
                        "query_token": plan.token(job_id, attempt),
                        "query_hash": plan.digest,
                        "plan_ref": ref,
                        "query_id": None,
                        "phase_started_epoch": int(self.clock()),
                        "status": "processing",
                    }
                    self._checkpoint(mapping, job_id, owner, changes, reserve=True)
                    job.update(changes)
                query_id = job.get("query_id")
                if not query_id:
                    query_id = canonical_uuid(self.analytics.start(plan, job["query_token"]))
                    self._checkpoint(mapping, job_id, owner, {"query_id": query_id})
                    job["query_id"] = query_id
                status = self.analytics.status(query_id)
                if int(self.clock()) - int(job["phase_started_epoch"]) > 600 and status in {
                    "QUEUED",
                    "RUNNING",
                }:
                    self.analytics.cancel(query_id)
                    return {"status": "cancelling_timeout", "job_id": job_id}
                if status in {"QUEUED", "RUNNING"}:
                    return {"status": "pending", "job_id": job_id, "query_id": query_id}
                if status != "SUCCEEDED":
                    if status not in {"FAILED", "CANCELLED"}:
                        raise ValueError("unknown_query_state")
                    if (
                        status == "FAILED"
                        and attempt < 2
                        and getattr(self.analytics, "retryable", lambda q: False)(query_id)
                    ):
                        changes = {
                            "phase_attempt": attempt + 1,
                            "query_token": None,
                            "query_id": None,
                            "failed_query_ids": [*job.get("failed_query_ids", []), query_id],
                        }
                        self._checkpoint(mapping, job_id, owner, changes)
                        job.update(changes)
                        continue
                    self._checkpoint(
                        mapping,
                        job_id,
                        owner,
                        {"status": "failed", "error_code": "query_failed"},
                        finish=True,
                    )
                    return {"status": "failed", "job_id": job_id}
                query_ids.append(query_id)
                if plan.phase == "conflicts":
                    result = self.analytics.rows(query_id)
                    if len(result) != 1 or set(result[0]) != {"conflicts"} or result[0]["conflicts"] != "0":
                        self._checkpoint(
                            mapping,
                            job_id,
                            owner,
                            {"status": "failed", "error_code": "content_conflict_or_invalid_result"},
                            finish=True,
                        )
                        return {"status": "failed", "job_id": job_id}
                if plan.phase == "evidence":
                    try:
                        evidence = verified_evidence(mapping, rows, self.analytics.rows(query_id), query_ids)
                    except ValueError:
                        self._checkpoint(
                            mapping,
                            job_id,
                            owner,
                            {"status": "failed", "error_code": "invalid_evidence"},
                            finish=True,
                        )
                        return {"status": "failed", "job_id": job_id}
                    evidence["retention_excluded"] = excluded
                    ref = self.source._put_immutable(
                        f"proxy-evidence/{mapping.user_id}/{mapping.namespace_id}/{job_id}.json", evidence
                    )
                    self._checkpoint(
                        mapping,
                        job_id,
                        owner,
                        {"status": "done", "evidence_ref": ref, "query_ids": query_ids},
                        finish=True,
                    )
                    return {"status": "done", "job_id": job_id, "query_id": query_id}
                phase += 1
                changes = {
                    "phase": phase,
                    "query_ids": query_ids,
                    "query_token": None,
                    "query_id": None,
                    "phase_attempt": 0,
                }
                self._checkpoint(mapping, job_id, owner, changes)
                job.update(changes)
            raise ValueError("invalid_job_phase")
        finally:
            try:
                self.store.control.update_item(
                    Key={"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"},
                    UpdateExpression="REMOVE analytics_owner, analytics_until",
                    ConditionExpression=Attr("analytics_owner").eq(owner) & Attr("analytics_job").eq(job_id),
                )
            except self.store.client.exceptions.ConditionalCheckFailedException:
                pass  # Completed transactions already released the namespace.
