"""Dedicated machine ingress and durable proxy workers. No legacy JOB# messages.

Deploy worker with timeout <=900s and a visibility timeout >=6x that timeout.
Pending outbox entries survive SQS sends and are retried at bounded intervals.
"""

import json
import os
import time
from datetime import datetime, timezone
from functools import lru_cache
from itertools import islice

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError
from mangum import Mangum
from proxy_ingest_api import make_ingest_app

from copilot.proxy_events import NamespaceMapping, canonical_uuid
from copilot.proxy_store import ProxyStore, mapping_hash
from copilot.tenant_store import TenantStore

POLL_SECONDS = 60
MAX_DISPATCH = 10


@lru_cache(maxsize=1)
def source():
    bucket = os.environ["LAKE_BUCKET"]
    if bucket != "connectivity-copilot-414135856271-us-east-1":
        raise ValueError("unexpected_project_bucket")
    config = Config(retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=10)
    db = boto3.resource("dynamodb", region_name="us-east-1", config=config)
    s3 = boto3.client("s3", region_name="us-east-1", config=config)
    return ProxyStore(TenantStore(db), s3, bucket)


@lru_cache(maxsize=1)
def queue():
    return boto3.client(
        "sqs",
        region_name="us-east-1",
        config=Config(
            retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=10
        ),
    )


@lru_cache(maxsize=1)
def consumer():
    from copilot.proxy_consumer import AthenaProxy, ProxyConsumer

    config = Config(retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=10)
    return ProxyConsumer(
        source(), AthenaProxy(boto3.client("athena", region_name="us-east-1", config=config))
    )


@lru_cache(maxsize=1)
def ingress_app():
    sink = source()
    return make_ingest_app(sink.authorize, sink, lambda: datetime.now(timezone.utc))


def ingest_handler(event, context):
    return Mangum(ingress_app(), lifespan="off")(event, context)


def dispatch(source, sqs, queue_url, *, now=None):
    """Bounded recovery send. Poll claim survives crashes, expires in 60 seconds."""
    now = int(time.time()) if now is None else int(now)
    count = 0
    for job in islice(source.pending_jobs(), 100):
        if count >= MAX_DISPATCH:
            break
        if int(job.get("next_poll_epoch", 0)) > now:
            continue
        if not job.get("pk", "").startswith("INGEST_JOB#"):
            raise ValueError("invalid_proxy_outbox_key")
        job_id = canonical_uuid(job["pk"].removeprefix("INGEST_JOB#"))
        try:
            source.store.control.update_item(
                Key={"pk": "INGEST_JOB#" + job_id, "sk": "META"},
                UpdateExpression="SET next_poll_epoch=:next",
                ExpressionAttributeValues={":next": now + POLL_SECONDS},
                ConditionExpression=Attr("dispatch_state").eq("proxy_pending")
                & (Attr("next_poll_epoch").not_exists() | Attr("next_poll_epoch").lte(now)),
            )
        except source.store.client.exceptions.ConditionalCheckFailedException:
            continue
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps({"job_id": job_id}))
        count += 1
    return {"sent": count}


def dispatcher_handler(event, context):
    return dispatch(source(), queue(), os.environ["PROXY_JOBS_QUEUE_URL"])


def consume_records(event, worker, *, hard_timeout_seconds=900):
    if not 1 <= hard_timeout_seconds <= 900:
        raise ValueError("worker_timeout_exceeds_erasure_barrier")
    failures = []
    for record in event.get("Records", []):
        try:
            message = json.loads(record["body"])
            if not isinstance(message, dict) or set(message) != {"job_id"}:
                raise ValueError("server_job_id_required")
            message = {"job_id": canonical_uuid(message["job_id"])}
            result = worker.run(message)
            if result.get("status") == "retention_reconciliation_required":
                # No replay of an unknown stale MERGE. Durable namespace denial;
                # operational alert must reconcile under the erasure coordinator.
                mapping, _ = worker.source.worker_context(message["job_id"])
                worker.source.store.control.update_item(
                    Key={"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"},
                    UpdateExpression="SET enabled=:no, reconciliation_required=:yes",
                    ExpressionAttributeValues={":no": False, ":yes": True},
                    ConditionExpression=Attr("mapping_hash").eq(mapping_hash(mapping)),
                )
                raise RuntimeError("retention_reconciliation_required")
        except (
            ValueError,
            KeyError,
            PermissionError,
            OSError,
            RuntimeError,
            ClientError,
        ):
            # IDs only. Never log rejected bodies, Authorization, or SQL plans.
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


def consumer_handler(event, context):
    # Deployment sets Lambda timeout <=900; this env pin is a defensive contract,
    # not a substitute for checking GetFunctionConfiguration during release.
    return consume_records(
        event, consumer(), hard_timeout_seconds=int(os.environ.get("PROXY_WORKER_TIMEOUT_SECONDS", "900"))
    )


def pending_purges(source):
    for page in source.store.client.get_paginator("query").paginate(
        TableName=source.store.control.name,
        IndexName="PendingJobs",
        KeyConditionExpression=Key("dispatch_state").eq("proxy_purge_pending"),
    ):
        yield from page.get("Items", [])


def purge_handler(event, context):
    """One bounded maintenance step per request; never claims physical erasure."""
    from copilot.proxy_consumer import AthenaProxy
    from copilot.proxy_retention import ProxyDeletion

    sink = source()
    client = boto3.client(
        "athena",
        region_name="us-east-1",
        config=Config(
            retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=10
        ),
    )
    deletion = ProxyDeletion(sink, AthenaProxy(client))
    now = int(time.time())
    advanced = 0
    for job in islice(pending_purges(sink), 100):
        if advanced >= MAX_DISPATCH:
            break
        if int(job.get("not_before", 0)) > now:
            continue
        mapping = NamespaceMapping(**job["mapping"])
        request = canonical_uuid(job["request_id"])
        result = deletion.advance(mapping, request)
        sink.store.control.update_item(
            Key={"pk": "INGEST_PURGE#" + request, "sk": "META"},
            UpdateExpression="SET #status=:status, not_before=:next",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":status": result["status"],
                ":next": now
                + (86400 if result["status"] == "awaiting_iceberg_rewrite_and_retention" else 60),
            },
            ConditionExpression=Attr("namespace_id").eq(mapping.namespace_id)
            & Attr("user_id").eq(mapping.user_id),
        )
        advanced += 1
    return {"advanced": advanced}
