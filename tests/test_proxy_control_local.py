"""Opt-in actual DynamoDB Local concurrency, never live cloud credentials."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from copilot.identity import Principal
from copilot.proxy_control import ProxyControl, ProxyControlConflict, ProxyControlQuota, TokenAlreadyIssued
from copilot.proxy_store import ProxyStore
from copilot.tenant_store import TenantStore
from tests.test_proxy_control import EPOCH
from tests.test_proxy_dynamodb_local import local_db
from tests.test_proxy_dynamodb_local import local_endpoint as local_endpoint

pytestmark = pytest.mark.skipif(
    not os.environ.get("DYNAMODB_LOCAL_JAR"), reason="requires verified official DynamoDB Local"
)


def test_concurrent_namespace_and_token_limits_and_one_secret(local_endpoint):  # noqa: F811
    prefix = "control-local-" + uuid.uuid4().hex
    names = {key: prefix + "-" + key for key in ["users", "hosts", "control"]}

    def controller():
        return ProxyControl(
            ProxyStore(TenantStore(local_db(local_endpoint), **names), None, "unused", clock=lambda: EPOCH),
            clock=lambda: EPOCH,
        )

    control = controller()
    for key, fields in [("users", ["user_id"]), ("hosts", ["user_id", "host_id"]), ("control", ["pk", "sk"])]:
        control.store.db.create_table(
            TableName=names[key],
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": field, "AttributeType": "S"} for field in fields],
            KeySchema=[
                {"AttributeName": field, "KeyType": "HASH" if i == 0 else "RANGE"}
                for i, field in enumerate(fields)
            ],
        )
    owner = Principal(str(uuid.uuid4()), "local@example.invalid")
    control.store.ensure_user(owner)
    host = control.store.create_host(owner, "https://example.com/")
    host["verification"] = {"status": "verified", "expires_at": EPOCH + 86400}
    control.store.hosts.put_item(Item=host)

    def namespace(_):
        try:
            return controller().create_namespace(
                owner, host["host_id"], "route", idempotency_key=str(uuid.uuid4())
            )
        except ProxyControlQuota:
            return None

    with ThreadPoolExecutor(max_workers=8) as executor:
        namespaces = [n for n in executor.map(namespace, range(8)) if n]
    assert len(namespaces) == 3
    ns = namespaces[0]["namespace_id"]
    request = str(uuid.uuid4())

    def issue_same(_):
        try:
            return controller().issue_token(owner, ns, idempotency_key=request)
        except TokenAlreadyIssued:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        issued = [token for token in executor.map(issue_same, range(2)) if token]
    assert len(issued) == 1

    def token(_):
        try:
            return controller().issue_token(owner, ns, idempotency_key=str(uuid.uuid4()))
        except (ProxyControlConflict, ProxyControlQuota):
            return None

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(token, range(12)))
    records = control.list_tokens(owner, ns)
    assert len(records) == 4 and all(t["status"] == "active" for t in records)
    assert len(control.owned_namespaces(owner.user_id)) == 3
