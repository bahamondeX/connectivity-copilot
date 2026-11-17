"""State-machine/SQL-contract tests. Fake Athena is NOT engine-3 execution proof."""

import copy
import json
import uuid
from dataclasses import replace

import pytest

from copilot.proxy_consumer import LEASE_SECONDS, ProxyConsumer
from copilot.proxy_queries import COLUMNS, ddl, mart_query, plans, scoped_rows, stamp
from tests.test_proxy_events import BATCH
from tests.test_proxy_store import EPOCH, batch, items
from tests.test_proxy_store import proxy as proxy  # pytest fixture import


class FakeAthena:
    def __init__(self, mapping, rows):
        self.expected = scoped_rows(mapping, rows)
        self.queries = {}
        self.starts = []
        self.running = False
        self.failed = False
        self.lose_start_once = False
        self.conflicts = "0"
        self.tamper = None
        self.cancelled = []
        self.transient_failures = 0
        self.retryable_queries = set()

    def start(self, plan, token):
        if token not in self.queries:
            self.queries[token] = (str(uuid.uuid4()), plan)
            self.starts.append(plan.phase)
            if self.transient_failures:
                self.transient_failures -= 1
                self.retryable_queries.add(self.queries[token][0])
        query_id, saved = self.queries[token]
        assert saved.sql == plan.sql
        if self.lose_start_once:
            self.lose_start_once = False
            raise OSError("lost start response after query creation")
        return query_id

    def status(self, query_id):
        if query_id in self.retryable_queries:
            return "FAILED"
        return (
            "CANCELLED"
            if query_id in self.cancelled
            else "FAILED"
            if self.failed
            else "RUNNING"
            if self.running
            else "SUCCEEDED"
        )

    def cancel(self, query_id):
        self.cancelled.append(query_id)

    def retryable(self, query_id):
        return query_id in self.retryable_queries

    def rows(self, query_id):
        plan = next(plan for q, plan in self.queries.values() if q == query_id)
        if plan.phase == "conflicts":
            return [{"conflicts": self.conflicts}]
        assert plan.phase == "evidence"
        result = []
        for row in self.expected:
            values = {}
            for name, kind in COLUMNS.items():
                value = row[name]
                if kind == "timestamp":
                    value = stamp(value).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                elif type(value) is bool:
                    value = str(value).lower()
                elif value is not None:
                    value = str(value)
                values[name] = value
            result.append(values)
        if self.tamper:
            self.tamper(result)
        return result


def accepted(backend):
    source, token = backend
    prepared = batch(source, token)
    source.persist(prepared)
    job = items(source, "INGEST_JOB#")[0]
    engine = FakeAthena(prepared.mapping, list(prepared.rows))
    return source, prepared, job["pk"].split("#", 1)[1], engine


