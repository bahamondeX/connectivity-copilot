"""Real owner/store/cache adapters under local AWS simulation, not live MCP proof."""

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp_readers import EvidenceReaders
from tenant_api import make_app

from copilot.tenant_queries import cache_key, evidence_key
from tests.test_tenant_api import MemoryCache


@pytest.fixture
def mcp(store, tenants):
    owner, other = tenants
    host = store.create_host(owner, "https://example.com/")
    host["verification"] = {"status": "verified", "expires_at": int(time.time()) + 86400}
    store.hosts.put_item(Item=host)
    query = str(uuid.uuid4())
    cache = MemoryCache()
    now = datetime.now(timezone.utc)
    rows = [
        {
            "user_id": owner.user_id,
            "host_id": host["host_id"],
            "scope": "tenant",
            "observed_at": (now - timedelta(minutes=i + 1)).isoformat(),
            "end_to_end_ms": value,
            "dns_ms": i + 1,
            "mode": "warm",
            "vantage": "us-east-1",
            "measurement_kind": "first_hop",
            "secret": "never_emit",
        }
        for i, value in enumerate([10, 20, 30])
    ]
    cache.values[cache_key(owner, "measurements")] = {"user_id": owner.user_id, "query_id": query}
    cache.values[evidence_key(owner, query)] = {
        "user_id": owner.user_id,
        "query_id": query,
        "host_ids": [host["host_id"]],
        "items": rows,
    }
    verifier = Mock()

    def verify(token):
        if token == "A":
            return owner
        if token == "B":
            return other
        raise PermissionError("Bad session")

    verifier.verify.side_effect = verify
    client = TestClient(make_app(store, verifier, cache, Mock(), mcp_enabled=True))
    return client, store, owner, other, host, cache, query


def headers(who="A", **extra):
    return {
        "Authorization": "Bearer " + who,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
        **extra,
    }


def call(host_id, name="connectivity_evidence", **arguments):
    return {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": name, "arguments": {"host_id": host_id, **arguments}},
    }


def payload(response):
    assert response.status_code == 200, response.text
    return json.loads(response.json()["result"]["content"][0]["text"])


def test_protocol_initialization_list_call_and_read_only_marts(mcp):
    client, _, _, _, host, _, query = mcp
    initialize = {
        "jsonrpc": "2.0",
        "id": "start",
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "local-test", "version": "1"},
        },
    }
    response = client.post("/v1/mcp", json=initialize, headers=headers())
    assert response.json()["result"]["protocolVersion"] == "2025-06-18"
    listed = client.post(
        "/v1/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers()
    ).json()
    assert {tool["name"] for tool in listed["result"]["tools"]} == {
        "connectivity_evidence",
        "connectivity_marts",
    }
    assert (
        client.post(
            "/v1/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers()
        ).status_code
        == 202
    )
    result = payload(client.post("/v1/mcp", json=call(host["host_id"]), headers=headers()))
    assert len(result["items"]) == 3 and result["query_ids"] == [query]
    assert "never_emit" not in str(result) and "user_id" not in str(result)
    marts = payload(
        client.post("/v1/mcp", json=call(host["host_id"], "connectivity_marts"), headers=headers())
    )
    timing = next(row for row in marts["items"] if row["metric"] == "end_to_end_ms")
    assert timing["samples"] == 3 and timing["p50_ms"] == 20 and timing["p95_ms"] == 30
    assert timing["measurement_kind"] == "first_hop"
    assert client.get("/v1/mcp", headers=headers()).status_code == 405


def test_auth_origin_cookies_and_protocol_negative_cases(mcp):
    client, _, _, _, host, *_ = mcp
    request = call(host["host_id"])
    assert client.post("/v1/mcp", json=request).status_code == 401
    assert client.post("/v1/mcp", json=request, headers=headers("forged")).status_code == 401
    assert (
        client.post("/v1/mcp", json=request, headers=headers(Origin="https://evil.invalid")).status_code
        == 403
    )
    assert client.post("/v1/mcp", json=request, headers=headers(Cookie="session=ambient")).status_code == 400
    assert (
        client.post(
            "/v1/mcp", json=request, headers=headers(**{"MCP-Protocol-Version": "2099-01-01"})
        ).status_code
        == 400
    )
    assert client.post("/v1/mcp", json=request, headers=headers(Accept="application/json")).status_code == 406
    assert (
        client.post(
            "/v1/mcp", content="x" * 8193, headers=headers(**{"Content-Type": "application/json"})
        ).status_code
        == 413
    )
    assert (
        client.post(
            "/v1/mcp",
            content='{"jsonrpc":"2.0","id":1,"id":2}',
            headers=headers(**{"Content-Type": "application/json"}),
        ).status_code
        == 400
    )
    assert client.post("/v1/mcp", json=[request], headers=headers()).status_code == 400


