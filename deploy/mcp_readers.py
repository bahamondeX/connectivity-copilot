"""Read existing server-pinned evidence; no live SQL or arbitrary object selectors."""

import math
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

from copilot.tenant_queries import cache_key, evidence_key, identifier


class EvidenceReaders:
    def __init__(self, store, cache, proxy=None, *, clock=time.time):
        self.store, self.cache, self.proxy, self.clock = store, cache, proxy, clock

    def host(self, principal, host_id):
        self.store.enabled(principal)
        host = self.store.get_host(principal, identifier(host_id))
        if not host.get("enabled"):
            raise PermissionError("Active owned host required")
        return host

    def _verified(self, host):
        verification = host.get("verification", {})
        return verification.get("status") == "verified" and int(verification.get("expires_at", 0)) > int(
            self.clock()
        )

    def _within(self, value, hours):
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError("Invalid observation time")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Observation timezone required")
        end = datetime.fromtimestamp(self.clock(), timezone.utc)
        return end - timedelta(hours=hours) <= stamp <= end

    def _rows(self, principal, host_id, hours):
        host = self.host(principal, host_id)
        verified = self._verified(host)
        omitted_rows = 0
        pointer = self.cache.read(cache_key(principal, "measurements"))
        rows, queries = [], []
        if pointer is not None:
            if pointer.get("user_id") != principal.user_id:
                raise PermissionError("Evidence ownership mismatch")
            query_id = identifier(pointer.get("query_id"))
            data = self.cache.read(evidence_key(principal, query_id))
            if not data or data.get("user_id") != principal.user_id or data.get("query_id") != query_id:
                raise PermissionError("Evidence pointer mismatch")
            active_hosts = {host["host_id"] for host in self.store.list_hosts(principal)}
            if not set(data.get("host_ids", [])).issubset(active_hosts):
                raise PermissionError("Evidence contains a removed host")
            items = data.get("items")
            if not isinstance(items, list) or len(items) > 10000:
                raise ValueError("Snapshot bound exceeded")
            for item in items:
                if (
                    item.get("user_id") != principal.user_id
                    or item.get("scope") != "tenant"
                    or item.get("host_id") not in active_hosts
                ):
                    raise PermissionError("Snapshot row ownership mismatch")
                if item["host_id"] == host_id and self._within(item.get("observed_at"), hours):
                    if not verified and item.get("measurement_kind") != "first_hop":
                        omitted_rows += 1
                        continue
                    rows.append({**item, "source": "probe_snapshot", "query_id": query_id})
            queries.append(query_id)
        current_host = self.host(principal, host_id)
        verified = verified and self._verified(current_host)
        if self.proxy is not None and verified:
            for namespace in self.proxy.list_namespaces(principal):
                if not verified:
                    break
                if namespace["host_id"] != host_id or not namespace["enabled"]:
                    continue
                # Bounded first batch in UUID order, not a claim of full/latest history.
                listing = self.proxy.list_jobs(principal, namespace["namespace_id"], limit=1)
                for job in listing["items"]:
                    if job["status"] != "done":
                        continue
                    if not self._verified(self.host(principal, host_id)):
                        verified = False
                        break
                    evidence = self.proxy.evidence(principal, namespace["namespace_id"], job["job_id"])
                    query_id = identifier(evidence["query_id"])
                    for item in evidence["items"]:
                        if (
                            item.get("user_id") != principal.user_id
                            or item.get("host_id") != host_id
                            or item.get("namespace_id") != namespace["namespace_id"]
                        ):
                            raise PermissionError("Proxy row ownership mismatch")
                        if self._within(item.get("observed_at"), hours):
                            rows.append(
                                {**item, "source": "cauce_client_reported_access_logs", "query_id": query_id}
                            )
                    queries.extend(evidence["query_ids"])
        current_host = self.host(principal, host_id)
        verified = verified and self._verified(current_host)
        if not verified:
            permitted = [
                row
                for row in rows
                if row["source"] == "probe_snapshot" and row.get("measurement_kind") == "first_hop"
            ]
            omitted_rows += len(rows) - len(permitted)
            rows = permitted
            queries = [row["query_id"] for row in rows]
        coverage = {
            "ownership_verified": bool(verified),
            "omitted_sources": ["lighthouse", "opensearch"]
            + (["cauce_proxy"] if not verified or self.proxy is None else []),
            "omitted_metrics": ["lighthouse_lab_metrics"]
            + (["proxy_duration_ms"] if not verified or self.proxy is None else [])
            + (["follow_redirect_metrics"] if not verified else []),
            "omitted_measurement_kinds": ["non_first_hop"] if not verified else [],
            "omitted_rows": omitted_rows,
        }
        return rows, list(dict.fromkeys(queries))[:10], coverage

    def evidence(self, principal, *, host_id, hours, limit):
        rows, queries, coverage = self._rows(principal, host_id, hours)
        return {
            "user_id": principal.user_id,
            "source": "tenant_iceberg",
            "items": sorted(rows, key=lambda item: item["observed_at"], reverse=True)[:limit],
            "query_ids": queries,
            **coverage,
        }

    def marts(self, principal, *, host_id, hours, limit):
        rows, queries, coverage = self._rows(principal, host_id, hours)
        groups = defaultdict(list)
        for row in rows:
            metrics = (
                ["duration_ms"]
                if row["source"] == "cauce_client_reported_access_logs"
                else ["end_to_end_ms", "dns_ms"]
            )
            for metric in metrics:
                value = row.get(metric)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value < 0
                ):
                    continue
                key = (
                    row["source"],
                    row.get("vantage"),
                    row.get("mode"),
                    row.get("measurement_kind"),
                    metric,
                )
                groups[key].append((row, value))
        result = []
        for (source, vantage, mode, kind, metric), samples in groups.items():
            values = sorted(value for _, value in samples)
            result.append(
                {
                    "user_id": principal.user_id,
                    "host_id": host_id,
                    "source": source,
                    "vantage": vantage,
                    "mode": mode,
                    "measurement_kind": kind,
                    "metric": metric,
                    "unit": "ms",
                    "samples": len(values),
                    "p50_ms": median(values),
                    "p95_ms": values[math.ceil(len(values) * 0.95) - 1],
                    "window_start": min(row["observed_at"] for row, _ in samples),
                    "window_end": max(row["observed_at"] for row, _ in samples),
                }
            )
        return {
            "user_id": principal.user_id,
            "source": "tenant_mart",
            "items": result[:limit],
            "query_ids": queries,
            **coverage,
        }
