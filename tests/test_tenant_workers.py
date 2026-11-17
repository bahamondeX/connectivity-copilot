import copy
import time
import uuid
from unittest.mock import Mock

import pytest
from tenant_workers import Lake, TenantJobs

from copilot.tenant_queries import cache_key, evidence_key


class MemoryLake:
    def __init__(self):
        self.values = {}

    def read(self, key):
        return copy.deepcopy(self.values.get(key))

    def put(self, key, value):
        self.values[key] = copy.deepcopy(value)

    def purge(self, prefix):
        self.values = {k: v for k, v in self.values.items() if not k.startswith(prefix)}


def setup_job(store, principal):
    host = store.create_host(principal, "https://oscarbahamonde.com/")
    payload = store.claim_probe(host, int(time.time()))
    return host, payload


def measured():
    return dict(
        status="ok",
        error=None,
        http_status=200,
        selected_ip="1.1.1.1",
        dns_ms=1.0,
        tcp_ms=2.0,
        tls_ms=3.0,
        post_tls_ttfb_ms=4.0,
        transfer_ms=5.0,
        total_ms=14.0,
        end_to_end_ms=15.0,
        final_url="https://oscarbahamonde.com/",
        redirect_count=0,
    )


def test_worker_uses_only_persisted_job_and_checks_ownership(store, tenants):
    a, b = tenants
    host, payload = setup_job(store, a)
    jobs = TenantJobs(store, MemoryLake(), Mock(), probe=Mock())
    with pytest.raises(ValueError, match="Only server"):
        jobs.run({"job_id": payload["job_id"], "user_id": b.user_id})
    key = {"pk": "JOB#" + payload["job_id"], "sk": "META"}
    store.control.update_item(
        Key=key, UpdateExpression="SET user_id = :b", ExpressionAttributeValues={":b": b.user_id}
    )
    with pytest.raises(ValueError, match="identity mismatch"):
        jobs.run({"job_id": payload["job_id"]})
    jobs.probe.assert_not_called()


def test_unverified_host_passive_once_and_durable_raw_reused(store, tenants):
    a, b = tenants
    host, payload = setup_job(store, a)
    lake, analytics = MemoryLake(), Mock()
    q = str(uuid.uuid4())
    analytics.read.return_value = (q, {}, [])
    probe = Mock(return_value=measured())
    jobs = TenantJobs(store, lake, analytics, probe=probe)
    # Simulate a transient Athena error after raw observation was saved.
    analytics.merge.side_effect = [RuntimeError("transient"), None]
    with pytest.raises(RuntimeError):
        jobs.run({"job_id": payload["job_id"]})
    jobs.run({"job_id": payload["job_id"]})
    assert jobs.run({"job_id": payload["job_id"]})["status"] == "duplicate"
    probe.assert_called_once_with(host["url"], {"oscarbahamonde.com"}, follow=False)
    assert len(lake.values[evidence_key(a, q)]["items"]) == 0
    assert not any(b.user_id in key for key in lake.values)
    assert all(call.args[0].user_id == a.user_id for call in analytics.merge.call_args_list)


def test_expired_verification_does_not_enable_redirects(store, tenants):
    a, _ = tenants
    host, payload = setup_job(store, a)
    proof = {"status": "verified", "expires_at": int(time.time()) - 1}
    store.hosts.update_item(
        Key={"user_id": a.user_id, "host_id": host["host_id"]},
        UpdateExpression="SET verification = :proof",
        ExpressionAttributeValues={":proof": proof},
    )
    analytics = Mock()
    analytics.read.return_value = (str(uuid.uuid4()), {}, [])
    probe = Mock(return_value=measured())
    TenantJobs(store, MemoryLake(), analytics, probe=probe).run({"job_id": payload["job_id"]})
    assert probe.call_count == 1 and probe.call_args.kwargs["follow"] is False


def test_paused_revoked_changed_or_stale_jobs_make_no_network_request(store, tenants):
    a, _ = tenants
    host, payload = setup_job(store, a)
    probe = Mock()
    jobs = TenantJobs(store, MemoryLake(), Mock(), probe=probe)
    jobs.run({"job_id": payload["job_id"]}, now=int(time.time()) + 301)
    host = store.get_host(a, host["host_id"])
    payload = store.claim_probe(host, int(time.time()) + 600)
    store.replace_host(a, host["host_id"], {"url": "https://voz.oscarbahamonde.com/"})
    jobs.run({"job_id": payload["job_id"]})
    host = store.get_host(a, host["host_id"])
    payload = store.claim_probe(host, int(time.time()) + 1200)
    store.users.update_item(
        Key={"user_id": a.user_id},
        UpdateExpression="SET enabled = :no",
        ExpressionAttributeValues={":no": False},
    )
    assert jobs.run({"job_id": payload["job_id"]})["status"] == "cancelled"
    probe.assert_not_called()


