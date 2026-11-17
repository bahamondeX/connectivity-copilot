"""Local AWS simulations, not live DynamoDB/S3 isolation or IAM evidence."""

import copy
import hashlib
import json
import secrets
import uuid
from dataclasses import asdict, replace

import boto3
import pytest
from botocore.config import Config

from copilot.proxy_events import NamespaceMapping
from copilot.proxy_ingest import BatchConflict, IngressQuotaExceeded, accept_batch, prepare_batch
from copilot.proxy_store import IngressLimits, ProxyStore, mapping_hash
from tests.test_proxy_events import BATCH, NOW, NS, event
from tests.test_proxy_ingest import proposal

EPOCH = int(NOW.timestamp())
BUCKET = "connectivity-local-proxy-tests"


class LocalTestToken(str):
    def __repr__(self):
        return "'<ephemeral local test token>'"


@pytest.fixture
def proxy(store, tenants):
    owner, _ = tenants
    host = store.create_host(owner, "https://example.com/")
    host["verification"] = {"status": "verified", "expires_at": EPOCH + 86400}
    store.hosts.put_item(Item=host)
    mapping = NamespaceMapping(
        owner.user_id, NS, host["host_id"], event()["route_id"], event()["upstream_id"]
    )
    token_id = str(uuid.uuid4())
    token = f"cc_ingest_v1.{token_id}.{secrets.token_urlsafe(32)}"
    store.control.put_item(
        Item={
            "pk": "INGEST_NS#" + NS,
            "sk": "META",
            "mapping": asdict(mapping),
            "mapping_hash": mapping_hash(mapping),
            "host_config_version": int(host["config_version"]),
            "enabled": True,
            "deleted": False,
        }
    )
    store.control.put_item(
        Item={
            "pk": "INGEST_TOKEN#" + token_id,
            "sk": "META",
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "user_id": owner.user_id,
            "namespace_id": NS,
            "scope": "proxy:ingest",
            "enabled": True,
            "deleted": False,
            "expires_at": EPOCH + 86400,
        }
    )
    s3 = boto3.client("s3", region_name="us-east-1", config=Config(retries={"total_max_attempts": 1}))
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    sink = ProxyStore(store, s3, BUCKET, clock=lambda: EPOCH)
    return sink, LocalTestToken(token)


def batch(sink, token, events=None, batch_id=BATCH):
    grant = sink.authorize(token)
    payload = json.loads(proposal(events or [event()]))
    payload["batch_id"] = batch_id
    return prepare_batch(
        json.dumps(payload).encode(), "application/json", grant.mapping, now=NOW, grant=grant
    )


def items(sink, prefix):
    return [i for i in sink.store.control.scan()["Items"] if i["pk"].startswith(prefix)]


def objects(sink):
    return sink.s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])


