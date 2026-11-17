"""Durable tenant jobs: bounded passive probes, shared evidence and queued analysis.

SQS contains only an opaque job UUID. Tenant, action and target are loaded from
server-owned DynamoDB state, then checked again before each side effect.
"""

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError
from evidence import bounded_evidence
from http_semantics import is_redirect

from copilot.baseline_queries import read_baseline
from copilot.baselines import baseline_snapshot
from copilot.diagnosis import diagnose
from copilot.identity import Principal, subject, verify_service
from copilot.network_security import observe
from copilot.operational_metrics import emit_baseline
from copilot.service_tokens import mint
from copilot.tenant_queries import TABLE, cache_key, evidence_key, identifier, measurement_query
from copilot.tenant_store import QuotaExceeded, TenantStore


class TenantJobs:
    def __init__(self, store, lake, analytics, queue=None, agent=None, probe=observe):
        self.store, self.lake, self.analytics = store, lake, analytics
        self.queue, self.agent, self.probe = queue, agent, probe
        self.delete_identity = None
        self.proxy_control = None

    def dispatch(self, now=None):
        now = int(now or time.time())
        count = 0
        for page in self.store.client.get_paginator("scan").paginate(TableName=self.store.hosts.name):
            for host in page.get("Items", []):
                if not host.get("enabled") or host.get("deleted") or host.get("next_due_at", 0) > now:
                    continue
                try:
                    self.store.claim_probe(host, now)
                except PermissionError:
                    continue
        # Sparse GSI also drains purge/analysis jobs after interrupted API sends.
        for page in self.store.client.get_paginator("query").paginate(
            TableName=self.store.control.name,
            IndexName="PendingJobs",
            KeyConditionExpression=Key("dispatch_state").eq("pending"),
        ):
            for job in page.get("Items", []):
                if job.get("status") in {"done", "cancelled"}:
                    continue
                self.queue.send_message(
                    QueueUrl=os.environ["JOBS_QUEUE_URL"],
                    MessageBody=json.dumps({"job_id": identifier(job["payload"]["job_id"])}),
                )
                self.store.mark_dispatched(job["payload"]["job_id"])
                count += 1
        return {"dispatched": count}

    def load_job(self, job_id):
        job = self.store.control.get_item(
            Key={"pk": "JOB#" + identifier(job_id), "sk": "META"}, ConsistentRead=True
        ).get("Item")
        if not job:
            raise ValueError("Server job not found")
        payload = job["payload"]
        if payload.get("job_id") != job_id or subject(payload["user_id"]) != job["user_id"]:
            raise ValueError("Server job identity mismatch")
        return job

    def complete(self, job_id, status="done"):
        self.store.control.update_item(
            Key={"pk": "JOB#" + job_id, "sk": "META"},
            UpdateExpression="SET #status = :status REMOVE dispatch_state",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":status": status},
        )

    def run(self, message, now=None):
        if set(message) != {"job_id"}:
            raise ValueError("Only server job identifiers are accepted")
        job_id = identifier(message["job_id"])
        job = self.load_job(job_id)
        if job.get("status") in {"done", "cancelled"}:
            return {"status": "duplicate"}
        payload = job["payload"]
        principal = Principal(subject(job["user_id"]))
        action = payload["action"]
        if action.startswith("purge_"):
            self.purge(principal, payload)
        else:
            try:
                self.store.enabled(principal)
            except PermissionError:
                self.complete(job_id, "cancelled")
                return {"status": "cancelled"}
            if action == "probe":
                self.collect(principal, job, int(now or time.time()))
            elif action == "analyze":
                # Persisted analysis result avoids a second model call on a retry.
                result_key = f"tenant-cache/{principal.user_id}/analysis-{job_id}.json"
                result = self.lake.read(result_key)
                if not result:
                    snapshot = self.lake.read(cache_key(principal, "measurements"))
                    if not snapshot or snapshot.get("user_id") != principal.user_id:
                        raise ValueError("No tenant evidence yet")
                    result = self.agent(principal, payload, snapshot["query_id"])
                    if result.get("evidence_query_id") != snapshot["query_id"]:
                        raise ValueError("Agent evidence mismatch")
                    result["user_id"] = principal.user_id
                    self.lake.put(result_key, result)
                current = self.lake.read(cache_key(principal, "overview"))
                if (
                    current
                    and current.get("user_id") == principal.user_id
                    and current["diagnosis"]["query_id"] == result["evidence_query_id"]
                ):
                    current["agent"] = result
                    self.lake.put(cache_key(principal, "overview"), current)
                    self.lake.put(cache_key(principal, "agent"), result)
            else:
                raise ValueError("Unknown job action")
        self.complete(job_id)
        return {"status": "done", "job_id": job_id}

    def collect(self, principal, job, now):
        payload = job["payload"]
        try:
            host = self.store.get_host(principal, payload["host_id"])
        except LookupError:
            return
        if not host.get("enabled") or host["config_version"] != payload["config_version"]:
            return
        raw_key = f"tenant-raw/{principal.user_id}/{host['host_id']}/{payload['job_id']}.json"
        rows = self.lake.read(raw_key)
        if rows is None:
            if now - int(job["created_epoch"]) > 300:
                return  # stale backlog must never cause a burst of probes
            try:
                self.store.hosts.update_item(
                    Key={"user_id": principal.user_id, "host_id": host["host_id"]},
                    UpdateExpression="SET last_probe_at = :now",
                    ExpressionAttributeValues={":now": now},
                    ConditionExpression=Attr("config_version").eq(host["config_version"])
                    & Attr("deleted").eq(False)
                    & Attr("enabled").eq(True)
                    & (Attr("last_probe_at").not_exists() | Attr("last_probe_at").lte(now - 300)),
                )
            except self.store.client.exceptions.ConditionalCheckFailedException:
                return
            verification = host.get("verification", {})
            # A verified host allows same-host redirects only. Verification expires.
            follow = verification.get("status") == "verified" and int(verification.get("expires_at", 0)) > now
            rows = []
            for following in [False, True] if follow else [False]:
                kind = "follow_redirects" if following else "first_hop"
                measured = self.probe(host["url"], {urlsplit(host["url"]).hostname}, follow=following)
                rows.append(
                    {
                        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, payload["job_id"] + kind)),
                        "user_id": principal.user_id,
                        "host_id": host["host_id"],
                        "scope": "tenant",
                        "observed_at": datetime.now(timezone.utc).isoformat(),
                        "target": host["url"],
                        "vantage": "us-east-1",
                        "source": "aws_lambda_https",
                        "mode": "live",
                        "measurement_kind": kind,
                        "schema_version": 3,
                        **measured,
                    }
                )
            self.lake.put(raw_key, rows)
        # Recheck revocation after the network operation, before publishing data.
        self.store.enabled(principal)
        current = self.store.get_host(principal, host["host_id"])
        if current["config_version"] != host["config_version"]:
            return
        self.analytics.merge(principal, rows, payload["job_id"])
        self.snapshot(principal)

    def baselines(self, principal, hosts, now=None):
        """Fixed five-minute source window; at most three history reads per refresh.

        Stable SQL/client tokens make simultaneous refreshes one billable query
        per host/slot. Every read reserves 500 microUSD against existing daily
        user/global budgets, the maximum scan estimate at the unchanged 100MB cap.
        """
        stamp = int(time.time() if now is None else now)
        end = datetime.fromtimestamp(stamp // 300 * 300, timezone.utc)
        start, split = end - timedelta(days=7), end - timedelta(hours=1)
        combined = baseline_snapshot(principal, [], [], window_start=start, split_at=split, window_end=end)
        combined.update(
            status="ready",
            query_ids=[],
            query_statistics=[],
            host_statuses=[],
            generated_at=datetime.now(timezone.utc).isoformat(),
            truncated_possible=False,
        )
        deadline = time.monotonic() + 60
        for index, host in enumerate(sorted(hosts, key=lambda value: value["host_id"])):
            host_id = host["host_id"]
            if not host.get("enabled"):
                combined["host_statuses"].append({"host_id": host_id, "status": "paused"})
                continue
            if index >= 3 or time.monotonic() >= deadline:
                combined["host_statuses"].append({"host_id": host_id, "status": "refresh_limit"})
                emit_baseline(True)
                continue

            def authorize(owner, requested_host, namespace):
                if owner.user_id != principal.user_id or requested_host != host_id or namespace is not None:
                    raise PermissionError("Baseline authorization mismatch")
                self.store.enabled(owner)
                current = self.store.get_host(owner, requested_host)
                if not current.get("enabled") or current["config_version"] != host["config_version"]:
                    raise PermissionError("Baseline host changed or paused")

            telemetry: dict[str, int | float | None] = {"query_latency_ms": None, "scan_bytes": None}

            def record(unavailable):
                emit_baseline(
                    unavailable,
                    query_latency_ms=telemetry["query_latency_ms"],
                    scan_bytes=telemetry["scan_bytes"],
                )

            def reader(sql, max_rows):
                self.analytics.verify_scan_guard()
                token = hashlib.sha256(("tenant-baseline-v1/" + sql).encode()).hexdigest()
                self.store.reserve_baseline(principal, host_id, token, now=stamp)
                authorize(principal, host_id, None)
                began = time.monotonic()
                try:
                    result = self.analytics.read(
                        sql,
                        max_rows=max_rows,
                        token=token,
                        max_polls=15,
                        scan_limit=100000000,
                        deadline=deadline,
                    )
                    telemetry["scan_bytes"] = result[1].get("DataScannedInBytes")
                    return result
                finally:
                    telemetry["query_latency_ms"] = (time.monotonic() - began) * 1000

            try:
                snapshot = read_baseline(
                    principal,
                    host_id,
                    reader=reader,
                    authorize=authorize,
                    window_start=start,
                    split_at=split,
                    window_end=end,
                    expected_interval_seconds=int(host["interval_seconds"]),
                )
            except QuotaExceeded:
                record(True)
                combined["host_statuses"].append({"host_id": host_id, "status": "quota_blocked"})
                continue
            except (BaselineUnavailable, TimeoutError, RuntimeError, ClientError):
                record(True)
                # Optional analysis failure must remain visible, while existing
                # collection/diagnosis continue. No SDK error text or SQL is exposed.
                combined["host_statuses"].append({"host_id": host_id, "status": "query_unavailable"})
                continue
            except (ValueError, PermissionError, LookupError):
                record(True)
                raise
            record(False)
            combined["groups"].extend(snapshot["groups"])
            combined["query_ids"].append(snapshot["query_id"])
            combined["query_statistics"].append(
                {"query_id": snapshot["query_id"], "statistics": snapshot["query_statistics"]}
            )
            combined["host_statuses"].append(
                {"host_id": host_id, "status": "ready", "query_id": snapshot["query_id"]}
            )
        if any(item["status"] != "ready" for item in combined["host_statuses"]):
            combined["status"] = "partial_unavailable"
        if len(combined["query_ids"]) == 1:
            combined["query_id"] = combined["query_ids"][0]
        return combined

    def snapshot(self, principal):
        query = measurement_query(principal)
        q, stats, rows = self.analytics.read(query["sql"])
        if len(rows) > query["limit"]:
            raise ValueError("Evidence window exceeds limit; no partial report published")
        hosts = self.store.list_hosts(principal)
        allowed = {host["host_id"] for host in hosts}
        if any(row.get("user_id") != principal.user_id or row.get("scope") != "tenant" for row in rows):
            raise ValueError("Athena tenant boundary failed")
        rows = [r for r in rows if r["host_id"] in allowed]
        facts = []
        for host_id in sorted({r["host_id"] for r in rows}):
            own = [r for r in rows if r["host_id"] == host_id]
            report = diagnose([{**r, "status": "ok"} if r.get("status") == "redirect" else r for r in own])
            for fact in report["facts"]:
                fact["host_id"] = host_id
                fact["redirect_responses"] = sum(
                    is_redirect(r)
                    for r in own
                    if all(r[k] == fact[k] for k in ("target", "vantage", "mode", "measurement_kind"))
                )
                facts.append(fact)
        report = diagnose([])
        report.update(
            facts=facts,
            query_id=q,
            generated_at=datetime.now(timezone.utc).isoformat(),
            window_start=query["window_start"],
            window_end=query["window_end"],
            cloud_deployed=True,
            storage="s3-iceberg-athena",
            query_statistics=stats,
        )
        report["limitations"].extend(
            [
                "First-hop 3xx does not confirm the destination or an application user flow.",
                "Unverified hosts use one passive HTTP request. Verified hosts allow at most five same-host redirects; ownership expires after 30 days.",
            ]
        )
        report["baselines"] = self.baselines(principal, hosts)
        # Recheck account/host deletion/configuration after optional historical reads.
        self.store.enabled(principal)
        current_hosts = {host["host_id"]: host for host in self.store.list_hosts(principal)}
        if any(
            host["host_id"] not in current_hosts
            or current_hosts[host["host_id"]]["config_version"] != host["config_version"]
            for host in hosts
        ):
            raise PermissionError("Host changed before evidence publication")
        snapshot = {
            "user_id": principal.user_id,
            "host_ids": sorted({r["host_id"] for r in rows}),
            "query_id": q,
            "statistics": stats,
            "window_hours": 24,
            "window_start": query["window_start"],
            "window_end": query["window_end"],
            "generated_at": report["generated_at"],
            "truncated_possible": False,
            "items": rows,
            "facts": facts,
            "diagnosis": report,
        }
        self.lake.put(evidence_key(principal, q), snapshot)
        self.lake.put(cache_key(principal, "measurements"), snapshot)
        self.lake.put(cache_key(principal, "diagnosis"), {**report, "user_id": principal.user_id})
        self.lake.put(
            cache_key(principal, "overview"),
            {
                "user_id": principal.user_id,
                "host_ids": snapshot["host_ids"],
                "diagnosis": report,
                "agent": None,
                "status": "ready",
            },
        )
        return snapshot

    def purge(self, principal, payload):
        host_id = identifier(payload["host_id"]) if payload["action"] == "purge_host" else None
        if self.proxy_control is not None:
            self.proxy_control.queue_owner_purges(principal.user_id, host_id)
        self.analytics.purge(principal, host_id)
        # Shared tenant snapshots may contain a removed host. Purge every snapshot
        # and cache of that tenant, never a foreign prefix. New collection rebuilds.
        for prefix in [f"tenant-evidence/{principal.user_id}/", f"tenant-cache/{principal.user_id}/"]:
            self.lake.purge(prefix)
        raw = f"tenant-raw/{principal.user_id}/" + (host_id + "/" if host_id else "")
        self.lake.purge(raw)
        if host_id is not None:
            self.store.hosts.delete_item(Key={"user_id": principal.user_id, "host_id": host_id})
        if host_id is None:
            if self.delete_identity:
                self.delete_identity(payload["cognito_username"])
            registration = payload.get("registration_key")
            if registration:
                try:
                    self.store.transact(
                        TransactItems=[
                            {
                                "Update": {
                                    "TableName": self.store.control.name,
                                    "Key": {"pk": "REGISTRATION", "sk": registration},
                                    "UpdateExpression": "SET #state = :deleted, #ttl = :ttl",
                                    "ExpressionAttributeNames": {"#state": "state", "#ttl": "ttl"},
                                    "ExpressionAttributeValues": {
                                        ":deleted": "deleted",
                                        ":ttl": int(time.time()) + 172800,
                                    },
                                    "ConditionExpression": Attr("state").is_in(["active", "pending"]),
                                }
                            },
                            {
                                "Update": {
                                    "TableName": self.store.control.name,
                                    "Key": {"pk": "REGISTRATION", "sk": "COUNT"},
                                    "UpdateExpression": "ADD used :minus",
                                    "ExpressionAttributeValues": {":minus": -1},
                                    "ConditionExpression": Attr("used").gt(0),
                                }
                            },
                        ]
                    )
                except self.store.client.exceptions.TransactionCanceledException:
                    pass
            for host in self.store.list_hosts(principal, include_deleted=True):
                self.store.hosts.delete_item(Key={"user_id": principal.user_id, "host_id": host["host_id"]})
            # Tombstone remains to reject still-signed sessions. Remove account PII.
            self.store.users.update_item(
                Key={"user_id": principal.user_id},
                UpdateExpression="SET deleted = :yes, enabled = :no REMOVE email, cognito_username, host_count, host_limit, min_interval, analyses_per_day, daily_budget_microusd, created_at",
                ExpressionAttributeValues={":yes": True, ":no": False},
            )


class Lake:
    def __init__(self, s3, bucket):
        self.s3, self.bucket = s3, bucket

    def read(self, key):
        try:
            with self.s3.get_object(Bucket=self.bucket, Key=key)["Body"] as body:
                return json.load(body)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return None
            raise

    def put(self, key, value):
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=json.dumps(value, default=str).encode(),
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )

    def purge(self, prefix):
        if not prefix.startswith(("tenant-raw/", "tenant-cache/", "tenant-evidence/")) or not prefix.endswith(
            "/"
        ):
            raise ValueError("Unscoped purge")
        subject(prefix.split("/")[1])
        self._purge_versions(prefix)

    def purge_legacy(self, prefix):
        if prefix not in {"raw/measurements/", "evidence/", "public/"}:
            raise ValueError("Unapproved legacy prefix")
        self._purge_versions(prefix)

    def _purge_versions(self, prefix):
        for page in self.s3.get_paginator("list_object_versions").paginate(Bucket=self.bucket, Prefix=prefix):
            objects = [
                {"Key": v["Key"], "VersionId": v["VersionId"]}
                for kind in ["Versions", "DeleteMarkers"]
                for v in page.get(kind, [])
            ]
            for offset in range(0, len(objects), 1000):
                self.s3.delete_objects(
                    Bucket=self.bucket, Delete={"Objects": objects[offset : offset + 1000]}
                )


