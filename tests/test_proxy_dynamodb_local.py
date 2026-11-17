"""Actual concurrent DynamoDB Local transactions; S3 is an atomic in-memory fake.

No Moto threads and no real credentials or AWS endpoints. Opt in with
DYNAMODB_LOCAL_JAR pointing to a checksum-verified official AWS distribution.
"""

import hashlib
import io
import json
import os
import secrets
import socket
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError

from copilot.proxy_consumer import ProxyConsumer
from copilot.proxy_events import NamespaceMapping
from copilot.proxy_ingest import accept_batch, prepare_batch
from copilot.proxy_store import ProxyStore, mapping_hash
from copilot.tenant_store import TenantStore
from tests.test_proxy_events import BATCH, HOST, NOW, NS, USER, event
from tests.test_proxy_ingest import proposal

JAR = os.environ.get("DYNAMODB_LOCAL_JAR")
pytestmark = pytest.mark.skipif(not JAR, reason="requires official DynamoDB Local JAR and Java 17+")
EPOCH = int(NOW.timestamp())


class AtomicS3:
    """Models the documented S3 If-None-Match contract, not a real S3 proof."""

    def __init__(self):
        self.lock = threading.Lock()
        self.objects = {}

    def put_object(self, **params):
        assert params["IfNoneMatch"] == "*"
        with self.lock:
            key = params["Key"]
            if key in self.objects:
                raise ClientError(
                    {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}},
                    "PutObject",
                )
            version = str(uuid.uuid4())
            self.objects[key] = {"Body": params["Body"], "Metadata": params["Metadata"], "VersionId": version}
            return {"VersionId": version}

    def head_object(self, **params):
        with self.lock:
            return {k: v for k, v in self.objects[params["Key"]].items() if k != "Body"}

    def get_object(self, **params):
        with self.lock:
            obj = self.objects[params["Key"]]
            assert params["VersionId"] == obj["VersionId"]
            return {"Body": io.BytesIO(obj["Body"])}


