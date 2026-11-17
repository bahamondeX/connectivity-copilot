"""Offline plans and an injected namespace-erasure coordinator; not deployed.

Raw version deletion is gated on fencing, invocation settlement, query drainage
and a successful scoped DELETE. Iceberg snapshots require later maintenance.
"""

import time
import uuid

from boto3.dynamodb.conditions import Attr, Key

from .proxy_consumer import LEASE_SECONDS, TERMINAL
from .proxy_events import canonical_uuid
from .proxy_queries import QueryPlan, delete_plan
from .proxy_store import mapping_hash


def lifecycle_plan():
    return [
        {
            "ID": "CopilotProxy30d-" + prefix.rstrip("/"),
            "Status": "Enabled",
            "Filter": {"Prefix": prefix},
            "Expiration": {"Days": 30},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
        }
        for prefix in ["proxy-raw/", "proxy-evidence/"]
    ] + [
        {
            "ID": "CopilotProxyIcebergVersions7d",
            "Status": "Enabled",
            "Filter": {"Prefix": "warehouse/proxy_events/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
        }
    ]


class ProxyDeletion:
    def __init__(self, source, analytics, *, clock=time.time):
        self.source, self.analytics, self.clock = source, analytics, clock
        self.store = source.store

    def begin(self, mapping, request_id):
        request_id = canonical_uuid(request_id)
        key = {"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"}
        current = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item")
        if not current or current["mapping_hash"] != mapping_hash(mapping):
            raise PermissionError("namespace_identity_mismatch")
        if current.get("purge_request"):
            return {"request_id": current["purge_request"], "status": current["purge_state"]}
        try:
            self.store.control.update_item(
                Key=key,
                UpdateExpression="SET enabled=:no, deleted=:yes, purge_request=:request, purge_state=:state, purge_not_before=:after",
                ExpressionAttributeValues={
                    ":no": False,
                    ":yes": True,
                    ":request": request_id,
                    ":state": "settling",
                    ":after": int(self.clock()) + LEASE_SECONDS,
                },
                ConditionExpression=Attr("mapping_hash").eq(mapping_hash(mapping))
                & Attr("purge_request").not_exists(),
            )
        except self.store.client.exceptions.ConditionalCheckFailedException:
            current = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item", {})
            if current.get("mapping_hash") != mapping_hash(mapping) or not current.get("purge_request"):
                raise
            return {"request_id": current["purge_request"], "status": current["purge_state"]}
        return {"request_id": request_id, "status": "settling"}

    def _jobs(self, mapping, cursor):
        # One bounded page per invocation. The SDK returns the opaque cursor;
        # checkpoint it unchanged instead of looping unboundedly in a Lambda.
        args = {
            "KeyConditionExpression": Key("pk").eq(f"INGEST#{mapping.user_id}#{mapping.namespace_id}")
            & Key("sk").begins_with("BATCH#"),
            "Limit": 25,
            "ConsistentRead": True,
        }
        if cursor:
            args["ExclusiveStartKey"] = cursor
        page = self.store.control.query(**args)
        jobs = []
        for receipt in page.get("Items", []):
            job = self.source._item("INGEST_JOB#" + canonical_uuid(receipt["job_id"]))
            if not job:
                raise PermissionError("missing_purge_job_requires_reconciliation")
            if job["user_id"] != mapping.user_id or job["namespace_id"] != mapping.namespace_id:
                raise PermissionError("purge_job_identity_mismatch")
            jobs.append(job)
        return jobs, page.get("LastEvaluatedKey")

    def _purge_versions(self, mapping, kind):
        if kind not in {"proxy-raw", "proxy-evidence"}:
            raise ValueError("unscoped_purge")
        prefix = f"{kind}/{mapping.user_id}/{mapping.namespace_id}/"
        for page in self.source.s3.get_paginator("list_object_versions").paginate(
            Bucket=self.source.bucket, Prefix=prefix
        ):
            values = [
                {"Key": value["Key"], "VersionId": value["VersionId"]}
                for kind in ["Versions", "DeleteMarkers"]
                for value in page.get(kind, [])
            ]
            for offset in range(0, len(values), 1000):
                result = self.source.s3.delete_objects(
                    Bucket=self.source.bucket, Delete={"Objects": values[offset : offset + 1000]}
                )
                if result.get("Errors"):
                    raise OSError("version_purge_incomplete")

    def advance(self, mapping, request_id):
        request_id = canonical_uuid(request_id)
        key = {"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"}
        namespace = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item", {})
        if (
            namespace.get("mapping_hash") != mapping_hash(mapping)
            or namespace.get("purge_request") != request_id
            or namespace.get("deleted") is not True
        ):
            raise PermissionError("purge_not_authorized")
        now = int(self.clock())
        if now < int(namespace["purge_not_before"]) or int(namespace.get("analytics_until", 0)) > now:
            return {"status": "settling"}
        owner = str(uuid.uuid4())
        self.store.control.update_item(
            Key=key,
            UpdateExpression="SET purge_owner=:owner, purge_until=:until",
            ExpressionAttributeValues={":owner": owner, ":until": now + LEASE_SECONDS},
            ConditionExpression=Attr("purge_request").eq(request_id)
            & (Attr("purge_owner").not_exists() | Attr("purge_until").lte(now))
            & (Attr("analytics_owner").not_exists() | Attr("analytics_until").lte(now)),
        )
        guard = Attr("purge_owner").eq(owner) & Attr("purge_request").eq(request_id)
        try:
            jobs, cursor = self._jobs(mapping, namespace.get("purge_cursor"))
            for job in jobs:
                if job["status"] in TERMINAL:
                    continue
                if job.get("query_token"):
                    query_id = job.get("query_id")
                    if not query_id:
                        saved = self.source.read_reference(mapping, job["plan_ref"], "proxy-evidence")
                        plan = QueryPlan(saved["phase"], saved["sql"])
                        job_id = job["pk"].split("#", 1)[1]
                        if (
                            plan.digest != job["query_hash"]
                            or plan.token(job_id, int(job.get("phase_attempt", 0))) != job["query_token"]
                            or saved["token"] != job["query_token"]
                        ):
                            raise PermissionError("purge_plan_mismatch")
                        query_id = self.analytics.start(plan, job["query_token"])
                    query_id = canonical_uuid(query_id)
                    status = self.analytics.status(query_id)
                    if status in {"QUEUED", "RUNNING"}:
                        self.analytics.cancel(query_id)
                        return {"status": "draining_queries"}
                    if status not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                        raise ValueError("unknown_query_state")
                self.store.control.update_item(
                    Key={"pk": job["pk"], "sk": "META"},
                    UpdateExpression="SET #status=:cancelled REMOVE dispatch_state",
                    ExpressionAttributeNames={"#status": "status"},
                    ExpressionAttributeValues={":cancelled": "cancelled"},
                    ConditionExpression=Attr("user_id").eq(mapping.user_id)
                    & Attr("namespace_id").eq(mapping.namespace_id),
                )
            if cursor:
                self.store.control.update_item(
                    Key=key,
                    UpdateExpression="SET purge_cursor=:cursor",
                    ExpressionAttributeValues={":cursor": cursor},
                    ConditionExpression=guard,
                )
                return {"status": "draining_jobs"}
            plan = delete_plan(mapping)
            attempt = int(namespace.get("purge_attempt", 0))
            query_id = namespace.get("purge_query_id") or canonical_uuid(
                self.analytics.start(plan, plan.token(request_id, attempt))
            )
            self.store.control.update_item(
                Key=key,
                UpdateExpression="SET purge_query_id=:query",
                ExpressionAttributeValues={":query": query_id},
                ConditionExpression=guard,
            )
            status = self.analytics.status(query_id)
            if status in {"RUNNING", "QUEUED"}:
                return {"status": "deleting_rows", "query_id": query_id}
            if status != "SUCCEEDED":
                if (
                    status == "FAILED"
                    and attempt < 2
                    and getattr(self.analytics, "retryable", lambda q: False)(query_id)
                ):
                    self.store.control.update_item(
                        Key=key,
                        UpdateExpression="SET purge_attempt=:attempt REMOVE purge_query_id",
                        ExpressionAttributeValues={":attempt": attempt + 1},
                        ConditionExpression=guard,
                    )
                    return {"status": "retrying_delete"}
                raise OSError("logical_delete_not_succeeded")
            for kind in ["proxy-raw", "proxy-evidence"]:
                self._purge_versions(mapping, kind)
            for kind in ["proxy-raw", "proxy-evidence"]:
                remaining = self.source.s3.list_object_versions(
                    Bucket=self.source.bucket,
                    Prefix=f"{kind}/{mapping.user_id}/{mapping.namespace_id}/",
                    MaxKeys=1,
                )
                if remaining.get("Versions") or remaining.get("DeleteMarkers"):
                    return {"status": "reconciling_versions"}
            self.store.control.update_item(
                Key=key,
                UpdateExpression="SET purge_state=:state REMOVE analytics_job, analytics_owner, analytics_until",
                ExpressionAttributeValues={":state": "awaiting_iceberg_rewrite_and_retention"},
                ConditionExpression=guard,
            )
            return {"status": "awaiting_iceberg_rewrite_and_retention", "query_id": query_id}
        finally:
            try:
                self.store.control.update_item(
                    Key=key, UpdateExpression="REMOVE purge_owner, purge_until", ConditionExpression=guard
                )
            except self.store.client.exceptions.ConditionalCheckFailedException:
                pass  # A stale worker may not release its successor's fence.