class BaselineUnavailable(RuntimeError):
    """The read-only historical tool cannot verify its cost guard."""


class Analytics:
    def __init__(self, athena):
        self.athena = athena

    def verify_scan_guard(self):
        group = self.athena.get_work_group(WorkGroup="connectivity-copilot")["WorkGroup"]
        configuration = group.get("Configuration", {})
        cutoff = configuration.get("BytesScannedCutoffPerQuery")
        if (
            group.get("Name") != "connectivity-copilot"
            or group.get("State") != "ENABLED"
            or configuration.get("EnforceWorkGroupConfiguration") is not True
            or type(cutoff) is not int
            or not 1 <= cutoff <= 100000000
        ):
            raise BaselineUnavailable("Historical read scan guard unavailable")

    def execute(self, sql, token=None, max_polls=60, scan_limit=None, deadline=None):
        if type(max_polls) is not int or not 1 <= max_polls <= 60:
            raise ValueError("Invalid query polling bound")
        if scan_limit is not None and (type(scan_limit) is not int or not 1 <= scan_limit <= 100000000):
            raise ValueError("Invalid scan limit")
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Query deadline exceeded")
        args = {"QueryString": sql, "WorkGroup": "connectivity-copilot"}
        if token:
            args["ClientRequestToken"] = token
        q = self.athena.start_query_execution(**args)["QueryExecutionId"]
        for _ in range(max_polls):
            if deadline is not None and time.monotonic() >= deadline:
                self.athena.stop_query_execution(QueryExecutionId=q)
                raise TimeoutError("Query deadline exceeded")
            result = self.athena.get_query_execution(QueryExecutionId=q)["QueryExecution"]
            status = result["Status"]["State"]
            statistics = result.get("Statistics", {})
            if scan_limit is not None and statistics.get("DataScannedInBytes", 0) > scan_limit:
                self.athena.stop_query_execution(QueryExecutionId=q)
                raise BaselineUnavailable("Historical scan bound exceeded")
            if status == "SUCCEEDED":
                if scan_limit is not None and (
                    type(statistics.get("DataScannedInBytes")) is not int
                    or statistics["DataScannedInBytes"] < 0
                ):
                    raise BaselineUnavailable("Missing actual scan statistics")
                return q, statistics
            if status in {"FAILED", "CANCELLED"}:
                raise RuntimeError("Athena operation failed: " + q)
            time.sleep(1)
        self.athena.stop_query_execution(QueryExecutionId=q)
        raise TimeoutError("Athena operation exceeded polling deadline")

    def read(self, sql, max_rows=10001, token=None, max_polls=60, scan_limit=None, deadline=None):
        if type(max_rows) is not int or not 1 <= max_rows <= 10001:
            raise ValueError("Invalid read row budget")
        q, stats = self.execute(sql, token, max_polls=max_polls, scan_limit=scan_limit, deadline=deadline)
        names, rows = None, []
        numeric = {
            "http_status",
            "dns_ms",
            "tcp_ms",
            "tls_ms",
            "post_tls_ttfb_ms",
            "total_ms",
            "end_to_end_ms",
            "transfer_ms",
            "redirect_count",
            "schema_version",
        }
        pages = self.athena.get_paginator("get_query_results").paginate(
            QueryExecutionId=q, PaginationConfig={"PageSize": 1000}
        )
        for page_number, page in enumerate(pages):
            if page_number >= 12:
                raise ValueError("Evidence pagination budget exceeded")
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Evidence read deadline exceeded")
            for raw in page["ResultSet"]["Rows"]:
                if names is None:
                    names = [v["VarCharValue"] for v in raw["Data"]]
                    if len(set(names)) != len(names):
                        raise ValueError("Duplicate evidence columns")
                    continue
                if len(raw["Data"]) != len(names):
                    raise ValueError("Evidence row shape mismatch")
                row = {k: v.get("VarCharValue") for k, v in zip(names, raw["Data"], strict=True)}
                for name in numeric:
                    if row.get(name) is not None:
                        row[name] = (
                            int(row[name])
                            if name in {"http_status", "redirect_count", "schema_version"}
                            else float(row[name])
                        )
                observed = datetime.fromisoformat(row["observed_at"].replace(" ", "T"))
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=timezone.utc)
                row["observed_at"] = observed.isoformat()
                rows.append(row)
                if len(rows) > max_rows:
                    raise ValueError("Evidence row budget exceeded")
        return q, stats, rows

    def merge(self, principal, rows, job_id):
        from cloud_runtime import literal

        if not rows or any(
            row.get("user_id") != subject(principal.user_id) or row.get("scope") != "tenant" for row in rows
        ):
            raise ValueError("Unscoped ingestion")
        columns = sorted(rows[0])
        # Schema keys are closed; never interpolate arbitrary field names.
        expected = {
            "id",
            "observed_at",
            "target",
            "vantage",
            "source",
            "mode",
            "status",
            "error",
            "http_status",
            "selected_ip",
            "dns_ms",
            "tcp_ms",
            "tls_ms",
            "post_tls_ttfb_ms",
            "total_ms",
            "end_to_end_ms",
            "measurement_kind",
            "final_url",
            "redirect_count",
            "transfer_ms",
            "schema_version",
            "user_id",
            "host_id",
            "scope",
        }
        if set(columns) != expected or any(set(row) != expected for row in rows):
            raise ValueError("Measurement schema mismatch")
        vals = ",".join("(" + ",".join(literal(row[k], k) for k in columns) + ")" for row in rows)
        sql = f"MERGE INTO {TABLE} t USING (VALUES {vals}) s({','.join(columns)}) ON t.user_id=s.user_id AND t.id=s.id AND t.observed_at=s.observed_at WHEN NOT MATCHED THEN INSERT ({','.join(columns)}) VALUES ({','.join('s.' + k for k in columns)})"
        token = hashlib.sha256(("tenant-merge-v1" + identifier(job_id)).encode()).hexdigest()
        return self.execute(sql, token)

    def purge(self, principal, host_id=None):
        sql = f"DELETE FROM {TABLE} WHERE user_id = '{subject(principal.user_id)}' AND scope = 'tenant'"
        if host_id:
            sql += f" AND host_id = '{identifier(host_id)}'"
        return self.execute(sql)