def test_snapshot_rejects_foreign_rows_instead_of_publishing(store, tenants):
    a, b = tenants
    analytics = Mock()
    analytics.read.return_value = (str(uuid.uuid4()), {}, [{"user_id": b.user_id, "scope": "tenant"}])
    lake = MemoryLake()
    with pytest.raises(ValueError, match="tenant boundary"):
        TenantJobs(store, lake, analytics).snapshot(a)
    assert not lake.values


def test_purge_removes_own_versions_and_keeps_foreign_tenant(store, tenants):
    a, b = tenants
    host = store.create_host(a, "https://oscarbahamonde.com/")
    lake = MemoryLake()
    for user in [a, b]:
        for kind in ["tenant-raw", "tenant-cache", "tenant-evidence"]:
            lake.put(f"{kind}/{user.user_id}/{host['host_id']}/data", {"user_id": user.user_id})
    removed = store.delete_host(a, host["host_id"])
    jobs = TenantJobs(store, lake, Mock())
    jobs.run({"job_id": removed["purge_job_id"]})
    assert len(lake.values) == 3 and all(b.user_id in key for key in lake.values)
    assert jobs.analytics.purge.call_args.args[0].user_id == a.user_id
    assert jobs.analytics.purge.call_args.args[1] == host["host_id"]


def test_s3_purge_removes_versions_and_delete_markers_in_scoped_prefix():
    s3 = Mock()
    owner = str(uuid.uuid4())
    prefix = f"tenant-evidence/{owner}/"
    s3.get_paginator.return_value.paginate.return_value = [
        {
            "Versions": [{"Key": prefix + "data", "VersionId": "1"}],
            "DeleteMarkers": [{"Key": prefix + "data", "VersionId": "2"}],
        }
    ]
    Lake(s3, "lake").purge(prefix)
    assert len(s3.delete_objects.call_args.kwargs["Delete"]["Objects"]) == 2
    for invalid in ["warehouse/", "tenant-evidence/", f"tenant-evidence/{owner}"]:
        with pytest.raises(ValueError):
            Lake(s3, "lake").purge(invalid)


def test_analysis_retry_reuses_persisted_result_and_same_query(store, tenants):
    a, _ = tenants
    q = str(uuid.uuid4())
    lake = MemoryLake()
    lake.put(cache_key(a, "measurements"), {"user_id": a.user_id, "query_id": q})
    lake.put(cache_key(a, "overview"), {"user_id": a.user_id, "diagnosis": {"query_id": q}, "agent": None})
    payload = store.reserve_analysis(a, str(uuid.uuid4()))
    agent = Mock(return_value={"status": "ok", "evidence_query_id": q})
    jobs = TenantJobs(store, lake, Mock(), agent=agent)
    # Model output is saved before final DynamoDB completion; retry must reuse it.
    original = jobs.complete
    jobs.complete = Mock(side_effect=RuntimeError("DynamoDB interruption"))
    with pytest.raises(RuntimeError):
        jobs.run({"job_id": payload["job_id"]})
    jobs.complete = original
    jobs.run({"job_id": payload["job_id"]})
    agent.assert_called_once()
    assert lake.values[cache_key(a, "overview")]["agent"]["evidence_query_id"] == q