def test_closed_schema_and_tenant_scoped_sql_have_no_update_path(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    queries = plans(prepared.mapping, list(prepared.rows))
    assert [p.phase for p in queries] == ["conflicts", "merge", "evidence"]
    assert "WHEN MATCHED" not in queries[1].sql and "WHEN NOT MATCHED THEN INSERT" in queries[1].sql
    assert all(prepared.mapping.user_id in p.sql and prepared.mapping.namespace_id in p.sql for p in queries)
    assert len(queries[0].token(job_id)) == 64
    assert "day(observed_at),user_id,namespace_id" in ddl()
    assert "parquet" in ddl() and "observed_at_text" in ddl()
    with pytest.raises(ValueError):
        mart_query(type("P", (), {"user_id": "' OR true"})(), prepared.mapping.namespace_id)


def test_pipeline_publishes_only_query_verified_evidence_and_duplicate_job_is_free(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    result = consumer.run({"job_id": job_id})
    assert result["status"] == "done" and engine.starts == ["conflicts", "merge", "evidence"]
    job = items(source, "INGEST_JOB#")[0]
    assert job["status"] == "done" and "dispatch_state" not in job
    with source.s3.get_object(
        Bucket=source.bucket, Key=job["evidence_ref"]["key"], VersionId=job["evidence_ref"]["version_id"]
    )["Body"] as body:
        evidence = json.load(body)
    assert evidence["query_id"] == result["query_id"] and len(evidence["query_ids"]) == 3
    assert evidence["facts"]["unique_events"] == 1 and evidence["items"][0]["id"] == prepared.rows[0]["id"]
    assert consumer.run({"job_id": job_id})["status"] == "duplicate"
    costs = [item for item in source.store.control.scan()["Items"] if item["sk"].startswith("COST#")]
    assert all(item["used_microusd"] == 17000 for item in costs)


def test_worker_does_not_need_expired_or_rotated_machine_token(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    source.store.control.delete_item(Key={"pk": "INGEST_TOKEN#" + prepared.grant.token_id, "sk": "META"})
    assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "done"


def test_lost_query_start_response_reuses_intent_token_and_budget(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.lose_start_once = True
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    with pytest.raises(OSError):
        consumer.run({"job_id": job_id})
    assert consumer.run({"job_id": job_id})["status"] == "done"
    assert engine.starts == ["conflicts", "merge", "evidence"]
    assert all(
        item["used_microusd"] == 17000
        for item in source.store.control.scan()["Items"]
        if item["sk"].startswith("COST#")
    )


def test_running_query_keeps_namespace_assigned_and_blocks_another_batch(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.running = True
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    assert consumer.run({"job_id": job_id})["status"] == "pending"
    assert consumer.run({"job_id": job_id})["status"] == "pending" and engine.starts == ["conflicts"]
    # Create a second durable job without changing namespace mapping/token.
    source.persist(replace(prepared, batch_id=str(uuid.uuid4())))
    second = next(j for j in items(source, "INGEST_JOB#") if j["batch_id"] != BATCH)
    with pytest.raises(PermissionError, match="busy"):
        consumer.run({"job_id": second["pk"].split("#", 1)[1]})
    engine.running = False
    assert consumer.run({"job_id": job_id})["status"] == "done"


def test_conflicting_existing_content_fails_before_merge(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.conflicts = "1"
    assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "failed"
    assert engine.starts == ["conflicts"]


@pytest.mark.parametrize("kind", ["value", "identity", "duplicate", "missing", "null"])
def test_incorrect_or_incomplete_query_results_cannot_be_published(proxy, kind):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)

    def tamper(rows):
        if kind == "duplicate":
            rows.append(copy.deepcopy(rows[0]))
        elif kind == "missing":
            rows.clear()
        else:
            rows[0]["user_id" if kind == "identity" else "duration_ms"] = (
                str(uuid.uuid4()) if kind == "identity" else None if kind == "null" else "9999"
            )

    engine.tamper = tamper
    assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "failed"
    assert items(source, "INGEST_JOB#")[0]["error_code"] == "invalid_evidence"


def test_retryable_query_failure_gets_new_bounded_intent_and_cost_reservation(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.transient_failures = 1
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    assert consumer.run({"job_id": job_id})["status"] == "done"
    assert engine.starts == ["conflicts", "conflicts", "merge", "evidence"]
    job = items(source, "INGEST_JOB#")[0]
    assert len(job["failed_query_ids"]) == 1
    assert all(
        item["used_microusd"] == 22000
        for item in source.store.control.scan()["Items"]
        if item["sk"].startswith("COST#")
    )


def test_query_retries_are_bounded(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.transient_failures = 5
    assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "failed"
    assert engine.starts == ["conflicts"] * 3


def test_unknown_query_state_does_not_release_namespace_for_another_writer(proxy, monkeypatch):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    monkeypatch.setattr(engine, "status", lambda q: "UNKNOWN")
    with pytest.raises(ValueError, match="unknown_query_state"):
        ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
    namespace = source._item("INGEST_NS#" + prepared.mapping.namespace_id)
    assert namespace["analytics_job"] == job_id and "analytics_owner" not in namespace


def test_delayed_resume_never_reinserts_events_outside_retention(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.running = True
    assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "pending"
    clock = EPOCH + 31 * 86400
    source.store.hosts.update_item(
        Key={"user_id": prepared.mapping.user_id, "host_id": prepared.mapping.host_id},
        UpdateExpression="SET verification.expires_at=:future",
        ExpressionAttributeValues={":future": clock + 86400},
    )
    engine.running = False
    assert ProxyConsumer(source, engine, clock=lambda: clock).run({"job_id": job_id})["status"] == "cancelled"
    assert engine.starts == ["conflicts"]


def test_deleted_user_cannot_start_or_publish_analysis(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    source.store.users.update_item(
        Key={"user_id": prepared.mapping.user_id},
        UpdateExpression="SET deleted=:yes",
        ExpressionAttributeValues={":yes": True},
    )
    with pytest.raises(PermissionError):
        ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
    assert not engine.starts


def test_expired_processing_rows_do_not_reenter_iceberg(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    # Advance source age while keeping explicitly server-owned proof valid.
    clock = EPOCH + 31 * 86400
    source.store.hosts.update_item(
        Key={"user_id": prepared.mapping.user_id, "host_id": prepared.mapping.host_id},
        UpdateExpression="SET verification.expires_at=:future",
        ExpressionAttributeValues={":future": clock + 86400},
    )
    consumer = ProxyConsumer(source, engine, clock=lambda: clock)
    assert consumer.run({"job_id": job_id})["status"] == "empty" and not engine.starts
    assert items(source, "INGEST_JOB#")[0]["retention_excluded"] == 1


def test_execution_fencing_rejects_stale_checkpoints(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    first = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    first._acquire(prepared.mapping, job_id, "first")
    second = ProxyConsumer(source, engine, clock=lambda: EPOCH + LEASE_SECONDS + 1)
    second._acquire(prepared.mapping, job_id, "second")
    with pytest.raises(source.store.client.exceptions.TransactionCanceledException):
        first._checkpoint(prepared.mapping, job_id, "first", {"status": "done"}, finish=True)


def test_external_selectors_and_object_paths_are_not_accepted(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    with pytest.raises(ValueError, match="server_job_id_required"):
        consumer.run({"job_id": job_id, "user_id": prepared.mapping.user_id})


def test_nullable_string_uses_athena_dml_varchar_not_hive_ddl_string(proxy):  # noqa: F811
    from copilot.proxy_queries import literal

    source, prepared, _, _ = accepted(proxy)
    rows = [dict(row, upstream_id=None, traceparent=None) for row in prepared.rows]
    mapping = replace(prepared.mapping, upstream_id=None)
    sql = "\n".join(plan.sql for plan in plans(mapping, rows))
    assert "CAST(NULL AS varchar)" in sql
    assert "CAST(NULL AS string)" not in sql
    assert "upstream_id string" in ddl()
    assert literal(None, "bigint") == "CAST(NULL AS bigint)"


@pytest.mark.parametrize("previous_pending", [False, True])
def test_delivery_refreshes_job_after_acquiring_namespace_lease(proxy, monkeypatch, previous_pending):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    consumer = ProxyConsumer(source, engine, clock=lambda: EPOCH)
    acquire = consumer._acquire

    def interleaved_acquire(mapping, current_job_id, owner):
        # This delivery has read the original queued snapshot, then pauses while
        # another delivery acquires, checkpoints/completes, and releases its lease.
        engine.running = previous_pending
        result = ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
        assert result["status"] == ("pending" if previous_pending else "done")
        acquire(mapping, current_job_id, owner)

    monkeypatch.setattr(consumer, "_acquire", interleaved_acquire)
    result = consumer.run({"job_id": job_id})
    assert result["status"] == ("pending" if previous_pending else "duplicate")
    expected_cost = 7000 if previous_pending else 17000
    assert all(
        item["used_microusd"] == expected_cost
        for item in source.store.control.scan()["Items"]
        if item["sk"].startswith("COST#")
    )
    namespace = source._item("INGEST_NS#" + prepared.mapping.namespace_id)
    assert "analytics_owner" not in namespace
    if previous_pending:
        assert namespace["analytics_job"] == job_id
        engine.running = False
        assert ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})["status"] == "done"
        assert all(
            item["used_microusd"] == 17000
            for item in source.store.control.scan()["Items"]
            if item["sk"].startswith("COST#")
        )
    else:
        assert "analytics_job" not in namespace
    assert engine.starts == ["conflicts", "merge", "evidence"]