def test_cross_tenant_arbitrary_selectors_and_disabled_search_rejected(mcp):
    client, _, _, _, host, *_ = mcp
    foreign = client.post("/v1/mcp", json=call(host["host_id"]), headers=headers("B"))
    assert foreign.json()["error"]["code"] == -32602
    for arguments in [
        {"sql": "SELECT *"},
        {"user_id": str(uuid.uuid4())},
        {"bucket": "other"},
        {"hours": True},
        {"limit": 51},
    ]:
        assert (
            client.post("/v1/mcp", json=call(host["host_id"], **arguments), headers=headers()).json()[
                "error"
            ]["code"]
            == -32602
        )
    assert (
        client.post(
            "/v1/mcp", json=call(host["host_id"], "search_evidence", query="x"), headers=headers()
        ).json()["error"]["code"]
        == -32602
    )


def test_real_reader_rejects_poisoned_or_expired_evidence_and_host(mcp):
    _, store, owner, _, host, cache, query = mcp
    readers = EvidenceReaders(store, cache)
    assert len(readers.evidence(owner, host_id=host["host_id"], hours=1, limit=1)["items"]) == 1
    immutable = cache.values[evidence_key(owner, query)]
    immutable["items"][0]["user_id"] = str(uuid.uuid4())
    with pytest.raises(PermissionError):
        readers.evidence(owner, host_id=host["host_id"], hours=1, limit=1)
    immutable["items"][0]["user_id"] = owner.user_id
    host["verification"]["expires_at"] = int(time.time()) - 1
    store.hosts.put_item(Item=host)
    # Expired proof does not hide already-owned passive public observations.
    assert readers.evidence(owner, host_id=host["host_id"], hours=1, limit=1)["ownership_verified"] is False
    host["enabled"] = False
    store.hosts.put_item(Item=host)
    with pytest.raises(PermissionError):
        readers.evidence(owner, host_id=host["host_id"], hours=1, limit=1)


def test_default_disabled(store):
    client = TestClient(make_app(store, Mock(), MemoryCache(), Mock()))
    assert client.post("/v1/mcp", json={}).status_code == 404


def test_proxy_reader_uses_owned_server_job_refs_and_keeps_metrics_distinct(mcp):
    _, store, owner, _, host, cache, _ = mcp
    ns, job_id, query = [str(uuid.uuid4()) for _ in range(3)]
    proxy = Mock()
    proxy.list_namespaces.return_value = [{"namespace_id": ns, "host_id": host["host_id"], "enabled": True}]
    proxy.list_jobs.return_value = {"items": [{"job_id": job_id, "status": "done"}]}
    row = {
        "user_id": owner.user_id,
        "namespace_id": ns,
        "host_id": host["host_id"],
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "duration_ms": 500,
        "headers_ms": 120,
    }
    proxy.evidence.return_value = {"query_id": query, "query_ids": [query], "items": [row]}
    readers = EvidenceReaders(store, cache, proxy)
    result = readers.marts(owner, host_id=host["host_id"], hours=24, limit=20)
    assert {item["metric"] for item in result["items"]} == {"duration_ms", "dns_ms", "end_to_end_ms"}
    duration = next(item for item in result["items"] if item["metric"] == "duration_ms")
    assert duration["source"] == "cauce_client_reported_access_logs" and duration["p95_ms"] == 500
    proxy.evidence.assert_called_with(owner, ns, job_id)
    proxy.evidence.return_value["items"][0]["namespace_id"] = str(uuid.uuid4())
    with pytest.raises(PermissionError):
        readers.evidence(owner, host_id=host["host_id"], hours=24, limit=20)