_runtime = None


def runtime():
    global _runtime
    if _runtime is None:
        config = Config(
            retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=90
        )
        db = boto3.resource("dynamodb", region_name="us-east-1", config=config)
        lake = Lake(boto3.client("s3", region_name="us-east-1", config=config), os.environ["LAKE_BUCKET"])
        athena = Analytics(boto3.client("athena", region_name="us-east-1", config=config))
        kms = boto3.client("kms", region_name="us-east-1", config=config)
        agentcore = boto3.client(
            "bedrock-agentcore",
            region_name="us-east-1",
            config=Config(retries={"total_max_attempts": 1}, connect_timeout=3, read_timeout=90),
        )

        def agent(principal, payload, query_id):
            token = mint(principal, payload["job_id"], os.environ["SERVICE_KEY_ARN"], kms)
            response = agentcore.invoke_agent_runtime(
                agentRuntimeArn=os.environ["AGENT_RUNTIME_ARN"],
                qualifier="DEFAULT",
                runtimeSessionId=str(uuid.uuid4()),
                payload=json.dumps(
                    {
                        "service_context": token,
                        "query_id": identifier(query_id),
                        "question": payload["question"],
                        "language": payload.get("language", "es"),
                    }
                ).encode(),
            )
            with response["response"] as body:
                result = json.load(body)
            if result.get("status") != "ok":
                raise ValueError("Agent did not return a valid report")
            return result

        _runtime = TenantJobs(
            TenantStore(db), lake, athena, boto3.client("sqs", region_name="us-east-1", config=config), agent
        )
        if os.environ.get("PROXY_MANAGEMENT_ENABLED") == "1":
            from copilot.proxy_control import ProxyControl
            from copilot.proxy_store import ProxyStore

            _runtime.proxy_control = ProxyControl(
                ProxyStore(_runtime.store, lake.s3, os.environ["LAKE_BUCKET"])
            )
        cognito = boto3.client("cognito-idp", region_name="us-east-1", config=config)

        def delete_identity(username):
            try:
                cognito.admin_delete_user(UserPoolId=os.environ["USER_POOL_ID"], Username=username)
            except cognito.exceptions.UserNotFoundException:
                pass

        _runtime.delete_identity = delete_identity
    return _runtime


