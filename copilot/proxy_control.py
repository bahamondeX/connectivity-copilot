"""Owned namespace/token control plane. Plain machine credentials return once.

All ownership selectors originate from a verified Cognito principal. Index and
credential writes are one transaction; token digests are never API responses.
"""

import hashlib
import json
import secrets
import time
import uuid
from dataclasses import asdict

from boto3.dynamodb.conditions import Attr, Key

from .identity import subject
from .proxy_events import NamespaceMapping, canonical_uuid
from .proxy_store import mapping_hash

SETTLE_SECONDS = 1020


class ProxyControlConflict(ValueError):
    pass


class TokenAlreadyIssued(ProxyControlConflict):
    """Idempotent replay cannot recover a plaintext secret."""


class ProxyControlQuota(ValueError):
    pass


class ProxyControl:
    def __init__(self, source, *, clock=time.time):
        self.source, self.store, self.clock = source, source.store, clock

    def _query(self, pk, prefix):
        for page in self.store.client.get_paginator("query").paginate(
            TableName=self.store.control.name,
            KeyConditionExpression=Key("pk").eq(pk) & Key("sk").begins_with(prefix),
            ConsistentRead=True,
        ):
            yield from page.get("Items", [])

    def _read(self, pk, sk="META"):
        return self.store.control.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")

    def _owned(self, principal, namespace_id, *, include_deleted=False):
        self.store.profile(principal)
        namespace_id = canonical_uuid(namespace_id)
        item = self._read("INGEST_NS#" + namespace_id)
        if (
            not item
            or item.get("mapping", {}).get("user_id") != subject(principal.user_id)
            or (item.get("deleted") and not include_deleted)
        ):
            raise LookupError("namespace_not_found")
        mapping = NamespaceMapping(**item["mapping"])
        if mapping.namespace_id != namespace_id or item.get("mapping_hash") != mapping_hash(mapping):
            raise PermissionError("namespace_integrity_mismatch")
        return mapping, item

    def owned_namespaces(self, user_id, *, include_deleted=False):
        """Internal erasure discovery; caller must supply its server-owned sub."""
        return [
            item
            for item in self._query("USER#" + subject(user_id), "INGEST_NS#")
            if include_deleted or not item.get("deleted")
        ]

    def list_namespaces(self, principal):
        self.store.profile(principal)
        result = []
        for index in self.owned_namespaces(principal.user_id):
            _, record = self._owned(principal, index["namespace_id"])
            result.append(self.public_namespace(record))
        return result

    @staticmethod
    def public_namespace(record):
        mapping = record["mapping"]
        return {
            "namespace_id": mapping["namespace_id"],
            "host_id": mapping["host_id"],
            "route_id": mapping["route_id"],
            "upstream_id": mapping["upstream_id"],
            "transport": mapping["transport"],
            "enabled": record["enabled"],
            "created_epoch": int(record["created_epoch"]),
            "host_config_version": int(record["host_config_version"]),
        }

    def _write_guards(self, principal, host_id, version):
        now = int(self.clock())
        return [
            {
                "ConditionCheck": {
                    "TableName": self.store.users.name,
                    "Key": {"user_id": subject(principal.user_id)},
                    "ConditionExpression": Attr("enabled").eq(True) & Attr("deleted").eq(False),
                }
            },
            {
                "ConditionCheck": {
                    "TableName": self.store.hosts.name,
                    "Key": {"user_id": principal.user_id, "host_id": canonical_uuid(host_id)},
                    "ConditionExpression": Attr("enabled").eq(True)
                    & Attr("deleted").eq(False)
                    & Attr("config_version").eq(version)
                    & Attr("verification.status").eq("verified")
                    & Attr("verification.expires_at").gt(now),
                }
            },
            {
                "ConditionCheck": {
                    "TableName": self.store.control.name,
                    "Key": {"pk": "SYSTEM", "sk": "SETTINGS"},
                    "ConditionExpression": Attr("paused").not_exists() | Attr("paused").eq(False),
                }
            },
        ]

    def create_namespace(
        self, principal, host_id, route_id, upstream_id=None, transport="unknown", *, idempotency_key
    ):
        self.store.enabled(principal)
        host = self.store.get_host(principal, canonical_uuid(host_id))
        if host.get("verification", {}).get("status") != "verified" or int(
            host["verification"].get("expires_at", 0)
        ) <= int(self.clock()):
            raise PermissionError("verified_host_required")
        key = canonical_uuid(idempotency_key)
        namespace_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL, "connectivity-namespace-v1/" + subject(principal.user_id) + "/" + key
            )
        )
        mapping = NamespaceMapping(
            principal.user_id, namespace_id, host["host_id"], route_id, upstream_id, transport
        )
        record = {
            "pk": "INGEST_NS#" + namespace_id,
            "sk": "META",
            "mapping": asdict(mapping),
            "mapping_hash": mapping_hash(mapping),
            "host_config_version": int(host["config_version"]),
            "enabled": True,
            "deleted": False,
            "created_epoch": int(self.clock()),
            "token_version": 0,
            "token_slots": {},
        }
        existing = self._read(record["pk"])
        if existing:
            if (
                existing.get("mapping_hash") != record["mapping_hash"]
                or existing.get("deleted")
                or int(existing["host_config_version"]) != int(host["config_version"])
            ):
                raise ProxyControlConflict("namespace_request_conflict")
            return self.public_namespace(existing)
        index = {
            "pk": "USER#" + principal.user_id,
            "sk": "INGEST_NS#" + namespace_id,
            "namespace_id": namespace_id,
            "host_id": host["host_id"],
            "deleted": False,
        }
        try:
            self.store.transact(
                TransactItems=[
                    *self._write_guards(principal, host["host_id"], int(host["config_version"])),
                    {
                        "Update": {
                            "TableName": self.store.control.name,
                            "Key": {"pk": "USER#" + principal.user_id, "sk": "PROXY_LIMITS"},
                            "UpdateExpression": "ADD active_namespaces :one",
                            "ExpressionAttributeValues": {":one": 1},
                            "ConditionExpression": Attr("active_namespaces").not_exists()
                            | Attr("active_namespaces").lt(3),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.store.control.name,
                            "Item": record,
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.store.control.name,
                            "Item": index,
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                ]
            )
        except self.store.client.exceptions.TransactionCanceledException:
            existing = self._read(record["pk"])
            if (
                existing
                and existing.get("mapping_hash") == record["mapping_hash"]
                and not existing.get("deleted")
                and int(existing["host_config_version"]) == int(host["config_version"])
            ):
                return self.public_namespace(existing)
            raise ProxyControlQuota("namespace_limit_or_state_changed") from None
        return self.public_namespace(record)

    def list_tokens(self, principal, namespace_id):
        mapping, _ = self._owned(principal, namespace_id)
        now = int(self.clock())
        return [
            {
                "token_id": item["token_id"],
                "created_epoch": int(item["created_epoch"]),
                "expires_at": int(item["expires_at"]),
                "status": "revoked"
                if not item.get("enabled")
                else "expired"
                if int(item["expires_at"]) <= now
                else "active",
            }
            for item in self._query(f"INGEST#{mapping.user_id}#{mapping.namespace_id}", "TOKEN#")
        ]

    def issue_token(
        self, principal, namespace_id, *, ttl_seconds=86400, idempotency_key, replace_token_id=None
    ):
        if type(ttl_seconds) is not int or not 3600 <= ttl_seconds <= 604800:
            raise ValueError("invalid_token_ttl")
        request = canonical_uuid(idempotency_key)
        replace_token_id = canonical_uuid(replace_token_id) if replace_token_id else None
        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "namespace_id": namespace_id,
                    "ttl_seconds": ttl_seconds,
                    "replace_token_id": replace_token_id,
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        replay_key = {"pk": "USER#" + subject(principal.user_id), "sk": "TOKEN_ISSUE#" + request}
        for _ in range(4):
            mapping, ns = self._owned(principal, namespace_id)
            self.store.enabled(principal)
            prior = self._read(**{"pk": replay_key["pk"], "sk": replay_key["sk"]})
            if prior:
                if prior["request_hash"] != request_hash:
                    raise ProxyControlConflict("token_request_conflict")
                raise TokenAlreadyIssued("token_already_issued_secret_not_retrievable")
            now = int(self.clock())
            slots = dict(ns.get("token_slots", {}))
            old_index = None
            if replace_token_id:
                old_index = self._read(
                    f"INGEST#{mapping.user_id}#{mapping.namespace_id}", "TOKEN#" + replace_token_id
                )
                if not old_index or not old_index.get("enabled") or int(old_index["expires_at"]) <= now:
                    raise LookupError("active_token_not_found")
                slot = next(
                    (key for key, value in slots.items() if value["token_id"] == replace_token_id), None
                )
                if slot is None:
                    raise PermissionError("token_slot_mismatch")
            else:
                slot = next(
                    (
                        str(i)
                        for i in range(4)
                        if str(i) not in slots or int(slots[str(i)]["expires_at"]) <= now
                    ),
                    None,
                )
                if slot is None:
                    raise ProxyControlQuota("active_token_limit")
            token_id = str(uuid.uuid4())
            token = "cc_ingest_v1." + token_id + "." + secrets.token_urlsafe(32)
            expires = now + ttl_seconds
            slots[slot] = {"token_id": token_id, "expires_at": expires}
            common = {
                "token_id": token_id,
                "user_id": mapping.user_id,
                "namespace_id": mapping.namespace_id,
                "scope": "proxy:ingest",
                "enabled": True,
                "deleted": False,
                "created_epoch": now,
                "expires_at": expires,
                "ttl": expires + 86400,
            }
            meta = {
                **common,
                "pk": "INGEST_TOKEN#" + token_id,
                "sk": "META",
                "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            }
            index = {
                **common,
                "pk": f"INGEST#{mapping.user_id}#{mapping.namespace_id}",
                "sk": "TOKEN#" + token_id,
            }
            operations = [
                *self._write_guards(principal, mapping.host_id, int(ns["host_config_version"])),
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": {"pk": ns["pk"], "sk": "META"},
                        "UpdateExpression": "SET token_slots=:slots, token_version=:next",
                        "ExpressionAttributeValues": {":slots": slots, ":next": int(ns["token_version"]) + 1},
                        "ConditionExpression": Attr("enabled").eq(True)
                        & Attr("deleted").eq(False)
                        & Attr("mapping_hash").eq(mapping_hash(mapping))
                        & Attr("token_version").eq(ns["token_version"]),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": meta,
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": index,
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
                {
                    "Put": {
                        "TableName": self.store.control.name,
                        "Item": {
                            **replay_key,
                            "request_hash": request_hash,
                            "token_id": token_id,
                            "namespace_id": mapping.namespace_id,
                            "ttl": now + 31 * 86400,
                        },
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
            ]
            if old_index:
                for old_key in [
                    {"pk": "INGEST_TOKEN#" + replace_token_id, "sk": "META"},
                    {"pk": index["pk"], "sk": "TOKEN#" + replace_token_id},
                ]:
                    operations.append(
                        {
                            "Update": {
                                "TableName": self.store.control.name,
                                "Key": old_key,
                                "UpdateExpression": "SET enabled=:no, deleted=:yes, #ttl=:ttl",
                                "ExpressionAttributeNames": {"#ttl": "ttl"},
                                "ExpressionAttributeValues": {
                                    ":no": False,
                                    ":yes": True,
                                    ":ttl": now + 86400,
                                },
                                "ConditionExpression": Attr("user_id").eq(mapping.user_id)
                                & Attr("namespace_id").eq(mapping.namespace_id)
                                & Attr("enabled").eq(True),
                            }
                        }
                    )
            try:
                self.store.transact(TransactItems=operations)
                return {
                    "token_id": token_id,
                    "token": token,
                    "expires_at": expires,
                    "scope": "proxy:ingest",
                    "secret_returned_once": True,
                }
            except self.store.client.exceptions.TransactionCanceledException:
                continue
        raise ProxyControlConflict("token_state_changed_retry_with_new_request_only_if_unissued")

    def revoke_token(self, principal, namespace_id, token_id):
        token_id = canonical_uuid(token_id)
        for _ in range(4):
            mapping, ns = self._owned(principal, namespace_id)
            pk = f"INGEST#{mapping.user_id}#{mapping.namespace_id}"
            record = self._read(pk, "TOKEN#" + token_id)
            if not record:
                raise LookupError("token_not_found")
            if not record.get("enabled"):
                return {"token_id": token_id, "status": "revoked"}
            slots = {key: value for key, value in ns["token_slots"].items() if value["token_id"] != token_id}
            ops = [
                {
                    "Update": {
                        "TableName": self.store.control.name,
                        "Key": {"pk": ns["pk"], "sk": "META"},
                        "UpdateExpression": "SET token_slots=:slots, token_version=:next",
                        "ExpressionAttributeValues": {":slots": slots, ":next": int(ns["token_version"]) + 1},
                        "ConditionExpression": Attr("token_version").eq(ns["token_version"])
                        & Attr("deleted").eq(False),
                    }
                }
            ]
            for key in [
                {"pk": "INGEST_TOKEN#" + token_id, "sk": "META"},
                {"pk": pk, "sk": "TOKEN#" + token_id},
            ]:
                ops.append(
                    {
                        "Update": {
                            "TableName": self.store.control.name,
                            "Key": key,
                            "UpdateExpression": "SET enabled=:no, deleted=:yes, #ttl=:ttl",
                            "ExpressionAttributeNames": {"#ttl": "ttl"},
                            "ExpressionAttributeValues": {
                                ":no": False,
                                ":yes": True,
                                ":ttl": int(self.clock()) + 86400,
                            },
                            "ConditionExpression": Attr("user_id").eq(mapping.user_id)
                            & Attr("namespace_id").eq(mapping.namespace_id),
                        }
                    }
                )
            try:
                self.store.transact(TransactItems=ops)
                return {"token_id": token_id, "status": "revoked"}
            except self.store.client.exceptions.TransactionCanceledException:
                continue
        raise ProxyControlConflict("token_state_changed")

    def disable_namespace(self, principal, namespace_id):
        mapping, ns = self._owned(principal, namespace_id, include_deleted=True)
        return self._queue_namespace(mapping, ns)

    def queue_owner_purges(self, user_id, host_id=None):
        """Internal deletion-job hook: works after user/host tombstoning.

        The identity comes exclusively from a durable tenant deletion job, never
        a request body. Retain owner indexes until physical erasure is verified.
        """
        user_id = subject(user_id)
        host_id = canonical_uuid(host_id) if host_id else None
        requests = []
        for index in self.owned_namespaces(user_id, include_deleted=True):
            if host_id and index["host_id"] != host_id:
                continue
            ns = self._read("INGEST_NS#" + canonical_uuid(index["namespace_id"]))
            if not ns:
                raise PermissionError("missing_owned_namespace_requires_reconciliation")
            mapping = NamespaceMapping(**ns["mapping"])
            if (
                mapping.user_id != user_id
                or mapping.host_id != index["host_id"]
                or mapping.namespace_id != index["namespace_id"]
                or mapping_hash(mapping) != ns.get("mapping_hash")
            ):
                raise PermissionError("namespace_integrity_mismatch")
            requests.append(self._queue_namespace(mapping, ns))
        return requests

    def _queue_namespace(self, mapping, ns):
        if ns.get("deleted"):
            return {"status": "access_revoked_purge_queued", "request_id": ns["purge_request"]}
        request = str(uuid.uuid4())
        now = int(self.clock())
        try:
            self.store.transact(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.store.control.name,
                            "Key": {"pk": ns["pk"], "sk": "META"},
                            "UpdateExpression": "SET enabled=:no, deleted=:yes, purge_request=:request, purge_state=:state, purge_not_before=:after",
                            "ExpressionAttributeValues": {
                                ":no": False,
                                ":yes": True,
                                ":request": request,
                                ":state": "settling",
                                ":after": now + SETTLE_SECONDS,
                            },
                            "ConditionExpression": Attr("mapping_hash").eq(mapping_hash(mapping))
                            & Attr("deleted").eq(False),
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.store.control.name,
                            "Key": {"pk": "USER#" + mapping.user_id, "sk": "PROXY_LIMITS"},
                            "UpdateExpression": "ADD active_namespaces :minus",
                            "ExpressionAttributeValues": {":minus": -1},
                            "ConditionExpression": Attr("active_namespaces").gt(0),
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.store.control.name,
                            "Key": {
                                "pk": "USER#" + mapping.user_id,
                                "sk": "INGEST_NS#" + mapping.namespace_id,
                            },
                            "UpdateExpression": "SET deleted=:yes",
                            "ExpressionAttributeValues": {":yes": True},
                            "ConditionExpression": Attr("namespace_id").eq(mapping.namespace_id),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.store.control.name,
                            "Item": {
                                "pk": "INGEST_PURGE#" + request,
                                "sk": "META",
                                "request_id": request,
                                "user_id": mapping.user_id,
                                "namespace_id": mapping.namespace_id,
                                "mapping": asdict(mapping),
                                "status": "queued",
                                "dispatch_state": "proxy_purge_pending",
                                "created_epoch": now,
                                "not_before": now + SETTLE_SECONDS,
                            },
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                ]
            )
        except self.store.client.exceptions.TransactionCanceledException:
            winner = self._read(ns["pk"])
            if winner and winner.get("mapping_hash") == mapping_hash(mapping) and winner.get("purge_request"):
                return {"status": "access_revoked_purge_queued", "request_id": winner["purge_request"]}
            raise ProxyControlConflict("namespace_state_changed") from None
        return {"status": "access_revoked_purge_queued", "request_id": request}

    def list_jobs(self, principal, namespace_id, *, after_batch_id=None, limit=25):
        mapping, _ = self._owned(principal, namespace_id)
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("invalid_limit")
        pk = f"INGEST#{mapping.user_id}#{mapping.namespace_id}"
        args = {
            "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with("BATCH#"),
            "Limit": limit,
            "ConsistentRead": True,
        }
        if after_batch_id:
            args["ExclusiveStartKey"] = {"pk": pk, "sk": "BATCH#" + canonical_uuid(after_batch_id)}
        page = self.store.control.query(**args)
        result = [
            {
                "job_id": canonical_uuid(receipt["job_id"]),
                **self.job_status(principal, namespace_id, receipt["job_id"]),
            }
            for receipt in page.get("Items", [])
        ]
        last = page.get("LastEvaluatedKey")
        return {"items": result, "next_batch_id": last["sk"].removeprefix("BATCH#") if last else None}

    def job_status(self, principal, namespace_id, job_id):
        mapping, _ = self._owned(principal, namespace_id)
        job = self._read("INGEST_JOB#" + canonical_uuid(job_id))
        if (
            not job
            or job.get("user_id") != mapping.user_id
            or job.get("namespace_id") != mapping.namespace_id
        ):
            raise LookupError("job_not_found")
        return {
            key: job[key]
            for key in [
                "status",
                "phase",
                "query_id",
                "query_ids",
                "error_code",
                "created_epoch",
                "retention_excluded",
            ]
            if key in job
        }

    def evidence(self, principal, namespace_id, job_id):
        job_id = canonical_uuid(job_id)
        mapping, _ = self._owned(principal, namespace_id)
        self.job_status(principal, namespace_id, job_id)
        job = self._read("INGEST_JOB#" + job_id)
        if job["status"] != "done" or not job.get("evidence_ref"):
            raise LookupError("evidence_not_ready")
        evidence = self.source.read_reference(mapping, job["evidence_ref"], "proxy-evidence")
        if (
            evidence.get("user_id") != mapping.user_id
            or evidence.get("namespace_id") != mapping.namespace_id
            or evidence.get("host_id") != mapping.host_id
            or evidence.get("query_id") != job.get("query_id", job.get("query_ids", [None])[-1])
        ):
            raise PermissionError("evidence_identity_mismatch")
        return evidence