def test_outbox_dispatch_recovers_interrupted_send_and_is_slot_idempotent(store, tenants, monkeypatch):
    from boto3.dynamodb.conditions import Key

    a, _ = tenants
    # Production has this sparse outbox index; Moto exercises real SDK transforms.
    store.client.update_table(
        TableName=store.control.name,
        AttributeDefinitions=[
            {"AttributeName": "dispatch_state", "AttributeType": "S"},
            {"AttributeName": "created_epoch", "AttributeType": "N"},
        ],
        GlobalSecondaryIndexUpdates=[
            {
                "Create": {
                    "IndexName": "PendingJobs",
                    "KeySchema": [
                        {"AttributeName": "dispatch_state", "KeyType": "HASH"},
                        {"AttributeName": "created_epoch", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            }
        ],
    )
    monkeypatch.setenv("JOBS_QUEUE_URL", "queue")
    host = store.create_host(a, "https://oscarbahamonde.com/")
    queue = Mock()
    queue.send_message.side_effect = RuntimeError("network interruption")
    jobs = TenantJobs(store, MemoryLake(), Mock(), queue=queue)
    now = int(time.time())
    with pytest.raises(RuntimeError):
        jobs.dispatch(now)
    pending = store.control.query(
        IndexName="PendingJobs", KeyConditionExpression=Key("dispatch_state").eq("pending")
    )["Items"]
    assert len(pending) == 1
    queue.send_message.side_effect = None
    assert jobs.dispatch(now)["dispatched"] == 1
    payload = __import__("json").loads(queue.send_message.call_args.kwargs["MessageBody"])
    assert set(payload) == {"job_id"}
    assert payload["job_id"] == pending[0]["payload"]["job_id"]
    assert jobs.dispatch(now)["dispatched"] == 0
    assert jobs.dispatch(now + 300)["dispatched"] == 1
    assert store.get_host(a, host["host_id"])["last_slot"] == (now + 300) // 300


def test_signed_tool_cannot_read_foreign_query_or_accept_sql_or_tenant(store, tenants, monkeypatch):
    import tenant_workers
    from test_service_tokens import Kms

    from copilot.service_tokens import mint

    a, b = tenants
    own = store.create_host(a, "https://oscarbahamonde.com/")
    foreign = store.create_host(b, "https://voz.oscarbahamonde.com/")
    lake = MemoryLake()
    qa, qb = str(uuid.uuid4()), str(uuid.uuid4())
    for principal, host, query in [(a, own, qa), (b, foreign, qb)]:
        lake.put(
            evidence_key(principal, query),
            {
                "user_id": principal.user_id,
                "query_id": query,
                "host_ids": [host["host_id"]],
                "items": [],
                "facts": [],
                "statistics": {},
                "window_hours": 24,
                "generated_at": "now",
                "window_start": "start",
                "window_end": "end",
                "truncated_possible": False,
            },
        )
    jobs = TenantJobs(store, lake, Mock())
    kms = Kms()
    monkeypatch.setattr(tenant_workers, "runtime", lambda: jobs)
    monkeypatch.setattr(tenant_workers.boto3, "client", lambda *args, **kwargs: kms)
    monkeypatch.setenv("SERVICE_KEY_ARN", "key")
    context = mint(a, str(uuid.uuid4()), "key", kms)
    assert tenant_workers.tool({"service_context": context, "query_id": qa}, None)["query_id"] == qa
    with pytest.raises(ValueError, match="unavailable"):
        tenant_workers.tool({"service_context": context, "query_id": qb}, None)
    for extra in [{"user_id": b.user_id}, {"sql": f"SELECT * FROM {b.user_id}"}]:
        with pytest.raises(ValueError, match="only signed"):
            tenant_workers.tool({"service_context": context, "query_id": qa, **extra}, None)
    jobs.analytics.read.assert_not_called()
    store.delete_host(a, own["host_id"])
    with pytest.raises(ValueError, match="removed host"):
        tenant_workers.tool({"service_context": context, "query_id": qa}, None)


def test_retention_never_purges_legacy_before_cutover_or_for_a_live_owner(store, tenants, monkeypatch):
    import tenant_workers

    a, _ = tenants
    lake, analytics = Mock(), Mock()
    analytics.execute.return_value = ("query", {})
    jobs = TenantJobs(store, lake, analytics)
    monkeypatch.setattr(tenant_workers, "runtime", lambda: jobs)
    store.control.put_item(
        Item={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION", "user_id": a.user_id, "state": "copied_not_cutover"}
    )
    tenant_workers.maintenance({}, None)
    assert analytics.execute.call_count == 2
    assert not any(
        "connectivity_copilot.measurements" in call.args[0] for call in analytics.execute.call_args_list
    )
    analytics.reset_mock()
    store.control.update_item(
        Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={":s": "cutover"},
    )
    tenant_workers.maintenance({}, None)
    assert analytics.execute.call_count == 4
    legacy_delete = analytics.execute.call_args_list[2].args[0]
    assert (
        legacy_delete
        == "DELETE FROM connectivity_copilot.measurements WHERE observed_at < current_timestamp - INTERVAL '30' DAY"
    )
    lake.purge_legacy.assert_not_called()


def test_deleted_original_owner_triggers_only_closed_legacy_cleanup(store, tenants, monkeypatch):
    import tenant_workers

    a, b = tenants
    store.control.put_item(
        Item={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION", "user_id": a.user_id, "state": "cutover"}
    )
    store.delete_user(b)
    lake, analytics = Mock(), Mock()
    analytics.execute.return_value = ("query", {})
    monkeypatch.setattr(tenant_workers, "runtime", lambda: TenantJobs(store, lake, analytics))
    tenant_workers.maintenance({}, None)
    lake.purge_legacy.assert_not_called()  # deleting a different tenant cannot erase original history
    store.delete_user(a)
    tenant_workers.maintenance({}, None)
    assert [call.args[0] for call in lake.purge_legacy.call_args_list] == [
        "raw/measurements/",
        "evidence/",
        "public/",
    ]
    assert any(
        call.args[0] == "DELETE FROM connectivity_copilot.measurements"
        for call in analytics.execute.call_args_list
    )
    with pytest.raises(ValueError):
        Lake(Mock(), "lake").purge_legacy("artifacts/")
