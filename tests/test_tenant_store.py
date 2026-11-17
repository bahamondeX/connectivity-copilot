import uuid

import pytest

from copilot.identity import Principal
from copilot.tenant_store import QuotaExceeded


def test_foreign_host_id_never_addresses_another_tenants_partition(store, tenants):
    a, b = tenants
    host = store.create_host(a, "https://example.com/")
    assert len(store.list_hosts(a)) == 1 and store.list_hosts(b) == []
    for action in [
        lambda: store.get_host(b, host["host_id"]),
        lambda: store.replace_host(b, host["host_id"], {"label": "stolen"}),
        lambda: store.delete_host(b, host["host_id"]),
    ]:
        with pytest.raises(LookupError):
            action()
    assert store.get_host(a, host["host_id"])["label"] == ""


def test_atomic_host_quota_and_failed_create_does_not_increment(store, tenants):
    a, _ = tenants
    for i in range(3):
        store.create_host(a, f"https://example.com/{i}")
    with pytest.raises(QuotaExceeded):
        store.create_host(a, "https://example.com/four")
    assert store.profile(a)["host_count"] == 3 and len(store.list_hosts(a)) == 3
    host = store.list_hosts(a)[0]
    store.delete_host(a, host["host_id"])
    store.create_host(a, "https://example.com/replacement")
    assert store.profile(a)["host_count"] == 3


def test_minimum_interval_and_proof_cannot_be_spoofed(store, tenants):
    a, _ = tenants
    for value in [299, True, "300"]:
        with pytest.raises(ValueError):
            store.create_host(a, "https://example.com/", interval_seconds=value)
    host = store.create_host(a, "https://example.com/")
    for field in ["user_id", "verification", "bootstrap_approved", "probe_profile"]:
        with pytest.raises(ValueError):
            store.replace_host(a, host["host_id"], {field: "attacker"})
    with pytest.raises(store.client.exceptions.ConditionalCheckFailedException):
        store.mark_verified(a, host["host_id"], "wrong-token", "dns_txt")
    verified = store.mark_verified(a, host["host_id"], host["verification"]["token"], "dns_txt")
    assert verified["verification"]["status"] == "verified"
    updated = store.replace_host(a, host["host_id"], {"url": "https://other.example/"})
    assert updated["verification"]["status"] == "unverified"


def test_retry_one_slot_is_deduped_but_next_slot_is_new(store, tenants):
    a, _ = tenants
    host = store.create_host(a, "https://example.com/")
    first = store.claim_probe(host, 1800)
    assert first is not None and store.claim_probe(host, 1800) is None
    assert store.claim_probe(host, 2099) is None
    later = store.claim_probe(store.get_host(a, host["host_id"]), 2100)
    assert later and later["job_id"] != first["job_id"]


def test_analysis_quota_is_per_user_day_and_request_is_idempotent(store, tenants):
    a, b = tenants
    request = str(uuid.uuid4())
    first = store.reserve_analysis(a, request, 100000)
    retry = store.reserve_analysis(a, request, 100000)
    assert first["job_id"] == retry["job_id"] and retry["duplicate"]
    store.reserve_analysis(a, str(uuid.uuid4()), 100000)
    with pytest.raises(QuotaExceeded):
        store.reserve_analysis(a, str(uuid.uuid4()), 100000)
    assert store.reserve_analysis(b, request, 100000)["job_id"] != first["job_id"]
    assert store.reserve_analysis(a, str(uuid.uuid4()), 200000)


def test_pause_blocks_dispatch_and_analysis_and_tombstone_blocks_recreation(store, tenants):
    a, _ = tenants
    host = store.create_host(a, "https://example.com/")
    store.control.put_item(Item={"pk": "SYSTEM", "sk": "SETTINGS", "paused": True})
    with pytest.raises(PermissionError):
        store.claim_probe(host, 1800)
    with pytest.raises(PermissionError):
        store.reserve_analysis(a, str(uuid.uuid4()))
    profile = store.profile(a)
    profile["deleted"] = True
    store.users.put_item(Item=profile)
    with pytest.raises(PermissionError):
        store.ensure_user(a)


def test_global_ten_user_limit(store):
    for _ in range(10):
        store.ensure_user(Principal(str(uuid.uuid4()), "owner@example.invalid"))
    with pytest.raises(QuotaExceeded):
        store.ensure_user(Principal(str(uuid.uuid4()), "next@example.invalid"))


def test_daily_estimated_cost_limit_is_atomic_with_job_creation(store, tenants, monkeypatch):
    a, b = tenants
    monkeypatch.setenv("GLOBAL_DAILY_BUDGET_MICROUSD", "500")
    first = store.create_host(a, "https://oscarbahamonde.com/")
    second = store.create_host(b, "https://voz.oscarbahamonde.com/")
    assert store.claim_probe(first, 1800000000)
    assert store.claim_probe(second, 1800000000) is None
    # Exhaustion does not advance the blocked host or create an unbudgeted job.
    assert store.get_host(b, second["host_id"])["next_due_at"] == 0
    assert len(store.control.scan()["Items"]) == 4  # global users, two cost counters, one job


def test_api_rate_limits_reset_by_minute_and_never_charge_another_tenant(store, tenants):
    a, b = tenants
    from copilot.tenant_store import QuotaExceeded

    for _ in range(10):
        store.consume_api_request(a, write=True, now=1800000000)
    with pytest.raises(QuotaExceeded):
        store.consume_api_request(a, write=True, now=1800000000)
    store.consume_api_request(b, write=True, now=1800000000)
    store.consume_api_request(a, write=True, now=1800000060)


def test_host_listing_paginates_past_deleted_history(store, tenants, monkeypatch):
    from unittest.mock import Mock

    a, _ = tenants
    query = Mock(
        side_effect=[
            {
                "Items": [{"user_id": a.user_id, "host_id": "old", "deleted": True}],
                "LastEvaluatedKey": {"user_id": a.user_id, "host_id": "old"},
            },
            {"Items": [{"user_id": a.user_id, "host_id": "active", "deleted": False}]},
        ]
    )
    monkeypatch.setattr(store.hosts, "query", query)
    assert [host["host_id"] for host in store.list_hosts(a)] == ["active"]
    assert query.call_count == 2
    assert query.call_args.kwargs["ExclusiveStartKey"] == {"user_id": a.user_id, "host_id": "old"}