def test_durable_receipt_and_outbox_are_atomic_and_retry_never_spends_twice(proxy):
    sink, token = proxy
    prepared = batch(sink, token)
    first = accept_batch(prepared, sink)
    assert accept_batch(prepared, sink) == first
    assert len(items(sink, "INGEST_JOB#")) == 1
    assert len(objects(sink)) == 2  # one event plus one batch manifest
    costs = [i for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")]
    assert len(costs) == 2 and all(i["used_microusd"] == 2000 for i in costs)
    assert sink.read_accepted(prepared.grant, BATCH) == list(prepared.rows)
    job = items(sink, "INGEST_JOB#")[0]
    assert job["dispatch_state"] == "proxy_pending" and job["status"] == "queued"


def test_same_event_in_new_batch_reuses_one_immutable_event_object(proxy):
    sink, token = proxy
    first = batch(sink, token)
    accept_batch(first, sink)
    second = batch(sink, token, batch_id=str(uuid.uuid4()))
    accept_batch(second, sink)
    assert len(objects(sink)) == 3 and len(items(sink, "INGEST_JOB#")) == 2
    assert sink.read_accepted(second.grant, second.batch_id) == list(first.rows)


@pytest.mark.parametrize("new_batch", [False, True])
def test_conflicting_event_or_batch_cannot_overwrite_accepted_content(proxy, new_batch):
    sink, token = proxy
    first = batch(sink, token)
    accept_batch(first, sink)
    changed = event()
    changed["duration_ms"] += 1
    with pytest.raises(BatchConflict):
        accept_batch(batch(sink, token, [changed], str(uuid.uuid4()) if new_batch else BATCH), sink)
    assert sink.read_accepted(first.grant, BATCH) == list(first.rows)
    assert len(items(sink, "INGEST_JOB#")) == 1


def test_crash_after_objects_before_commit_is_recovered_without_duplicate_versions(proxy, monkeypatch):
    sink, token = proxy
    prepared = batch(sink, token)
    original = sink.store.transact

    def crash(*, TransactItems):
        if any(
            action.get("Put", {}).get("Item", {}).get("sk", "").startswith("BATCH#")
            for action in TransactItems
        ):
            raise OSError("simulated crash before transaction")
        return original(TransactItems=TransactItems)

    monkeypatch.setattr(sink.store, "transact", crash)
    with pytest.raises(OSError):
        accept_batch(prepared, sink)
    assert len(objects(sink)) == 2 and not items(sink, "INGEST_JOB#")
    assert all(
        i["used_microusd"] == 2000 for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")
    )
    monkeypatch.setattr(sink.store, "transact", original)
    accept_batch(prepared, sink)
    assert len(sink.s3.list_object_versions(Bucket=BUCKET)["Versions"]) == 2
    assert len(items(sink, "INGEST_JOB#")) == 1


def test_lost_commit_response_can_be_retried_from_persisted_receipt(proxy, monkeypatch):
    sink, token = proxy
    prepared = batch(sink, token)
    original = sink.store.transact

    def lose_response(*, TransactItems):
        result = original(TransactItems=TransactItems)
        if any(
            action.get("Put", {}).get("Item", {}).get("sk", "").startswith("BATCH#")
            for action in TransactItems
        ):
            raise OSError("response lost after successful commit")
        return result

    monkeypatch.setattr(sink.store, "transact", lose_response)
    with pytest.raises(OSError):
        accept_batch(prepared, sink)
    monkeypatch.setattr(sink.store, "transact", original)
    assert accept_batch(prepared, sink)[0] == 200
    assert len(items(sink, "INGEST_JOB#")) == 1


@pytest.mark.parametrize("kind", ["token", "namespace", "host", "user", "pause", "proof_expired"])
def test_revocation_between_upload_and_commit_has_no_ack_and_keeps_reservation(proxy, monkeypatch, kind):
    sink, token = proxy
    prepared = batch(sink, token)
    original = sink._put_immutable

    def revoke_after_put(key, value):
        result = original(key, value)
        if "/batches/" in key:
            grant = prepared.grant
            if kind == "pause":
                sink.store.control.put_item(Item={"pk": "SYSTEM", "sk": "SETTINGS", "paused": True})
            else:
                table, item_key = {
                    "token": (sink.store.control, {"pk": "INGEST_TOKEN#" + grant.token_id, "sk": "META"}),
                    "namespace": (sink.store.control, {"pk": "INGEST_NS#" + NS, "sk": "META"}),
                    "host": (
                        sink.store.hosts,
                        {"user_id": grant.mapping.user_id, "host_id": grant.mapping.host_id},
                    ),
                    "proof_expired": (
                        sink.store.hosts,
                        {"user_id": grant.mapping.user_id, "host_id": grant.mapping.host_id},
                    ),
                    "user": (sink.store.users, {"user_id": grant.mapping.user_id}),
                }[kind]
                item = table.get_item(Key=item_key)["Item"]
                if kind == "proof_expired":
                    item["verification"]["expires_at"] = EPOCH - 1
                else:
                    item["enabled"] = False
                table.put_item(Item=item)
        return result

    monkeypatch.setattr(sink, "_put_immutable", revoke_after_put)
    with pytest.raises(PermissionError):
        accept_batch(prepared, sink)
    assert not items(sink, "INGEST_JOB#")
    costs = [i for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")]
    assert len(costs) == 2 and all(i["used_microusd"] == 2000 for i in costs)


def test_foreign_namespace_grant_and_source_identity_cannot_read_other_data(proxy):
    sink, token = proxy
    prepared = batch(sink, token)
    accept_batch(prepared, sink)
    foreign = replace(prepared.grant, mapping=replace(prepared.mapping, namespace_id=str(uuid.uuid4())))
    with pytest.raises(PermissionError):
        sink.read_accepted(foreign, BATCH)
    tampered_row = copy.deepcopy(prepared.rows[0])
    tampered_row["user_id"] = str(uuid.uuid4())
    with pytest.raises(PermissionError, match="row_identity_mismatch"):
        sink.persist(replace(prepared, batch_id=str(uuid.uuid4()), rows=(tampered_row,)))


def test_atomic_byte_quota_rolls_back_cost_and_job_updates(proxy):
    sink, token = proxy
    sink.limits = IngressLimits(user_bytes=1)
    with pytest.raises(IngressQuotaExceeded):
        accept_batch(batch(sink, token), sink)
    assert not items(sink, "INGEST_JOB#")
    assert not objects(sink)
    assert not [i for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")]


def test_batch_quota_failure_does_not_charge_another_cost_reservation(proxy):
    sink, token = proxy
    sink.limits = IngressLimits(user_batches=1)
    accept_batch(batch(sink, token), sink)
    with pytest.raises(IngressQuotaExceeded):
        accept_batch(batch(sink, token, batch_id=str(uuid.uuid4())), sink)
    assert len(items(sink, "INGEST_JOB#")) == 1
    costs = [i for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")]
    assert all(i["used_microusd"] == 2000 for i in costs)


def test_unversioned_storage_never_receives_success_ack(proxy):
    sink, token = proxy
    sink.s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Suspended"})
    with pytest.raises(OSError, match="versioned_storage_required"):
        accept_batch(batch(sink, token), sink)
    assert not items(sink, "INGEST_JOB#")


def test_stale_attempt_after_another_commit_reuses_receipt(proxy, monkeypatch):
    # Deliberately single-threaded: Moto is not concurrency safe. Real
    # simultaneous requests are tested separately with DynamoDB Local.
    sink, token = proxy
    prepared = batch(sink, token)
    original = sink.store.transact
    winner = []

    def another_attempt_wins(*, TransactItems):
        if not winner and any(
            action.get("Put", {}).get("Item", {}).get("sk", "").startswith("BATCH#")
            for action in TransactItems
        ):
            winner.append("running")
            winner[0] = accept_batch(prepared, sink)
        return original(TransactItems=TransactItems)

    monkeypatch.setattr(sink.store, "transact", another_attempt_wins)
    assert accept_batch(prepared, sink) == winner[0]
    assert len(items(sink, "INGEST_JOB#")) == 1
    costs = [i for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")]
    assert all(i["used_microusd"] == 2000 for i in costs)


def test_pending_retry_budget_blocks_more_s3_work_but_keeps_durable_state(proxy, monkeypatch):
    sink, token = proxy
    prepared = batch(sink, token)
    sink.limits = replace(sink.limits, pending_attempts=2)
    writes = []

    def unavailable(key, value):
        writes.append(key)
        raise OSError("storage temporarily unavailable")

    monkeypatch.setattr(sink, "_put_immutable", unavailable)
    for _ in range(2):
        with pytest.raises(OSError):
            sink.persist(prepared)
    with pytest.raises(IngressQuotaExceeded, match="ingress_retry_budget"):
        sink.persist(prepared)
    assert len(writes) == 2 and not items(sink, "INGEST_JOB#")


def test_token_request_rate_limit_is_atomic_and_does_not_write_s3(proxy):
    sink, token = proxy
    sink.limits = replace(sink.limits, token_requests_per_minute=2)
    sink.authorize(token)
    sink.authorize(token)
    with pytest.raises(IngressQuotaExceeded, match="ingress_rate"):
        sink.authorize(token)
    assert not objects(sink)


@pytest.mark.parametrize("kind", ["expired", "wrong_scope", "wrong_secret", "malformed"])
def test_token_checks_fail_closed_without_exposing_supplied_secret(proxy, kind):
    sink, token = proxy
    if kind == "malformed":
        token = "cc_ingest_v1." + "-" * 36 + "." + "a" * 43
    elif kind == "wrong_secret":
        token = token.rsplit(".", 1)[0] + "." + "a" * 43
    else:
        key = {"pk": "INGEST_TOKEN#" + token.split(".")[1], "sk": "META"}
        record = sink.store.control.get_item(Key=key)["Item"]
        record["scope" if kind == "wrong_scope" else "expires_at"] = (
            "admin" if kind == "wrong_scope" else EPOCH - 1
        )
        sink.store.control.put_item(Item=record)
    with pytest.raises(PermissionError) as result:
        sink.authorize(token)
    assert token not in str(result.value) and not objects(sink)


def test_version_pinned_recovery_reads_the_original_after_current_version_changes(proxy):
    sink, token = proxy
    prepared = batch(sink, token)
    sink.persist(prepared)
    key = next(obj["Key"] for obj in objects(sink) if "/events/" in obj["Key"])
    sink.s3.put_object(Bucket=BUCKET, Key=key, Body=b"unrelated replacement")
    assert sink.read_accepted(prepared.grant, BATCH) == list(prepared.rows)


def test_partial_s3_failure_resumes_without_duplicate_objects_or_cost(proxy, monkeypatch):
    sink, token = proxy
    second = event()
    second["event_id"] = str(uuid.uuid4())
    prepared = batch(sink, token, [event(), second])
    original = sink._put_immutable
    writes = []

    def fail_second(key, value):
        writes.append(key)
        if len(writes) == 2:
            raise OSError("simulated partial upload")
        return original(key, value)

    monkeypatch.setattr(sink, "_put_immutable", fail_second)
    with pytest.raises(OSError):
        sink.persist(prepared)
    assert len(objects(sink)) == 1 and not items(sink, "INGEST_JOB#")
    monkeypatch.setattr(sink, "_put_immutable", original)
    sink.persist(prepared)
    assert len(sink.s3.list_object_versions(Bucket=BUCKET)["Versions"]) == 3
    assert len(sink.read_accepted(prepared.grant, BATCH)) == 2
    assert all(
        i["used_microusd"] == 2000 for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")
    )


def test_lost_admission_response_recovers_without_s3_work_or_another_charge(proxy, monkeypatch):
    sink, token = proxy
    prepared = batch(sink, token)
    original = sink.store.transact

    def lose_response(*, TransactItems):
        result = original(TransactItems=TransactItems)
        if any(
            action.get("Put", {}).get("Item", {}).get("sk", "").startswith("ADMISSION#")
            for action in TransactItems
        ):
            raise OSError("lost admission response")
        return result

    monkeypatch.setattr(sink.store, "transact", lose_response)
    with pytest.raises(OSError):
        sink.persist(prepared)
    assert not objects(sink)
    monkeypatch.setattr(sink.store, "transact", original)
    sink.persist(prepared)
    assert len(items(sink, "INGEST_JOB#")) == 1
    assert all(
        i["used_microusd"] == 2000 for i in sink.store.control.scan()["Items"] if i["sk"].startswith("COST#")
    )


def test_pending_outbox_survives_restart_and_is_not_selected_by_legacy_worker(proxy):
    from boto3.dynamodb.conditions import Key

    sink, token = proxy
    prepared = batch(sink, token)
    sink.persist(prepared)
    sink.store.control.update(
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
    restarted = ProxyStore(sink.store, sink.s3, BUCKET, clock=lambda: EPOCH)
    pending = list(restarted.pending_jobs())
    assert len(pending) == 1 and pending[0]["batch_id"] == BATCH
    legacy = sink.store.control.query(
        IndexName="PendingJobs", KeyConditionExpression=Key("dispatch_state").eq("pending")
    )
    assert not legacy["Items"]


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_invalid_server_limits_are_rejected(value):
    with pytest.raises(ValueError, match="invalid_ingress_limits"):
        IngressLimits(user_batches=value)


def test_old_namespace_token_cannot_follow_a_reverified_host_generation(proxy):
    sink, token = proxy
    prepared = batch(sink, token)
    key = {"user_id": prepared.mapping.user_id, "host_id": prepared.mapping.host_id}
    sink.store.hosts.update_item(
        Key=key, UpdateExpression="SET config_version=:next", ExpressionAttributeValues={":next": 2}
    )
    # Proof is still valid, as if a changed URL had been verified again. The
    # original namespace generation is nevertheless immutable and cannot move.
    with pytest.raises(PermissionError):
        sink.authorize(token)
    with pytest.raises(PermissionError):
        sink.persist(prepared)


def test_missing_namespace_host_pin_is_not_treated_as_current_host(proxy):
    sink, token = proxy
    sink.store.control.update_item(
        Key={"pk": "INGEST_NS#" + NS, "sk": "META"}, UpdateExpression="REMOVE host_config_version"
    )
    with pytest.raises(PermissionError, match="namespace_host_version_unpinned"):
        sink.authorize(token)
