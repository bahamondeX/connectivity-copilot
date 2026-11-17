"""Tenant search/index contract. Injected transport only; provisioning is disabled.

This module never accepts OpenSearch DSL, index names, tenant selectors or URLs
from an API caller. Backend credentials must remain in the trusted adapter.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Protocol

from .identity import Principal, subject
from .tenant_queries import identifier

INDEX = "connectivity-evidence-v1"
SOURCE_FIELDS = ["user_id", "host_id", "id", "kind", "text", "observed_at", "source", "expires_at"]
KINDS = {"lighthouse_lab", "connectivity_probe", "cauce_proxy"}
INDEX_MAPPING = {
    "dynamic": "strict",
    "properties": {
        **{name: {"type": "keyword"} for name in ("user_id", "host_id", "id", "kind", "source")},
        "text": {"type": "text"},
        "observed_at": {"type": "date"},
        "expires_at": {"type": "date"},
    },
}


class SearchTransport(Protocol):
    def search(self, *, index: str, body: dict) -> dict: ...
    def index(self, *, index: str, id: str, body: dict, op_type: str) -> dict: ...
    def get(self, *, index: str, id: str) -> dict: ...


class DocumentConflict(Exception):
    """Transport maps only an actual create HTTP409 to this exception."""


def bounded_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Integer must be {low}..{high}")
    return value


def instant(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Invalid timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timezone required")
    return result.astimezone(timezone.utc)


class TenantSearch:
    def __init__(self, transport: SearchTransport, get_host, reserve):
        self.transport = transport
        self.get_host = get_host
        self.reserve = reserve  # atomic server-side quota; raises on rejection

    def _host(self, principal, host_id):
        user = subject(principal.user_id)
        host = self.get_host(principal, identifier(host_id))
        if host.get("user_id") != user or host.get("host_id") != host_id or host.get("deleted"):
            raise PermissionError("Host ownership mismatch")
        verification = host.get("verification", {})
        if verification.get("status") != "verified":
            raise PermissionError("Verified host required")
        return host

    def search(self, principal: Principal, *, host_id, query, limit=5, now=None):
        self._host(principal, host_id)
        bounded_int(limit, 1, 10)
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
            raise ValueError("Query must be 1..300 characters")
        now = now or datetime.now(timezone.utc)
        self.reserve(principal, "search")
        # match treats punctuation as text, never as executable query syntax.
        result = self.transport.search(
            index=INDEX,
            body={
                "size": limit,
                "timeout": "2s",
                "track_total_hits": False,
                "_source": SOURCE_FIELDS,
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"user_id": subject(principal.user_id)}},
                            {"term": {"host_id": host_id}},
                            {"range": {"expires_at": {"gt": now.isoformat()}}},
                            {
                                "range": {
                                    "observed_at": {
                                        "gte": (now - timedelta(days=30)).isoformat(),
                                        "lte": now.isoformat(),
                                    }
                                }
                            },
                        ],
                        "must": [{"match": {"text": query.strip()}}],
                    }
                },
            },
        )
        if result.get("timed_out") or result.get("_shards", {}).get("failed", 0):
            raise RuntimeError("Incomplete search")
        hits = result.get("hits", {}).get("hits", [])
        if not isinstance(hits, list) or len(hits) > limit:
            raise RuntimeError("Invalid backend response")
        items = []
        for hit in hits:
            row = self._document(principal, host_id, hit.get("_source", {}), now)
            items.append({key: row[key] for key in SOURCE_FIELDS if key != "user_id"})
        return {
            "items": items,
            "limit": limit,
            "source": "opensearch_lexical",
            "coverage": "bounded indexed evidence only",
            "state": "adapter_result",
        }

    def _document(self, principal, host_id, row, now):
        if row.get("user_id") != principal.user_id or row.get("host_id") != host_id:
            raise PermissionError("Evidence ownership mismatch")
        if set(row) != set(SOURCE_FIELDS):
            raise ValueError("Unexpected evidence fields")
        identifier(row["id"])
        if row["kind"] not in KINDS or row["source"] not in {"probe", "cauce", "lighthouse_json"}:
            raise ValueError("Unknown source")
        expected = {
            "connectivity_probe": "probe",
            "cauce_proxy": "cauce",
            "lighthouse_lab": "lighthouse_json",
        }
        if expected[row["kind"]] != row["source"]:
            raise ValueError("Source mismatch")
        if not isinstance(row["text"], str) or not 1 <= len(row["text"]) <= 2000:
            raise ValueError("Text exceeds bound")
        observed, expires = instant(row["observed_at"]), instant(row["expires_at"])
        if not now - timedelta(days=30) <= observed <= now or not now < expires <= observed + timedelta(
            days=30
        ):
            raise ValueError("Evidence expired or exceeds retention")
        return row

    def index_evidence(self, principal: Principal, *, host_id, document, now=None):
        """Trusted ingestion only: never expose this method as an MCP tool."""
        self._host(principal, host_id)
        now = now or datetime.now(timezone.utc)
        row = self._document(principal, host_id, document, now)
        self.reserve(principal, "index")
        key = hashlib.sha256(f"{principal.user_id}:{host_id}:{row['id']}".encode()).hexdigest()
        try:
            return self.transport.index(index=INDEX, id=key, body=dict(row), op_type="create")
        except DocumentConflict:
            existing = self.transport.get(index=INDEX, id=key).get("_source")
            if existing != row:
                raise ValueError("Evidence ID reused with different content") from None
            return {"_id": key, "result": "already_indexed"}