def maintenance(event, context):
    jobs = runtime()
    analytics = jobs.analytics
    marker = jobs.store.control.get_item(
        Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"}, ConsistentRead=True
    ).get("Item", {})
    owner_deleted = False
    if marker.get("state") == "cutover" and marker.get("user_id"):
        user_id = subject(marker["user_id"])
        profile = jobs.store.users.get_item(Key={"user_id": user_id}, ConsistentRead=True).get("Item", {})
        owner_deleted = profile.get("deleted") is True
    cleanup, _ = analytics.execute(
        f"DELETE FROM {TABLE} WHERE observed_at < current_timestamp - INTERVAL '30' DAY"
    )
    vacuum, _ = analytics.execute(f"VACUUM {TABLE}")
    result = {"retention_delete_query_id": cleanup, "vacuum_query_id": vacuum}
    if marker.get("state") == "cutover":
        legacy = "connectivity_copilot.measurements"
        where = "" if owner_deleted else " WHERE observed_at < current_timestamp - INTERVAL '30' DAY"
        legacy_delete, _ = analytics.execute("DELETE FROM " + legacy + where)
        legacy_vacuum, _ = analytics.execute("VACUUM " + legacy)
        result.update(legacy_delete_query_id=legacy_delete, legacy_vacuum_query_id=legacy_vacuum)
        if owner_deleted:
            # These exact prefixes belong only to the two original owner targets;
            # never use a caller-provided path or delete artifact/source backups.
            for prefix in ["raw/measurements/", "evidence/", "public/"]:
                jobs.lake.purge_legacy(prefix)
    return result


