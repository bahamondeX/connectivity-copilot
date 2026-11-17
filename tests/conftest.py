import uuid

import boto3
import pytest
from moto import mock_aws

from copilot.identity import Principal
from copilot.tenant_store import TenantStore


@pytest.fixture
def store():
    with mock_aws():
        db = boto3.resource("dynamodb", region_name="us-east-1")
        for name, keys in [
            ("users", ["user_id"]),
            ("hosts", ["user_id", "host_id"]),
            ("control", ["pk", "sk"]),
        ]:
            db.create_table(
                TableName="connectivity-copilot-" + name,
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in keys],
                KeySchema=[
                    {"AttributeName": k, "KeyType": "HASH" if i == 0 else "RANGE"} for i, k in enumerate(keys)
                ],
            )
        yield TenantStore(db)


@pytest.fixture
def tenants(store):
    a, b = (
        Principal(str(uuid.uuid4()), "a@example.invalid"),
        Principal(str(uuid.uuid4()), "b@example.invalid"),
    )
    store.ensure_user(a)
    store.ensure_user(b)
    return a, b
