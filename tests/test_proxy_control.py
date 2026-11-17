"""Local DynamoDB/S3 simulations; no assertion of deployed IAM or live auth."""

import json
import uuid

import boto3
import pytest

from copilot.proxy_control import ProxyControl, ProxyControlConflict, ProxyControlQuota, TokenAlreadyIssued
from copilot.proxy_store import ProxyStore
from tests.test_proxy_events import NOW

EPOCH = int(NOW.timestamp())


@pytest.fixture
def management(store, tenants):
    owner, other = tenants
    host = store.create_host(owner, "https://example.com/")
    host["verification"] = {"status": "verified", "expires_at": EPOCH + 86400}
    store.hosts.put_item(Item=host)
    s3 = boto3.client("s3", region_name="us-east-1")
    control = ProxyControl(ProxyStore(store, s3, "unused-local", clock=lambda: EPOCH), clock=lambda: EPOCH)
    return control, owner, other, host


def create(control, owner, host, request=None):
    return control.create_namespace(
        owner, host["host_id"], "route-a", idempotency_key=request or str(uuid.uuid4())
    )


def issue(control, owner, namespace, **kwargs):
    return control.issue_token(owner, namespace["namespace_id"], idempotency_key=str(uuid.uuid4()), **kwargs)


def test_namespace_owner_index_quota_idempotency_and_pin(management):
    control, owner, other, host = management
    request = str(uuid.uuid4())
    ns = create(control, owner, host, request)
    assert create(control, owner, host, request) == ns
    assert control.owned_namespaces(owner.user_id)[0]["host_id"] == host["host_id"]
    assert control.list_namespaces(other) == []
    with pytest.raises(LookupError):
        control.list_tokens(other, ns["namespace_id"])
    create(control, owner, host)
    create(control, owner, host)
    with pytest.raises(ProxyControlQuota):
        create(control, owner, host)
    assert len(control.list_namespaces(owner)) == 3
    host["config_version"] += 1
    control.store.hosts.put_item(Item=host)
    with pytest.raises(ProxyControlConflict):
        create(control, owner, host, request)
    with pytest.raises(ProxyControlConflict):
        issue(control, owner, ns)


def test_token_secret_once_rotation_and_atomic_indexes(management):
    control, owner, other, host = management
    ns = create(control, owner, host)
    request = str(uuid.uuid4())
    first = control.issue_token(owner, ns["namespace_id"], idempotency_key=request)
    assert control.source.authorize(first["token"]).mapping.user_id == owner.user_id
    with pytest.raises(TokenAlreadyIssued):
        control.issue_token(owner, ns["namespace_id"], idempotency_key=request)
    with pytest.raises(ProxyControlConflict):
        control.issue_token(owner, ns["namespace_id"], ttl_seconds=3600, idempotency_key=request)
    stored = json.dumps(control.store.control.scan()["Items"], default=str)
    assert first["token"] not in stored
    assert len(control.list_tokens(owner, ns["namespace_id"])) == 1
    for _ in range(3):
        issue(control, owner, ns)
    with pytest.raises(ProxyControlQuota):
        issue(control, owner, ns)
    rotated = issue(control, owner, ns, replace_token_id=first["token_id"])
    with pytest.raises(PermissionError):
        control.source.authorize(first["token"])
    assert control.source.authorize(rotated["token"])
    assert sum(t["status"] == "active" for t in control.list_tokens(owner, ns["namespace_id"])) == 4
    with pytest.raises(LookupError):
        control.revoke_token(other, ns["namespace_id"], rotated["token_id"])
    control.revoke_token(owner, ns["namespace_id"], rotated["token_id"])
    with pytest.raises(PermissionError):
        control.source.authorize(rotated["token"])
    issue(control, owner, ns)


def test_invalid_ttl_proof_and_revocation_outbox(management):
    control, owner, _, host = management
    ns = create(control, owner, host)
    token = issue(control, owner, ns)
    for invalid in [True, 0, 604801, "3600"]:
        with pytest.raises(ValueError):
            issue(control, owner, ns, ttl_seconds=invalid)
    result = control.disable_namespace(owner, ns["namespace_id"])
    assert control.disable_namespace(owner, ns["namespace_id"]) == result
    purge = control._read("INGEST_PURGE#" + result["request_id"])
    assert purge["dispatch_state"] == "proxy_purge_pending" and "ttl" not in purge
    assert int(purge["not_before"]) == EPOCH + 1020
    with pytest.raises(PermissionError):
        control.source.authorize(token["token"])
    assert control.list_namespaces(owner) == []
    assert len(control.owned_namespaces(owner.user_id, include_deleted=True)) == 1
    assert create(control, owner, host)
    host["verification"]["expires_at"] = EPOCH
    control.store.hosts.put_item(Item=host)
    with pytest.raises(PermissionError):
        create(control, owner, host)


def test_expiry_frees_slot_and_deleted_user_job_discovers_namespaces(management):
    control, owner, _, host = management
    ns = create(control, owner, host)
    token = issue(control, owner, ns, ttl_seconds=3600)
    for _ in range(3):
        issue(control, owner, ns, ttl_seconds=3600)
    control.clock = lambda: EPOCH + 3600
    control.source.clock = control.clock
    with pytest.raises(PermissionError):
        control.source.authorize(token["token"])
    assert issue(control, owner, ns)
    control.store.users.update_item(
        Key={"user_id": owner.user_id},
        UpdateExpression="SET deleted=:yes",
        ExpressionAttributeValues={":yes": True},
    )
    jobs = control.queue_owner_purges(owner.user_id, host["host_id"])
    assert len(jobs) == 1
    assert control.queue_owner_purges(owner.user_id) == jobs
    assert control._read("INGEST_NS#" + ns["namespace_id"])["deleted"] is True


def test_cancelled_token_transaction_leaves_no_secret_or_indexes(management, monkeypatch):
    control, owner, _, host = management
    ns = create(control, owner, host)
    before = control.store.control.scan()["Items"]

    def reject(**kwargs):
        raise control.store.client.exceptions.TransactionCanceledException(
            {"Error": {"Code": "TransactionCanceledException"}}, "TransactWriteItems"
        )

    monkeypatch.setattr(control.store, "transact", reject)
    with pytest.raises(ProxyControlConflict):
        issue(control, owner, ns)
    assert control.store.control.scan()["Items"] == before