def dispatch(event, context):
    return runtime().dispatch()


def handler(event, context):
    failed = []
    for record in event.get("Records", []):
        try:
            runtime().run(json.loads(record["body"]))
        except Exception as exc:
            # Never log message contents, tokens, URLs, emails or question text.
            diagnostic = {"event": "tenant_job_failed", "error_type": type(exc).__name__}
            if isinstance(exc, ClientError):
                diagnostic.update(
                    aws_operation=exc.operation_name, aws_error_code=exc.response.get("Error", {}).get("Code")
                )
            print(json.dumps(diagnostic))
            failed.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failed}


def tool(event, context):
    if set(event) != {"service_context", "query_id"}:
        raise ValueError("Tool accepts only signed context and a query identifier")
    principal = verify_service(
        event.get("service_context"),
        "connectivity-tools",
        os.environ["SERVICE_KEY_ARN"],
        boto3.client("kms", region_name="us-east-1"),
    )
    jobs = runtime()
    jobs.store.enabled(principal)
    q = identifier(event["query_id"])
    snapshot = jobs.lake.read(evidence_key(principal, q))
    if not snapshot or snapshot.get("user_id") != principal.user_id or snapshot.get("query_id") != q:
        raise ValueError("Tenant evidence unavailable")
    allowed = {host["host_id"] for host in jobs.store.list_hosts(principal)}
    if not set(snapshot["host_ids"]).issubset(allowed):
        raise ValueError("Evidence contains a removed host")
    if any(row.get("user_id") != principal.user_id for row in snapshot["items"]):
        raise ValueError("Evidence identity mismatch")
    return bounded_evidence(snapshot)
