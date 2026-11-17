import copy
import uuid
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from tenant_api import make_app

from copilot.tenant_queries import cache_key, evidence_key


class MemoryCache:
    def __init__(self):
        self.values = {}

    def read(self, key):
        return copy.deepcopy(self.values.get(key))

    def invalidate(self, principal):
        for name in ["overview", "measurements", "diagnosis", "agent"]:
            self.values.pop(cache_key(principal, name), None)


@pytest.fixture
def api(store, tenants):
    a, b = tenants

    class Verifier:
        def verify(self, token):
            if token == "A":
                return a
            if token == "B":
                return b
            raise ValueError("Invalid token")

    cache = MemoryCache()
    queue = Mock()
    delete = Mock()
    return TestClient(make_app(store, Verifier(), cache, queue, delete)), cache, queue, delete


def auth(who="A"):
    return {"Authorization": "Bearer " + who}


@pytest.mark.parametrize(
    "route",
    [
        "/overview",
        "/measurements",
        "/diagnosis",
        "/agent",
        "/v1/me",
        "/v1/hosts",
        "/v1/overview",
        "/v1/measurements",
        "/v1/diagnosis",
        "/v1/agent",
        "/v1/openapi",
        "/v1/evidence/00000000-0000-4000-8000-000000000001",
    ],
)
def test_every_data_route_requires_identity(api, route):
    client, *_ = api
    assert client.get(route).status_code == 401
    assert client.get(route, headers=auth("forged")).status_code == 401


def test_foreign_host_rejected_by_get_patch_delete_and_verification(api, store, tenants):
    client, cache, queue, delete = api
    a, b = tenants
    host = store.create_host(b, "https://oscarbahamonde.com/")
    assert client.get("/v1/hosts", headers=auth()).json()["items"] == []
    assert (
        client.patch("/v1/hosts/" + host["host_id"], headers=auth(), json={"label": "stolen"}).status_code
        == 404
    )
    assert client.delete("/v1/hosts/" + host["host_id"], headers=auth()).status_code == 404
    with patch("tenant_api.request") as request:
        assert (
            client.post(
                "/v1/hosts/" + host["host_id"] + "/verify", headers=auth(), json={"method": "http_file"}
            ).status_code
            == 404
        )
        request.assert_not_called()
    queue.assert_not_called()


def test_foreign_evidence_id_and_cache_poisoning_do_not_leak(api, store, tenants):
    client, cache, *_ = api
    a, b = tenants
    q = str(uuid.uuid4())
    cache.values[evidence_key(b, q)] = {
        "user_id": b.user_id,
        "host_ids": [],
        "items": [{"private": "B only"}],
    }
    assert client.get("/v1/evidence/" + q, headers=auth()).status_code == 404
    cache.values[cache_key(a, "overview")] = {"user_id": b.user_id, "diagnosis": {"private": "B only"}}
    assert client.get("/v1/overview", headers=auth()).status_code == 503
    assert "B only" not in client.get("/v1/overview", headers=auth()).text


def test_tenant_and_active_profile_fields_cannot_be_supplied(api, store, tenants):
    client, *_ = api
    _, b = tenants
    for field, value in [
        ("user_id", b.user_id),
        ("verification", {"status": "verified"}),
        ("probe_profile", "nuclei"),
    ]:
        assert (
            client.post(
                "/v1/hosts", headers=auth(), json={"url": "https://oscarbahamonde.com/", field: value}
            ).status_code
            == 422
        )
    for url in ["http://169.254.169.254/", "https://[::1]/", "https://example.com/?password=x"]:
        assert client.post("/v1/hosts", headers=auth(), json={"url": url}).status_code == 422


def test_quota_and_idempotency_enforced_before_enqueue(api, store, tenants):
    client, cache, queue, *_ = api
    a, _ = tenants
    for i in range(3):
        assert (
            client.post(
                "/v1/hosts", headers=auth(), json={"url": f"https://oscarbahamonde.com/{i}"}
            ).status_code
            == 201
        )
    assert (
        client.post("/v1/hosts", headers=auth(), json={"url": "https://oscarbahamonde.com/four"}).status_code
        == 429
    )
    key = str(uuid.uuid4())
    first = client.post("/v1/analysis", headers={**auth(), "Idempotency-Key": key}, json={})
    repeat = client.post("/v1/analysis", headers={**auth(), "Idempotency-Key": key}, json={})
    assert first.status_code == repeat.status_code == 202
    assert first.json()["job_id"] == repeat.json()["job_id"] and repeat.json()["duplicate"]
    assert client.post("/v1/analysis", headers=auth(), json={}).status_code == 202
    assert client.post("/v1/analysis", headers=auth(), json={}).status_code == 429
    assert queue.call_count == 2
    assert (
        client.post(
            "/v1/analysis", headers=auth(), json={"user_id": a.user_id, "sql": "SELECT * FROM other"}
        ).status_code
        == 422
    )


def test_ownership_proof_uses_server_token_and_is_rate_limited(api, store, tenants):
    client, *_ = api
    a, _ = tenants
    host = store.create_host(a, "https://oscarbahamonde.com/")
    path = "/v1/hosts/" + host["host_id"] + "/verify"
    with patch("tenant_api.request", return_value={"token_match": True}) as request:
        response = client.post(path, headers=auth(), json={"method": "http_file"})
        assert response.json()["verified"]
        assert request.call_args.kwargs["expected_token"] == host["verification"]["token"]
        assert request.call_args.args[0].endswith("/.well-known/connectivity-copilot.txt")
    assert client.post(path, headers=auth(), json={"method": "http_file"}).status_code == 429
    assert (
        client.post(path, headers=auth(), json={"method": "http_file", "token": "attacker"}).status_code
        == 422
    )


def test_account_deletion_revokes_access_and_keeps_other_tenant(api, store, tenants):
    client, cache, queue, delete = api
    a, b = tenants
    assert client.delete("/v1/me", headers=auth()).status_code == 202
    assert client.get("/v1/me", headers=auth()).status_code == 401
    assert client.get("/v1/me", headers=auth("B")).status_code == 200
    delete.assert_called_once_with(a)
    job = queue.call_args.args[0]
    assert job["user_id"] == a.user_id and job["action"] == "purge_user"
    saved = store.control.get_item(Key={"pk": "JOB#" + job["job_id"], "sk": "META"})["Item"]
    assert saved["payload"]["user_id"] == a.user_id and saved["dispatch_state"] == "pending"


def test_normal_user_cannot_toggle_global_kill_switch(api):
    client, *_ = api
    assert client.post("/v1/admin/pause", headers=auth(), json={"paused": True}).status_code == 403


def test_analysis_language_is_validated_and_persisted(api, store, tenants):
    client, _, queue, _ = api
    assert client.get("/v1/me", headers=auth()).json()["capabilities"]["analysis_language"] is True
    assert client.post("/v1/analysis", headers=auth(), json={"language": "fr"}).status_code == 422
    response = client.post("/v1/analysis", headers=auth(), json={"language": "en"})
    assert response.status_code == 202
    assert queue.call_args.args[0]["language"] == "en"
    record = store.control.get_item(Key={"pk": "JOB#" + response.json()["job_id"], "sk": "META"})["Item"]
    assert record["payload"]["language"] == "en"
