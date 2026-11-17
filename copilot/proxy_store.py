"""S3 immutable event objects + DynamoDB atomic receipt, budget and outbox.

No runtime clients are created here. Callers inject region-configured SDK
objects. This module is not wired into production routes or the legacy worker.
"""

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from .identity import Principal
from .proxy_events import MAX_BODY, NamespaceMapping, canonical_uuid
from .proxy_ingest import BatchConflict, DurableReceipt, IngressGrant, IngressQuotaExceeded
from .tenant_store import QuotaExceeded


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def mapping_hash(mapping):
    return hashlib.sha256(encoded(asdict(mapping))).hexdigest()


@dataclass(frozen=True)
class IngressLimits:
    user_bytes: int = 5 * 1024 * 1024
    global_bytes: int = 50 * 1024 * 1024
    user_batches: int = 240
    global_batches: int = 2400
    # Engineering reservation only, not a verified provider price or invoice.
    batch_microusd: int = 2000
    token_requests_per_minute: int = 6
    global_requests_per_minute: int = 30
    pending_attempts: int = 4

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in asdict(self).values()):
            raise ValueError("invalid_ingress_limits")


class ProxyStore:
    def __init__(self, tenant_store, s3, bucket, *, limits=None, clock=time.time):
        self.store = tenant_store
        self.s3 = s3
        self.bucket = bucket
        self.limits = limits or IngressLimits()
        self.clock = clock

    def _item(self, pk, sk="META"):
        return self.store.control.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")

    def authorize(self, token):
        match = re.fullmatch(r"cc_ingest_v1\.([0-9a-f-]{36})\.([A-Za-z0-9_-]{43})", token)
        if not match:
            raise PermissionError("invalid_ingress_token")
        try:
            token_id = canonical_uuid(match[1])
        except ValueError:
            raise PermissionError("invalid_ingress_token") from None
        digest = hashlib.sha256(token.encode()).hexdigest()
        record = self._item("INGEST_TOKEN#" + token_id)
        if not record or not hmac.compare_digest(record.get("token_hash", ""), digest):
            raise PermissionError("invalid_ingress_token")
        namespace = self._item("INGEST_NS#" + canonical_uuid(record["namespace_id"]))
        if not namespace:
            raise PermissionError("ingress_disabled")
        mapping = NamespaceMapping(**namespace["mapping"])
        grant = IngressGrant(mapping, token_id, digest)
        self._check_active(grant)
        self._consume_request(grant)
        return grant

    def _consume_request(self, grant):
        now = int(self.clock())
        operations = []
        for pk, cap in [
            ("INGEST_TOKEN#" + grant.token_id, self.limits.token_requests_per_minute),
            ("SYSTEM", self.limits.global_requests_per_minute),
        ]:
            operations.append(
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": {"pk": pk, "sk": f"INGEST_RATE#{now // 60}"},
                        "UpdateExpression": "ADD requests :one SET #ttl = :ttl",
                        "ExpressionAttributeNames": {"#ttl": "ttl"},
                        "ExpressionAttributeValues": {":one": 1, ":ttl": now + 180},
                        "ConditionExpression": Attr("requests").not_exists() | Attr("requests").lt(cap),
                    }
                }
            )
        try:
            self.store.transact(TransactItems=operations)
        except self.store.client.exceptions.TransactionCanceledException as exc:
            if any(
                r.get("Code") == "ConditionalCheckFailed" for r in exc.response.get("CancellationReasons", [])
            ):
                raise IngressQuotaExceeded("ingress_rate") from None
            raise OSError("ingress_rate_unavailable") from None

    def _guards(self, grant, now):
        mapping = grant.mapping
        namespace = self._item("INGEST_NS#" + mapping.namespace_id) or {}
        version = namespace.get("host_config_version")
        if (
            isinstance(version, bool)
            or not isinstance(version, (int, Decimal))
            or version < 1
            or version != int(version)
        ):
            raise PermissionError("namespace_host_version_unpinned")
        host_version = int(version)
        if not re.fullmatch(r"[0-9a-f]{64}", grant.token_hash):
            raise PermissionError("invalid_grant")
        token_id = canonical_uuid(grant.token_id)
        active = Attr("enabled").eq(True) & Attr("deleted").eq(False)
        # Server-side ownership proof must still be valid, even at commit time.
        return [
            (self.store.users, {"user_id": mapping.user_id}, active),
            (
                self.store.hosts,
                {"user_id": mapping.user_id, "host_id": mapping.host_id},
                active
                & Attr("verification.status").eq("verified")
                & Attr("verification.expires_at").gt(now)
                & Attr("config_version").eq(host_version),
            ),
            (
                self.store.control,
                {"pk": "INGEST_NS#" + mapping.namespace_id, "sk": "META"},
                active
                & Attr("mapping_hash").eq(mapping_hash(mapping))
                & Attr("host_config_version").eq(host_version),
            ),
            (
                self.store.control,
                {"pk": "INGEST_TOKEN#" + token_id, "sk": "META"},
                active
                & Attr("token_hash").eq(grant.token_hash)
                & Attr("scope").eq("proxy:ingest")
                & Attr("user_id").eq(mapping.user_id)
                & Attr("namespace_id").eq(mapping.namespace_id)
                & Attr("expires_at").gt(now),
            ),
            (
                self.store.control,
                {"pk": "SYSTEM", "sk": "SETTINGS"},
                Attr("paused").not_exists() | Attr("paused").eq(False),
            ),
        ]

    def _check_active(self, grant):
        guards = self._guards(grant, int(self.clock()))
        # A transaction gives one authorization snapshot and also checks expiry.
        operations = [
            {"ConditionCheck": {"TableName": table.name, "Key": key, "ConditionExpression": condition}}
            for table, key, condition in guards
        ]
        try:
            self.store.transact(TransactItems=operations)
        except self.store.client.exceptions.TransactionCanceledException as exc:
            if any(
                r.get("Code") == "ConditionalCheckFailed" for r in exc.response.get("CancellationReasons", [])
            ):
                raise PermissionError("ingress_disabled") from None
            raise OSError("ingress_state_unavailable") from None

    def _receipt_key(self, mapping, batch_id):
        return {"pk": f"INGEST#{mapping.user_id}#{mapping.namespace_id}", "sk": "BATCH#" + batch_id}

    def _receipt(self, batch):
        record = self.store.control.get_item(
            Key=self._receipt_key(batch.mapping, batch.batch_id), ConsistentRead=True
        ).get("Item")
        if record:
            if record["digest"] != batch.digest:
                raise BatchConflict("batch_conflict")
            return DurableReceipt(batch.batch_id, batch.digest)
        return None

    def _put_immutable(self, key, value):
        body = encoded(value)
        digest = hashlib.sha256(body).hexdigest()
        for _ in range(3):
            try:
                result = self.s3.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=body,
                    ContentType="application/json",
                    ServerSideEncryption="AES256",
                    IfNoneMatch="*",
                    ChecksumSHA256=base64.b64encode(hashlib.sha256(body).digest()).decode(),
                    Metadata={"canonical-sha256": digest},
                )
                version = result.get("VersionId")
                if not version or version == "null":
                    raise OSError("versioned_storage_required")
                return {"key": key, "sha256": digest, "version_id": version}
            except ClientError as exc:
                # S3 has no modeled exceptions for conditional 409/412 responses.
                code = exc.response["ResponseMetadata"]["HTTPStatusCode"]
                if code == 409:
                    continue
                if code != 412:
                    raise
                try:
                    current = self.s3.head_object(Bucket=self.bucket, Key=key)
                except ClientError as missing:
                    if missing.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                        continue
                    raise
                if current.get("Metadata", {}).get("canonical-sha256") != digest:
                    raise BatchConflict("event_or_batch_conflict") from None
                version = current.get("VersionId")
                if not version or version == "null":
                    raise OSError("versioned_storage_required")
                return {"key": key, "sha256": digest, "version_id": version}
        raise OSError("conditional_write_busy")

    def _byte_budgets(self, mapping, byte_count, now):
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        operations = []
        for pk, byte_cap, batch_cap in [
            ("USER#" + mapping.user_id, self.limits.user_bytes, self.limits.user_batches),
            ("SYSTEM", self.limits.global_bytes, self.limits.global_batches),
        ]:
            if byte_count > byte_cap:
                raise IngressQuotaExceeded("ingress_quota")
            operations.append(
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": {"pk": pk, "sk": "INGEST_USAGE#" + day},
                        "UpdateExpression": "ADD used_bytes :bytes, batches :one SET #ttl = :ttl",
                        "ExpressionAttributeNames": {"#ttl": "ttl"},
                        "ExpressionAttributeValues": {":bytes": byte_count, ":one": 1, ":ttl": now + 172800},
                        "ConditionExpression": (
                            Attr("used_bytes").not_exists() | Attr("used_bytes").lte(byte_cap - byte_count)
                        )
                        & (Attr("batches").not_exists() | Attr("batches").lt(batch_cap)),
                    }
                }
            )
        return operations

    def _admit(self, batch, reserved_bytes):
        """Reserve cost BEFORE S3 writes, including attempts that later fail.

        Reservations are conservative and are not refunded. A matching retry
        reuses its admission; abandoned attempts cannot evade the daily cap.
        """
        key = {**self._receipt_key(batch.mapping, batch.batch_id), "sk": "ADMISSION#" + batch.batch_id}
        for _ in range(4):
            existing = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item")
            if existing:
                if existing["digest"] != batch.digest:
                    raise BatchConflict("batch_conflict")
                if int(existing["ttl"]) <= int(self.clock()):
                    raise PermissionError("admission_expired")
                return
            now = int(self.clock())
            try:
                costs = self.store.budget_updates(
                    Principal(batch.mapping.user_id), self.limits.batch_microusd, now
                )
            except QuotaExceeded:
                raise IngressQuotaExceeded("ingress_quota") from None
            operations = [
                *[
                    {"ConditionCheck": {"TableName": table.name, "Key": k, "ConditionExpression": condition}}
                    for table, k, condition in self._guards(batch.grant, now)
                ],
                *self._byte_budgets(batch.mapping, reserved_bytes, now),
                *costs,
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": {
                            **key,
                            "digest": batch.digest,
                            "reserved_bytes": reserved_bytes,
                            "created_epoch": now,
                            "ttl": now + 31 * 86400,
                        },
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
            ]
            try:
                self.store.transact(TransactItems=operations)
                return
            except self.store.client.exceptions.TransactionCanceledException as exc:
                self._check_active(batch.grant)
                # Another attempt may have won even if a quota is now full.
                if self.store.control.get_item(Key=key, ConsistentRead=True).get("Item"):
                    continue
                reasons = exc.response.get("CancellationReasons", [])
                if any(r.get("Code") == "ConditionalCheckFailed" for r in reasons[5:9]):
                    raise IngressQuotaExceeded("ingress_quota") from None
        raise OSError("ingress_admission_busy")

    def persist(self, batch):
        grant = batch.grant
        if grant is None or grant.mapping != batch.mapping:
            raise PermissionError("invalid_grant")
        self._check_active(grant)
        receipt = self._receipt(batch)
        if receipt:
            return receipt
        mapping = batch.mapping
        prefix = f"proxy-raw/{mapping.user_id}/{mapping.namespace_id}/"
        references = []
        for row in batch.rows:
            if any(row[name] != getattr(mapping, name) for name in ["user_id", "namespace_id", "host_id"]):
                raise PermissionError("row_identity_mismatch")
            if not re.fullmatch(r"[0-9a-f]{64}", row["id"]):
                raise PermissionError("row_identity_mismatch")
            references.append(
                {
                    "key": prefix + "events/" + row["id"] + ".json",
                    "sha256": "0" * 64,
                    "version_id": "v" * 1024,
                }
            )
        manifest = {
            "user_id": mapping.user_id,
            "namespace_id": mapping.namespace_id,
            "host_id": mapping.host_id,
            "batch_id": batch.batch_id,
            "digest": batch.digest,
            "objects": references,
            "accepted_count": batch.accepted_count,
            "errors": batch.errors,
        }
        reserved_bytes = sum(len(encoded(row)) for row in batch.rows) + len(encoded(manifest))
        self._admit(batch, reserved_bytes)
        # Bound repeated S3 work for a poisoned/persistently failing admission.
        # Completed receipt replays above do not consume another attempt.
        try:
            self.store.control.update_item(
                Key={**self._receipt_key(mapping, batch.batch_id), "sk": "ADMISSION#" + batch.batch_id},
                UpdateExpression="ADD attempts :one",
                ExpressionAttributeValues={":one": 1},
                ConditionExpression=Attr("digest").eq(batch.digest)
                & Attr("ttl").gt(int(self.clock()))
                & (Attr("attempts").not_exists() | Attr("attempts").lt(self.limits.pending_attempts)),
            )
        except self.store.client.exceptions.ConditionalCheckFailedException:
            receipt = self._receipt(batch)
            if receipt:
                return receipt
            raise IngressQuotaExceeded("ingress_retry_budget") from None
        objects = []
        # Conditional writes deduplicate an event across different batch UUIDs.
        for ref, row in zip(references, batch.rows, strict=True):
            objects.append(self._put_immutable(ref["key"], row))
        manifest["objects"] = objects
        if sum(len(encoded(row)) for row in batch.rows) + len(encoded(manifest)) > reserved_bytes:
            raise OSError("reservation_size_mismatch")
        manifest_ref = self._put_immutable(prefix + "batches/" + batch.batch_id + ".json", manifest)
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, prefix + batch.batch_id))
        for _ in range(4):
            now = int(self.clock())
            operations = [
                *[
                    {
                        "ConditionCheck": {
                            "TableName": table.name,
                            "Key": key,
                            "ConditionExpression": condition,
                        }
                    }
                    for table, key, condition in self._guards(grant, now)
                ],
                {
                    "ConditionCheck": {
                        "TableName": self.store.control.name,
                        "Key": {
                            **self._receipt_key(mapping, batch.batch_id),
                            "sk": "ADMISSION#" + batch.batch_id,
                        },
                        "ConditionExpression": Attr("digest").eq(batch.digest) & Attr("ttl").gt(now),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": {
                            **self._receipt_key(mapping, batch.batch_id),
                            "digest": batch.digest,
                            "manifest": manifest_ref,
                            "job_id": job_id,
                            "created_epoch": now,
                            "ttl": now + 31 * 86400,
                        },
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": {
                            "pk": "INGEST_JOB#" + job_id,
                            "sk": "META",
                            "user_id": mapping.user_id,
                            "namespace_id": mapping.namespace_id,
                            "batch_id": batch.batch_id,
                            "manifest": manifest_ref,
                            "status": "queued",
                            # Isolated from the current worker's `pending` GSI query.
                            "dispatch_state": "proxy_pending",
                            "created_epoch": now,
                            "ttl": now + 31 * 86400,
                        },
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
            ]
            try:
                self.store.transact(TransactItems=operations)
                return DurableReceipt(batch.batch_id, batch.digest)
            except self.store.client.exceptions.TransactionCanceledException:
                self._check_active(grant)
                receipt = self._receipt(batch)
                if receipt:
                    return receipt
                # Bounded retries for transaction conflicts; never ACK exhaustion.
        raise OSError("ingress_commit_busy")

    def read_accepted(self, grant, batch_id):
        """Scoped, version-pinned recovery for a future analytics worker."""
        self._check_active(grant)
        return self._read_accepted(grant.mapping, batch_id)

    def worker_context(self, job_id):
        """Resolve only a persisted server job; no machine token is needed."""
        job_id = canonical_uuid(job_id)
        job = self._item("INGEST_JOB#" + job_id)
        if not job:
            raise LookupError("job_not_found")
        namespace = self._item("INGEST_NS#" + canonical_uuid(job["namespace_id"]))
        if not namespace:
            raise PermissionError("namespace_not_found")
        mapping = NamespaceMapping(**namespace["mapping"])
        if (
            mapping.user_id != job["user_id"]
            or mapping.namespace_id != job["namespace_id"]
            or namespace["mapping_hash"] != mapping_hash(mapping)
        ):
            raise PermissionError("job_identity_mismatch")
        receipt = self.store.control.get_item(
            Key=self._receipt_key(mapping, canonical_uuid(job["batch_id"])), ConsistentRead=True
        ).get("Item")
        if not receipt or receipt["job_id"] != job_id or receipt["manifest"] != job["manifest"]:
            raise PermissionError("job_receipt_mismatch")
        return mapping, job

    def worker_guards(self, mapping, now):
        # Same namespace/user/host/pause controls, independent of token rotation.
        guards = self._guards(IngressGrant(mapping, mapping.namespace_id, "0" * 64), now)
        return guards[:3] + guards[4:]

    def _read_accepted(self, mapping, batch_id):
        """Internal read: callers must hold a checked worker or ingress context."""
        batch_id = canonical_uuid(batch_id)
        key = self._receipt_key(mapping, batch_id)
        receipt = self.store.control.get_item(Key=key, ConsistentRead=True).get("Item")
        if not receipt:
            raise LookupError("accepted_batch_not_found")
        manifest = self.read_reference(mapping, receipt["manifest"], "proxy-raw")
        if (
            manifest["user_id"] != mapping.user_id
            or manifest["namespace_id"] != mapping.namespace_id
            or manifest["host_id"] != mapping.host_id
            or manifest["batch_id"] != batch_id
            or manifest["digest"] != receipt["digest"]
            or len(manifest["objects"]) > 128
        ):
            raise PermissionError("manifest_identity_mismatch")
        rows = [self.read_reference(mapping, ref, "proxy-raw") for ref in manifest["objects"]]
        for row in rows:
            if any(row[name] != getattr(mapping, name) for name in ["user_id", "namespace_id", "host_id"]):
                raise PermissionError("row_identity_mismatch")
        return rows

    def read_reference(self, mapping, ref, kind):
        if kind not in {"proxy-raw", "proxy-evidence"}:
            raise ValueError("invalid_object_kind")
        prefix = f"{kind}/{mapping.user_id}/{mapping.namespace_id}/"
        if not ref["key"].startswith(prefix) or not ref.get("version_id"):
            raise PermissionError("object_reference_mismatch")
        with self.s3.get_object(Bucket=self.bucket, Key=ref["key"], VersionId=ref["version_id"])[
            "Body"
        ] as body:
            raw = body.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("object_integrity_mismatch")
        return json.loads(raw)

    def pending_jobs(self):
        """Recovery enumeration; no SQS send or legacy-worker integration."""
        for page in self.store.client.get_paginator("query").paginate(
            TableName=self.store.control.name,
            IndexName="PendingJobs",
            KeyConditionExpression=Key("dispatch_state").eq("proxy_pending"),
        ):
            yield from page.get("Items", [])