@pytest.fixture(scope="module")
def local_endpoint(tmp_path_factory):
    jar = Path(JAR).resolve()
    assert jar.is_file()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    root = tmp_path_factory.mktemp("ddb-local")
    with (root / "java.log").open("wb") as log:
        process = subprocess.Popen(
            [
                "java",
                "-Xms32m",
                "-Xmx256m",
                "-Djava.library.path=" + str(jar.parent / "DynamoDBLocal_lib"),
                "-jar",
                str(jar),
                "-inMemory",
                "-sharedDb",
                "-disableTelemetry",
                "-port",
                str(port),
            ],
            cwd=root,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        endpoint = f"http://127.0.0.1:{port}"
        try:
            client = local_db(endpoint).meta.client
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail("DynamoDB Local exited; inspect temporary java.log")
                try:
                    client.list_tables()
                    break
                except EndpointConnectionError:
                    threading.Event().wait(0.1)
            else:
                pytest.fail("DynamoDB Local startup timed out")
            yield endpoint
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def local_db(endpoint):
    assert endpoint.startswith("http://127.0.0.1:")
    session = boto3.Session(
        aws_access_key_id="localtest", aws_secret_access_key="localtest", region_name="us-east-1"
    )
    return session.resource(
        "dynamodb",
        endpoint_url=endpoint,
        config=Config(
            connect_timeout=1,
            read_timeout=3,
            retries={"total_max_attempts": 2},
        ),
    )


@pytest.mark.parametrize("same_batch", [True, False])
def test_concurrent_commits_preserve_quota_receipts_and_event_identity(local_endpoint, same_batch):
    prefix = "proxy-local-" + uuid.uuid4().hex
    names = {key: prefix + "-" + key for key in ["users", "hosts", "control"]}

    def store():
        return TenantStore(local_db(local_endpoint), **names)

    state = store()
    for key, fields in [("users", ["user_id"]), ("hosts", ["user_id", "host_id"]), ("control", ["pk", "sk"])]:
        state.db.create_table(
            TableName=names[key],
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": field, "AttributeType": "S"} for field in fields],
            KeySchema=[
                {"AttributeName": field, "KeyType": "HASH" if i == 0 else "RANGE"}
                for i, field in enumerate(fields)
            ],
        )
    state.users.put_item(
        Item={"user_id": USER, "enabled": True, "deleted": False, "daily_budget_microusd": 500000}
    )
    state.hosts.put_item(
        Item={
            "user_id": USER,
            "host_id": HOST,
            "enabled": True,
            "deleted": False,
            "verification": {"status": "verified", "expires_at": EPOCH + 3600},
            "config_version": 1,
        }
    )
    mapping = NamespaceMapping(USER, NS, HOST, event()["route_id"], event()["upstream_id"])
    token_id = str(uuid.uuid4())
    token = f"cc_ingest_v1.{token_id}.{secrets.token_urlsafe(32)}"
    state.control.put_item(
        Item={
            "pk": "INGEST_NS#" + NS,
            "sk": "META",
            "mapping": asdict(mapping),
            "mapping_hash": mapping_hash(mapping),
            "host_config_version": 1,
            "enabled": True,
            "deleted": False,
        }
    )
    state.control.put_item(
        Item={
            "pk": "INGEST_TOKEN#" + token_id,
            "sk": "META",
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "user_id": USER,
            "namespace_id": NS,
            "scope": "proxy:ingest",
            "expires_at": EPOCH + 3600,
            "enabled": True,
            "deleted": False,
        }
    )
    s3 = AtomicS3()
    barrier = threading.Barrier(2)

    def attempt(batch_id):
        sink = ProxyStore(store(), s3, "local-bucket", clock=lambda: EPOCH)
        grant = sink.authorize(token)
        payload = json.loads(proposal([event()]))
        payload["batch_id"] = batch_id
        batch = prepare_batch(json.dumps(payload).encode(), "application/json", mapping, now=NOW, grant=grant)
        original = sink._put_immutable
        synchronized = False

        def upload(key, value):
            nonlocal synchronized
            result = original(key, value)
            if "/batches/" in key and not synchronized:
                synchronized = True
                barrier.wait(timeout=10)
            return result

        sink._put_immutable = upload
        for _ in range(4):
            try:
                return accept_batch(batch, sink)
            except OSError:
                threading.Event().wait(0.05)
        pytest.fail("concurrent commit did not recover within bounded retries")

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(attempt, BATCH),
            executor.submit(attempt, BATCH if same_batch else str(uuid.uuid4())),
        ]
        results = [future.result(timeout=25) for future in futures]
    expected = 1 if same_batch else 2
    assert all(result[0] == 200 for result in results)
    items = state.control.scan()["Items"]
    assert len([item for item in items if item["sk"].startswith("BATCH#")]) == expected
    assert len([item for item in items if item["pk"].startswith("INGEST_JOB#")]) == expected
    assert all(item["used_microusd"] == 2000 * expected for item in items if item["sk"].startswith("COST#"))
    assert len(s3.objects) == 1 + expected

    # Actual simultaneous namespace execution fences, not threaded Moto state.
    job_id = next(item["pk"].split("#", 1)[1] for item in items if item["pk"].startswith("INGEST_JOB#"))
    acquire_gate = threading.Barrier(2)

    def acquire_writer():
        consumer = ProxyConsumer(
            ProxyStore(store(), s3, "local-bucket", clock=lambda: EPOCH), None, clock=lambda: EPOCH
        )
        acquire_gate.wait(timeout=5)
        try:
            consumer._acquire(mapping, job_id, str(uuid.uuid4()))
            return "acquired"
        except PermissionError:
            return "busy"

    with ThreadPoolExecutor(max_workers=2) as executor:
        acquired = list(executor.map(lambda _: acquire_writer(), range(2)))
    assert sorted(acquired) == ["acquired", "busy"]
