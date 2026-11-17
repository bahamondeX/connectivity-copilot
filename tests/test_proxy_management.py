import uuid
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from tenant_api import make_app

from tests.test_proxy_control import management as management
from tests.test_tenant_api import MemoryCache


@pytest.fixture
def client(management):  # noqa: F811
    control, owner, other, host = management
    verifier = Mock()
    verifier.verify.side_effect = lambda value: {"owner": owner, "other": other}[value]
    return (
        TestClient(make_app(control.store, verifier, MemoryCache(), Mock(), proxy_management=control)),
        control,
        owner,
        other,
        host,
    )


def headers(who="owner"):
    return {"Authorization": "Bearer " + who, "Idempotency-Key": str(uuid.uuid4())}


def test_closed_api_isolation_and_one_time_response(client):
    api, control, owner, _, host = client
    assert api.get("/v1/proxy/namespaces").status_code == 401
    h = headers()
    body = {"host_id": host["host_id"], "route_id": "route-a"}
    assert (
        api.post("/v1/proxy/namespaces", headers=h, json={**body, "user_id": owner.user_id}).status_code
        == 422
    )
    ns = api.post("/v1/proxy/namespaces", headers=h, json=body)
    assert ns.status_code == 201
    ns = ns.json()["namespace_id"]
    path = f"/v1/proxy/namespaces/{ns}/tokens"
    assert api.get(path, headers=headers("other")).status_code == 404
    assert api.post(path, headers=headers(), json={"ttl_seconds": True}).status_code == 422
    h = headers()
    response = api.post(path, headers=h, json={})
    assert response.status_code == 201
    token = response.json()["token"]
    assert response.headers["cache-control"] == "private, no-store"
    assert api.post(path, headers=h, json={}).status_code == 409
    listed = api.get(path, headers=headers()).json()
    assert token not in str(listed) and "token_hash" not in str(listed)
    assert api.delete(path + "/" + response.json()["token_id"], headers=headers()).status_code == 200
    assert api.get(f"/v1/proxy/namespaces/{ns}/jobs/{uuid.uuid4()}", headers=headers()).status_code == 404


def test_extension_is_opt_in(management):  # noqa: F811
    control, *_ = management
    api = TestClient(make_app(control.store, Mock(), MemoryCache(), Mock()))
    assert api.get("/v1/proxy/namespaces").status_code == 404