def test_http_mcp_preflight_quota_and_no_cache(mcp, monkeypatch):
    from copilot.tenant_store import QuotaExceeded

    client, store, _, _, host, *_ = mcp
    assert (
        client.options(
            "/v1/mcp",
            headers={
                "Origin": "https://connectivity.oscarbahamonde.com",
                "Access-Control-Request-Method": "POST",
            },
        ).status_code
        == 204
    )
    denied = client.post(
        "/v1/mcp", json=call(host["host_id"]), headers=headers(Origin="https://evil.invalid")
    )
    assert denied.headers["cache-control"] == "private, no-store"

    def exhausted(*args, **kwargs):
        raise QuotaExceeded("api_quota")

    monkeypatch.setattr(store, "consume_api_request", exhausted)
    assert client.post("/v1/mcp", json=call(host["host_id"]), headers=headers()).status_code == 429


def test_unverified_owned_passive_read_omits_redirects_and_proxy_without_io(mcp):
    client, store, owner, other, host, cache, query = mcp
    host["verification"]["status"] = "unverified"
    store.hosts.put_item(Item=host)
    items = cache.values[evidence_key(owner, query)]["items"]
    items.append({**items[0], "measurement_kind": "follow_redirects", "end_to_end_ms": 9999})
    items.append({**items[0], "measurement_kind": "lighthouse_lab", "end_to_end_ms": 8888})
    proxy = Mock()
    readers = EvidenceReaders(store, cache, proxy)
    result = readers.evidence(owner, host_id=host["host_id"], hours=24, limit=20)
    assert len(result["items"]) == 3
    assert {row["measurement_kind"] for row in result["items"]} == {"first_hop"}
    assert result["ownership_verified"] is False and result["omitted_rows"] == 2
    assert "cauce_proxy" in result["omitted_sources"]
    assert "follow_redirect_metrics" in result["omitted_metrics"]
    proxy.list_namespaces.assert_not_called()
    response = payload(client.post("/v1/mcp", json=call(host["host_id"]), headers=headers()))
    assert response["ownership_verified"] is False and len(response["items"]) == 3
    assert "9999" not in str(response) and "8888" not in str(response)
    assert (
        client.post("/v1/mcp", json=call(host["host_id"]), headers=headers("B")).json()["error"]["code"]
        == -32602
    )
    with pytest.raises(LookupError):
        readers.evidence(other, host_id=host["host_id"], hours=24, limit=20)


def test_verification_revoked_during_read_removes_richer_evidence(mcp):
    _, store, owner, _, host, cache, query = mcp
    items = cache.values[evidence_key(owner, query)]["items"]
    items.append({**items[0], "measurement_kind": "follow_redirects", "end_to_end_ms": 9999})
    original = cache.read

    def read(key):
        value = original(key)
        if key == evidence_key(owner, query):
            host["verification"]["expires_at"] = int(time.time()) - 1
            store.hosts.put_item(Item=host)
        return value

    cache.read = read
    result = EvidenceReaders(store, cache).evidence(owner, host_id=host["host_id"], hours=24, limit=20)
    assert result["ownership_verified"] is False
    assert len(result["items"]) == 3 and result["omitted_rows"] == 1


def test_unverified_host_revoked_during_read_is_still_denied(mcp):
    _, store, owner, _, host, cache, query = mcp
    host["verification"]["status"] = "unverified"
    store.hosts.put_item(Item=host)
    original = cache.read

    def read(key):
        value = original(key)
        if key == evidence_key(owner, query):
            host["enabled"] = False
            store.hosts.put_item(Item=host)
        return value

    cache.read = read
    with pytest.raises(PermissionError):
        EvidenceReaders(store, cache).evidence(owner, host_id=host["host_id"], hours=24, limit=20)


def test_actual_protocol_header_preflight_and_negative_origin(mcp):
    client, *_ = mcp
    preflight = {
        "Origin": "https://connectivity.oscarbahamonde.com",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type,mcp-protocol-version",
    }
    result = client.options("/v1/mcp", headers=preflight)
    assert result.status_code == 204
    assert "mcp-protocol-version" in result.headers["access-control-allow-headers"].lower()
    assert (
        client.options("/v1/mcp", headers={**preflight, "Origin": "https://evil.invalid"}).status_code == 403
    )
    assert (
        client.options(
            "/v1/mcp", headers={**preflight, "Access-Control-Request-Headers": "x-arbitrary"}
        ).status_code
        == 400
    )
    assert (
        client.options(
            "/v1/mcp", headers={**preflight, "Access-Control-Request-Method": "DELETE"}
        ).status_code
        == 400
    )
