import uuid
from dataclasses import replace

import pytest

from copilot.proxy_consumer import LEASE_SECONDS, ProxyConsumer
from copilot.proxy_retention import ProxyDeletion, lifecycle_plan
from tests.test_proxy_consumer import accepted
from tests.test_proxy_store import EPOCH, items
from tests.test_proxy_store import proxy as proxy


def test_retention_plan_never_expires_current_iceberg_files():
    rules = lifecycle_plan()
    assert {rule["Filter"]["Prefix"] for rule in rules} == {
        "proxy-raw/",
        "proxy-evidence/",
        "warehouse/proxy_events/",
    }
    assert "Expiration" not in rules[-1] and rules[-1]["NoncurrentVersionExpiration"]["NoncurrentDays"] == 7
    assert all(rule["Expiration"]["Days"] == 30 for rule in rules[:2])


def test_namespace_erasure_fences_first_and_waits_without_touching_foreign_objects(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    source.s3.put_object(Bucket=source.bucket, Key="artifacts/protected.json", Body=b"keep")
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    request = str(uuid.uuid4())
    assert cleaner.begin(prepared.mapping, request)["status"] == "settling"
    assert cleaner.begin(prepared.mapping, str(uuid.uuid4()))["request_id"] == request
    assert cleaner.advance(prepared.mapping, request)["status"] == "settling" and not engine.starts
    with pytest.raises(PermissionError):
        ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    result = cleaner.advance(prepared.mapping, request)
    assert result["status"] == "awaiting_iceberg_rewrite_and_retention" and engine.starts == ["delete"]
    assert items(source, "INGEST_JOB#")[0]["status"] == "cancelled"
    assert [obj["Key"] for obj in source.s3.list_objects_v2(Bucket=source.bucket)["Contents"]] == [
        "artifacts/protected.json"
    ]


def test_running_queries_are_drained_before_delete_or_physical_purge(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.running = True
    ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    request = str(uuid.uuid4())
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    assert cleaner.advance(prepared.mapping, request)["status"] == "draining_queries"
    assert engine.starts == ["conflicts"] and engine.cancelled
    assert source.s3.list_objects_v2(Bucket=source.bucket)["KeyCount"] > 0
    engine.running = False
    assert cleaner.advance(prepared.mapping, request)["status"] == "awaiting_iceberg_rewrite_and_retention"
    assert engine.starts[-1] == "delete"


def test_lost_start_response_is_resolved_from_persisted_plan_before_erasure(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    engine.lose_start_once = True
    with pytest.raises(OSError):
        ProxyConsumer(source, engine, clock=lambda: EPOCH).run({"job_id": job_id})
    request = str(uuid.uuid4())
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    assert cleaner.advance(prepared.mapping, request)["status"] == "awaiting_iceberg_rewrite_and_retention"
    assert engine.starts == ["conflicts", "delete"]


def test_wrong_owner_or_request_cannot_purge_another_namespace(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    with pytest.raises(PermissionError):
        cleaner.begin(replace(prepared.mapping, user_id=str(uuid.uuid4())), str(uuid.uuid4()))
    request = str(uuid.uuid4())
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    with pytest.raises(PermissionError):
        cleaner.advance(prepared.mapping, str(uuid.uuid4()))
    with pytest.raises(ValueError, match="unscoped_purge"):
        cleaner._purge_versions(prepared.mapping, "artifacts")
    assert not engine.starts


def test_failed_logical_delete_or_partial_version_delete_never_claims_erasure(proxy, monkeypatch):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    request = str(uuid.uuid4())
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    engine.failed = True
    with pytest.raises(OSError, match="logical_delete_not_succeeded"):
        cleaner.advance(prepared.mapping, request)
    assert source.s3.list_objects_v2(Bucket=source.bucket)["KeyCount"] > 0
    engine.failed = False
    monkeypatch.setattr(source.s3, "delete_objects", lambda **kw: {"Errors": [{"Code": "AccessDenied"}]})
    with pytest.raises(OSError, match="version_purge_incomplete"):
        cleaner.advance(prepared.mapping, request)
    assert source._item("INGEST_NS#" + prepared.mapping.namespace_id)["purge_state"] == "settling"


def test_purge_pages_jobs_without_deleting_raw_data_before_final_page(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    for _ in range(25):
        source.persist(replace(prepared, batch_id=str(uuid.uuid4())))
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    request = str(uuid.uuid4())
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    assert cleaner.advance(prepared.mapping, request)["status"] == "draining_jobs"
    assert source.s3.list_objects_v2(Bucket=source.bucket)["KeyCount"] > 0 and not engine.starts
    assert len([job for job in items(source, "INGEST_JOB#") if job["status"] == "cancelled"]) == 25
    assert cleaner.advance(prepared.mapping, request)["status"] == "awaiting_iceberg_rewrite_and_retention"
    assert len([job for job in items(source, "INGEST_JOB#") if job["status"] == "cancelled"]) == 26


def test_missing_job_intent_blocks_erasure_and_lost_delete_response_is_idempotent(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    request = str(uuid.uuid4())
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    job_key = {"pk": "INGEST_JOB#" + job_id, "sk": "META"}
    original = source.store.control.get_item(Key=job_key)["Item"]
    source.store.control.delete_item(Key=job_key)
    with pytest.raises(PermissionError, match="missing_purge_job"):
        cleaner.advance(prepared.mapping, request)
    assert not engine.starts
    source.store.control.put_item(Item=original)
    engine.lose_start_once = True
    with pytest.raises(OSError):
        cleaner.advance(prepared.mapping, request)
    assert cleaner.advance(prepared.mapping, request)["status"] == "awaiting_iceberg_rewrite_and_retention"
    assert engine.starts == ["delete"]


def test_retryable_delete_failure_uses_a_new_bounded_query_token(proxy):  # noqa: F811
    source, prepared, job_id, engine = accepted(proxy)
    request = str(uuid.uuid4())
    cleaner = ProxyDeletion(source, engine, clock=lambda: EPOCH)
    cleaner.begin(prepared.mapping, request)
    cleaner.clock = lambda: EPOCH + LEASE_SECONDS + 1
    engine.transient_failures = 1
    assert cleaner.advance(prepared.mapping, request)["status"] == "retrying_delete"
    assert cleaner.advance(prepared.mapping, request)["status"] == "awaiting_iceberg_rewrite_and_retention"
    assert engine.starts == ["delete", "delete"]
