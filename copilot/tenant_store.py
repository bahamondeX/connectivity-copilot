"""Tenant-owned keys, conditional transactions and server-controlled beta quotas."""

import hashlib
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Attr, ConditionBase, ConditionExpressionBuilder, Key

from .identity import subject
from .network_security import normalize_url
from .tenant_queries import identifier


def quota_metric():
    # EMF uses the existing log stream; no user identifiers or extra IAM grant.
    print(
        json.dumps(
            {
                "_aws": {
                    "Timestamp": int(time.time() * 1000),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": "ConnectivityCopilot",
                            "Dimensions": [["Component"]],
                            "Metrics": [{"Name": "QuotaRejections", "Unit": "Count"}],
                        }
                    ],
                },
                "Component": "TenantState",
                "QuotaRejections": 1,
            }
        )
    )


class QuotaExceeded(ValueError):
    def __init__(self, message):
        super().__init__(message)
        quota_metric()


class TenantStore:
    def __init__(
        self,
        db,
        users="connectivity-copilot-users",
        hosts="connectivity-copilot-hosts",
        control="connectivity-copilot-control",
    ):
        self.db = db
        self.users = db.Table(users)
        self.hosts = db.Table(hosts)
        self.control = db.Table(control)
        self.client = db.meta.client

    def transact(self, *, TransactItems):
        # Resource condition injection otherwise puts transaction placeholders at
        # the request root. Compile each action with the SDK builder explicitly.
        for operation in TransactItems:
            value = next(iter(operation.values()))
            condition = value.get("ConditionExpression")
            if isinstance(condition, ConditionBase):
                built = ConditionExpressionBuilder().build_expression(condition)
                value["ConditionExpression"] = built.condition_expression
                if built.attribute_name_placeholders:
                    value["ExpressionAttributeNames"] = {
                        **value.get("ExpressionAttributeNames", {}),
                        **built.attribute_name_placeholders,
                    }
                if built.attribute_value_placeholders:
                    value["ExpressionAttributeValues"] = {
                        **value.get("ExpressionAttributeValues", {}),
                        **built.attribute_value_placeholders,
                    }
        return self.client.transact_write_items(TransactItems=TransactItems)

    def profile(self, principal):
        user = subject(principal.user_id)
        item = self.users.get_item(Key={"user_id": user}, ConsistentRead=True).get("Item")
        if not item or item.get("deleted"):
            raise PermissionError("Account unavailable")
        return item

    def ensure_user(self, principal):
        user = subject(principal.user_id)
        existing = self.users.get_item(Key={"user_id": user}, ConsistentRead=True).get("Item")
        if existing:
            if existing.get("deleted"):
                raise PermissionError("Account deleted")
            return existing
        profile = {
            "user_id": user,
            "email": principal.email,
            "cognito_username": getattr(principal, "username", "") or user,
            "enabled": True,
            "deleted": False,
            "host_count": 0,
            "host_limit": 3,
            "min_interval": 300,
            "analyses_per_day": 2,
            "daily_budget_microusd": 500000,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            self.transact(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.control.name,
                            "Key": {"pk": "SYSTEM", "sk": "USERS"},
                            "UpdateExpression": "ADD #n :one",
                            "ExpressionAttributeNames": {"#n": "count"},
                            "ExpressionAttributeValues": {":one": 1},
                            "ConditionExpression": Attr("count").not_exists() | Attr("count").lt(10),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.users.name,
                            "Item": profile,
                            "ConditionExpression": Attr("user_id").not_exists(),
                        }
                    },
                ]
            )
        except self.client.exceptions.TransactionCanceledException:
            existing = self.users.get_item(Key={"user_id": user}, ConsistentRead=True).get("Item")
            if existing and not existing.get("deleted"):
                return existing
            raise QuotaExceeded("Beta capacity reached") from None
        return profile

    def enabled(self, principal):
        profile = self.profile(principal)
        settings = self.control.get_item(Key={"pk": "SYSTEM", "sk": "SETTINGS"}, ConsistentRead=True).get(
            "Item", {}
        )
        if not profile.get("enabled") or settings.get("paused"):
            raise PermissionError("Collection paused")
        return profile

    def list_hosts(self, principal, include_deleted=False):
        items: list[dict] = []
        params: dict = {
            "KeyConditionExpression": Key("user_id").eq(subject(principal.user_id)),
            "ConsistentRead": True,
        }
        while True:
            response = self.hosts.query(**params)
            items.extend(v for v in response["Items"] if include_deleted or not v.get("deleted"))
            if not response.get("LastEvaluatedKey"):
                return items
            params["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    def get_host(self, principal, host_id):
        item = self.hosts.get_item(
            Key={"user_id": subject(principal.user_id), "host_id": identifier(host_id)}, ConsistentRead=True
        ).get("Item")
        if not item or item.get("deleted"):
            raise LookupError("Host not found")
        return item

    def create_host(self, principal, url, label="", interval_seconds=300):
        profile = self.enabled(principal)
        if type(interval_seconds) is not int or not int(profile["min_interval"]) <= interval_seconds <= 86400:
            raise ValueError("Interval must respect quota and be at most one day")
        host = {
            "user_id": principal.user_id,
            "host_id": str(uuid.uuid4()),
            "url": normalize_url(url),
            "label": label[:80],
            "interval_seconds": interval_seconds,
            "enabled": True,
            "deleted": False,
            "probe_profile": "passive",
            "config_version": 1,
            "next_due_at": 0,
            "verification": {
                "method": None,
                "token": secrets.token_urlsafe(32),
                "status": "unverified",
                "verified_at": None,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            self.transact(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.users.name,
                            "Key": {"user_id": principal.user_id},
                            "UpdateExpression": "ADD host_count :one",
                            "ExpressionAttributeValues": {":one": 1},
                            "ConditionExpression": Attr("host_count").lt(int(profile["host_limit"]))
                            & Attr("deleted").eq(False),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.hosts.name,
                            "Item": host,
                            "ConditionExpression": Attr("host_id").not_exists(),
                        }
                    },
                ]
            )
        except self.client.exceptions.TransactionCanceledException:
            raise QuotaExceeded("Host quota reached") from None
        return host

    def replace_host(self, principal, host_id, changes):
        if set(changes) - {"url", "label", "interval_seconds", "enabled"}:
            raise ValueError("Server-owned host field")
        profile = self.profile(principal)
        host = self.get_host(principal, host_id)
        version = host["config_version"]
        if "interval_seconds" in changes:
            value = changes["interval_seconds"]
            if type(value) is not int or not int(profile["min_interval"]) <= value <= 86400:
                raise ValueError("Interval quota")
        if "enabled" in changes and type(changes["enabled"]) is not bool:
            raise ValueError("enabled must be boolean")
        if "url" in changes:
            changes = {**changes, "url": normalize_url(changes["url"])}
            if host["url"] != changes["url"]:
                host["verification"] = {
                    "method": None,
                    "token": secrets.token_urlsafe(32),
                    "status": "unverified",
                    "verified_at": None,
                }
                host.pop("bootstrap_approved", None)
        host.update(changes)
        host["config_version"] = version + 1
        self.hosts.put_item(
            Item=host, ConditionExpression=Attr("config_version").eq(version) & Attr("deleted").eq(False)
        )
        return host

    def delete_host(self, principal, host_id):
        host = self.get_host(principal, host_id)
        purge = {
            "action": "purge_host",
            "user_id": principal.user_id,
            "host_id": host_id,
            "job_id": str(uuid.uuid4()),
        }
        self.transact(
            TransactItems=[
                {
                    "Put": {
                        "TableName": self.control.name,
                        "Item": self.job_item(purge),
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
                {
                    "Update": {
                        "TableName": self.hosts.name,
                        "Key": {"user_id": principal.user_id, "host_id": host_id},
                        "UpdateExpression": "SET deleted = :yes, enabled = :no",
                        "ExpressionAttributeValues": {":yes": True, ":no": False},
                        "ConditionExpression": Attr("deleted").eq(False),
                    }
                },
                {
                    "Update": {
                        "TableName": self.users.name,
                        "Key": {"user_id": principal.user_id},
                        "UpdateExpression": "ADD host_count :minus",
                        "ExpressionAttributeValues": {":minus": -1},
                        "ConditionExpression": Attr("host_count").gt(0),
                    }
                },
            ]
        )
        return {**host, "purge_job_id": purge["job_id"]}

    def verification_slot(self, principal, host_id, now=None):
        now = int(now or time.time())
        self.get_host(principal, host_id)
        try:
            self.hosts.update_item(
                Key={"user_id": principal.user_id, "host_id": host_id},
                UpdateExpression="SET last_verify_at = :now",
                ExpressionAttributeValues={":now": now},
                ConditionExpression=Attr("last_verify_at").not_exists()
                | Attr("last_verify_at").lte(now - 300),
            )
        except self.client.exceptions.ConditionalCheckFailedException:
            raise QuotaExceeded("Verification is limited to once per five minutes") from None

    def mark_verified(self, principal, host_id, token, method):
        if method not in {"dns_txt", "http_file"}:
            raise ValueError("Unsupported ownership method")
        self.hosts.update_item(
            Key={"user_id": subject(principal.user_id), "host_id": identifier(host_id)},
            UpdateExpression="SET verification = :proof",
            ExpressionAttributeValues={
                ":proof": {
                    "method": method,
                    "token": token,
                    "status": "verified",
                    "verified_at": datetime.now(timezone.utc).isoformat(),
                    "expires_at": int(time.time()) + 2592000,
                }
            },
            ConditionExpression=Attr("verification.token").eq(token) & Attr("deleted").eq(False),
        )
        return self.get_host(principal, host_id)

    def budget_updates(self, principal, cost, now):
        profile = self.profile(principal)
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        caps = [
            ("USER#" + principal.user_id, int(profile.get("daily_budget_microusd", 500000))),
            ("SYSTEM", int(os.environ.get("GLOBAL_DAILY_BUDGET_MICROUSD", "750000"))),
        ]
        result = []
        for owner, cap in caps:
            if cost > cap:
                raise QuotaExceeded("Daily estimated cost budget reached")
            result.append(
                {
                    "Update": {
                        "TableName": self.control.name,
                        "Key": {"pk": owner, "sk": "COST#" + day},
                        "UpdateExpression": "ADD used_microusd :cost SET #ttl = :ttl",
                        "ExpressionAttributeNames": {"#ttl": "ttl"},
                        "ExpressionAttributeValues": {":cost": cost, ":ttl": int(now) + 172800},
                        "ConditionExpression": Attr("used_microusd").not_exists()
                        | Attr("used_microusd").lte(cap - cost),
                    }
                }
            )
        return result

    def reserve_baseline(self, principal, host_id, query_digest, now=None):
        """Charge a maximum-100MB read once per stable server-built query digest.

        A duplicate reservation may repeat only the identical Athena client token;
        it does not authorize another query or bypass account/host revocation.
        """
        now = int(time.time() if now is None else now)
        self.enabled(principal)
        host = self.get_host(principal, host_id)
        if not host.get("enabled"):
            raise PermissionError("Host collection paused")
        if (
            not isinstance(query_digest, str)
            or len(query_digest) != 64
            or any(char not in "0123456789abcdef" for char in query_digest)
        ):
            raise ValueError("Invalid server query digest")
        key = {"pk": "USER#" + subject(principal.user_id), "sk": "BASELINE#" + query_digest}
        existing = self.control.get_item(Key=key, ConsistentRead=True).get("Item")
        if existing:
            if existing.get("host_id") != host_id or existing.get("query_digest") != query_digest:
                raise ValueError("Baseline reservation mismatch")
            return query_digest
        try:
            self.transact(
                TransactItems=[
                    *self.budget_updates(principal, 500, now),
                    {
                        "ConditionCheck": {
                            "TableName": self.users.name,
                            "Key": {"user_id": principal.user_id},
                            "ConditionExpression": Attr("enabled").eq(True) & Attr("deleted").eq(False),
                        }
                    },
                    {
                        "ConditionCheck": {
                            "TableName": self.hosts.name,
                            "Key": {"user_id": principal.user_id, "host_id": identifier(host_id)},
                            "ConditionExpression": Attr("enabled").eq(True)
                            & Attr("deleted").eq(False)
                            & Attr("config_version").eq(host["config_version"]),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.control.name,
                            "Item": {
                                **key,
                                "host_id": host_id,
                                "query_digest": query_digest,
                                "created_epoch": now,
                                "ttl": now + 172800,
                            },
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                ]
            )
        except self.client.exceptions.TransactionCanceledException:
            existing = self.control.get_item(Key=key, ConsistentRead=True).get("Item")
            if (
                not existing
                or existing.get("host_id") != host_id
                or existing.get("query_digest") != query_digest
            ):
                raise QuotaExceeded("Baseline read budget or ownership guard rejected") from None
            self.enabled(principal)
            self.get_host(principal, host_id)
        return query_digest

    def job_item(self, payload, now=None):
        now = int(now or time.time())
        return {
            "pk": "JOB#" + identifier(payload["job_id"]),
            "sk": "META",
            "user_id": subject(payload["user_id"]),
            "payload": payload,
            "status": "queued",
            "dispatch_state": "pending",
            "created_epoch": now,
            "ttl": now + 604800,
        }

    def claim_probe(self, host, now):
        principal = type("JobPrincipal", (), {"user_id": host["user_id"]})()
        self.enabled(principal)
        interval = int(host["interval_seconds"])
        slot = int(now) // interval
        job = {
            "action": "probe",
            "user_id": host["user_id"],
            "host_id": host["host_id"],
            "slot": slot,
            "config_version": int(host["config_version"]),
        }
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(sorted(job.items()))))
        job["job_id"] = job_id
        try:
            self.transact(
                TransactItems=[
                    *self.budget_updates(principal, 500, int(now)),
                    {
                        "Update": {
                            "TableName": self.hosts.name,
                            "Key": {"user_id": host["user_id"], "host_id": host["host_id"]},
                            "UpdateExpression": "SET next_due_at = :next, last_slot = :slot",
                            "ExpressionAttributeValues": {":next": int(now) + interval, ":slot": slot},
                            "ConditionExpression": Attr("enabled").eq(True)
                            & Attr("deleted").eq(False)
                            & Attr("next_due_at").lte(int(now))
                            & Attr("config_version").eq(host["config_version"]),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.control.name,
                            "Item": {
                                "pk": "JOB#" + job_id,
                                "sk": "META",
                                "user_id": host["user_id"],
                                "status": "queued",
                                "dispatch_state": "pending",
                                "created_epoch": int(now),
                                "payload": job,
                                "ttl": int(now) + 604800,
                            },
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                ]
            )
        except self.client.exceptions.TransactionCanceledException as exc:
            if any(
                reason.get("Code") == "ConditionalCheckFailed"
                for reason in exc.response.get("CancellationReasons", [])[:2]
            ):
                quota_metric()
            return None
        return job

    def reserve_analysis(
        self,
        principal,
        request_id,
        now=None,
        question="Resume la evidencia observada y sus limitaciones.",
        language="es",
    ):
        profile = self.enabled(principal)
        if not isinstance(question, str) or len(question) > 600:
            raise ValueError("Invalid question")
        if not isinstance(language, str) or language not in {"es", "en"}:
            raise ValueError("Invalid language")
        if int(profile["analyses_per_day"]) <= 0:
            raise QuotaExceeded("Analyses disabled")
        request_id = identifier(request_id)
        day = datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y-%m-%d")
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, principal.user_id + day + request_id))
        key = {"pk": "JOB#" + job_id, "sk": "META"}
        existing = self.control.get_item(Key=key, ConsistentRead=True).get("Item")
        if existing:
            return {"action": "analyze", "job_id": job_id, "user_id": principal.user_id, "duplicate": True}
        try:
            self.transact(
                TransactItems=[
                    *self.budget_updates(principal, 10000, int(now or time.time())),
                    {
                        "Update": {
                            "TableName": self.control.name,
                            "Key": {"pk": "USER#" + principal.user_id, "sk": "ANALYSIS#" + day},
                            "UpdateExpression": "ADD used :one SET #ttl = :ttl",
                            "ExpressionAttributeNames": {"#ttl": "ttl"},
                            "ExpressionAttributeValues": {
                                ":one": 1,
                                ":ttl": int(now or time.time()) + 172800,
                            },
                            "ConditionExpression": Attr("used").not_exists()
                            | Attr("used").lt(int(profile["analyses_per_day"])),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.control.name,
                            "Item": {
                                **key,
                                "user_id": principal.user_id,
                                "status": "queued",
                                "dispatch_state": "pending",
                                "created_epoch": int(now or time.time()),
                                "payload": {
                                    "action": "analyze",
                                    "user_id": principal.user_id,
                                    "job_id": job_id,
                                    "question": question,
                                    "language": language,
                                },
                                "ttl": int(now or time.time()) + 604800,
                            },
                            "ConditionExpression": Attr("pk").not_exists(),
                        }
                    },
                ]
            )
        except self.client.exceptions.TransactionCanceledException:
            if self.control.get_item(Key=key, ConsistentRead=True).get("Item"):
                return {
                    "action": "analyze",
                    "job_id": job_id,
                    "user_id": principal.user_id,
                    "duplicate": True,
                }
            raise QuotaExceeded("Daily analysis quota reached") from None
        return {"action": "analyze", "job_id": job_id, "user_id": principal.user_id, "duplicate": False}

    def persist_job(self, payload):
        if payload.get("action") not in {"probe", "analyze", "purge_host", "purge_user"}:
            raise ValueError("Unknown job action")
        user = subject(payload["user_id"])
        job_id = identifier(payload.get("job_id") or str(uuid.uuid4()))
        payload = {**payload, "job_id": job_id}
        self.control.update_item(
            Key={"pk": "JOB#" + job_id, "sk": "META"},
            UpdateExpression="SET user_id = :user, payload = :payload, dispatch_state = :pending, created_epoch = if_not_exists(created_epoch, :now), #ttl = if_not_exists(#ttl, :ttl), #status = if_not_exists(#status, :queued)",
            ExpressionAttributeNames={"#ttl": "ttl", "#status": "status"},
            ExpressionAttributeValues={
                ":user": user,
                ":payload": payload,
                ":pending": "pending",
                ":now": int(time.time()),
                ":ttl": int(time.time()) + 604800,
                ":queued": "queued",
            },
            ConditionExpression=Attr("user_id").not_exists() | Attr("user_id").eq(user),
        )
        return job_id

    def mark_dispatched(self, job_id):
        self.control.update_item(
            Key={"pk": "JOB#" + identifier(job_id), "sk": "META"},
            UpdateExpression="SET dispatch_state = :sent",
            ExpressionAttributeValues={":sent": "sent"},
        )

    def delete_user(self, principal):
        profile = self.profile(principal)
        job = {
            "action": "purge_user",
            "user_id": principal.user_id,
            "job_id": str(uuid.uuid4()),
            "cognito_username": profile.get("cognito_username", principal.user_id),
            "registration_key": hashlib.sha256(profile["email"].lower().encode()).hexdigest(),
        }
        self.transact(
            TransactItems=[
                {
                    "Update": {
                        "TableName": self.users.name,
                        "Key": {"user_id": principal.user_id},
                        "UpdateExpression": "SET deleted = :yes, enabled = :no",
                        "ExpressionAttributeValues": {":yes": True, ":no": False},
                        "ConditionExpression": Attr("deleted").eq(False),
                    }
                },
                {
                    "Update": {
                        "TableName": self.control.name,
                        "Key": {"pk": "SYSTEM", "sk": "USERS"},
                        "UpdateExpression": "ADD #count :minus",
                        "ExpressionAttributeNames": {"#count": "count"},
                        "ExpressionAttributeValues": {":minus": -1},
                        "ConditionExpression": Attr("count").gt(0),
                    }
                },
                {
                    "Put": {
                        "TableName": self.control.name,
                        "Item": self.job_item(job),
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                },
            ]
        )
        return job

    def consume_api_request(self, principal, write=False, now=None):
        now = int(now or time.time())
        kind = "WRITE" if write else "READ"
        maximum = 10 if write else 60
        try:
            self.control.update_item(
                Key={"pk": "USER#" + subject(principal.user_id), "sk": f"RATE#{kind}#{now // 60}"},
                UpdateExpression="ADD used :one SET #ttl = :ttl",
                ExpressionAttributeNames={"#ttl": "ttl"},
                ExpressionAttributeValues={":one": 1, ":ttl": now + 180},
                ConditionExpression=Attr("used").not_exists() | Attr("used").lt(maximum),
            )
        except self.client.exceptions.ConditionalCheckFailedException:
            raise QuotaExceeded("Per-user request rate limit reached") from None
