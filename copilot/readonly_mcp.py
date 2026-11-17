"""Transport-independent read-only MCP dispatcher; HTTP deployment is opt-in.

Authenticate on EVERY request with the existing CognitoVerifier or an explicitly
configured signed-service verifier. The HTTP adapter must require Authorization,
check Origin, disable cookies, cap request bytes, and never accept identity JSON.
"""

import json

from .identity import Principal, subject
from .tenant_queries import identifier
from .tenant_search import bounded_int

ROW_FIELDS = {
    "id",
    "host_id",
    "observed_at",
    "target",
    "vantage",
    "mode",
    "status",
    "http_status",
    "dns_ms",
    "total_ms",
    "end_to_end_ms",
    "hour",
    "samples",
    "failed",
    "p50_ms",
    "p95_ms",
    "source",
    "metric",
    "value",
    "unit",
    "namespace_id",
    "window_start",
    "window_end",
    "measurement_kind",
    "duration_ms",
    "query_id",
    "redirect_responses",
}


def _schema(properties, required):
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


HOST = {"type": "string", "format": "uuid"}
WINDOW = {"type": "integer", "minimum": 1, "maximum": 168, "default": 24}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}
TOOLS = [
    {
        "name": name,
        "description": description,
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        "inputSchema": _schema({"host_id": HOST, "hours": WINDOW, "limit": LIMIT}, ["host_id"]),
    }
    for name, description in (
        ("connectivity_evidence", "Bounded tenant evidence; probe and proxy timing sources stay distinct."),
        ("connectivity_marts", "Bounded tenant analytical aggregates; coverage is returned explicitly."),
    )
] + [
    {
        "name": "search_evidence",
        "description": "Lexical search of owned verified-host indexed evidence.",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        "inputSchema": _schema(
            {
                "host_id": HOST,
                "query": {"type": "string", "minLength": 1, "maxLength": 300},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
            },
            ["host_id", "query"],
        ),
    }
]


class ReadOnlyMCP:
    def __init__(self, *, verifier, get_host, evidence_reader, marts_reader, search, reserve):
        self.verifier = verifier
        self.get_host = get_host
        self.readers = {"connectivity_evidence": evidence_reader, "connectivity_marts": marts_reader}
        self.search = search
        self.reserve = reserve  # mandatory atomic quota service; no permissive default

    def handle(self, token, request):
        # Auth errors propagate to the HTTP adapter (401/403), not a successful MCP reply.
        return self.handle_principal(self.verifier.verify(token), request)

    def handle_principal(self, principal, request):
        """HTTP adapters may pass ONLY a principal verified by their JWT dependency."""
        if not isinstance(principal, Principal):
            raise PermissionError("Verified principal required")
        subject(principal.user_id)
        if not isinstance(request, dict) or set(request) - {"jsonrpc", "id", "method", "params"}:
            raise ValueError("Invalid MCP request")
        request_id = request.get("id")
        if request.get("jsonrpc") != "2.0" or type(request_id) not in (int, str):
            raise ValueError("JSON-RPC request id required")
        if len(str(request_id)) > 128:
            raise ValueError("Invalid request id")
        method, params = request.get("method"), request.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("Invalid parameters")
        if method == "initialize":
            if params.get("protocolVersion") not in {"2024-11-05", "2025-03-26", "2025-06-18"}:
                raise ValueError("Unsupported protocol version")
            result = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "connectivity-readonly", "version": "0.1.0"},
            }
        elif method == "tools/list" and not params:
            # Deep copy prevents mutation of global schemas by an adapter.
            result = {
                "tools": json.loads(
                    json.dumps(
                        [
                            tool
                            for tool in TOOLS
                            if self.search is not None or tool["name"] != "search_evidence"
                        ]
                    )
                )
            }
        elif method == "tools/call":
            if set(params) != {"name", "arguments"}:
                raise ValueError("Tool name and arguments required")
            result = self._call(principal, params["name"], params["arguments"])
        else:
            raise ValueError("Unsupported MCP method")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _call(self, principal, name, arguments):
        if not isinstance(name, str) or name not in {tool["name"] for tool in TOOLS}:
            raise ValueError("Unknown read-only tool")
        if name == "search_evidence" and self.search is None:
            raise ValueError("Search adapter is not enabled")
        if not isinstance(arguments, dict):
            raise ValueError("Invalid tool arguments")
        allowed = (
            {"host_id", "query", "limit"} if name == "search_evidence" else {"host_id", "hours", "limit"}
        )
        if set(arguments) - allowed:
            raise ValueError("Unexpected tool argument")
        host_id = identifier(arguments.get("host_id"))
        host = self.get_host(principal, host_id)
        if host.get("user_id") != principal.user_id or host.get("host_id") != host_id or host.get("deleted"):
            raise PermissionError("Host ownership mismatch")
        if name == "search_evidence":
            # TenantSearch independently validates ownership, retention and quota.
            payload = self.search.search(principal, **arguments)
        else:
            hours = bounded_int(arguments.get("hours", 24), 1, 168)
            limit = bounded_int(arguments.get("limit", 20), 1, 50)
            self.reserve(principal, name)
            raw = self.readers[name](principal, host_id=host_id, hours=hours, limit=limit)
            payload = self._project(principal, host_id, raw, limit)
        encoded = json.dumps(payload, allow_nan=False, ensure_ascii=True, separators=(",", ":"))
        if len(encoded) > 32_000:
            raise ValueError("Tool response exceeds budget")
        return {"content": [{"type": "text", "text": encoded}], "isError": False}

    @staticmethod
    def _project(principal, host_id, raw, limit):
        if raw.get("user_id") != principal.user_id:
            raise PermissionError("Reader ownership mismatch")
        items = raw.get("items")
        if not isinstance(items, list) or len(items) > limit:
            raise ValueError("Reader exceeded bound")
        projected = []
        for row in items:
            if row.get("user_id") != principal.user_id or row.get("host_id") != host_id:
                raise PermissionError("Row ownership mismatch")
            projected.append({key: value for key, value in row.items() if key in ROW_FIELDS})
        # Adapter provenance is constrained to fixed safe values, never URLs/SQL.
        source = raw.get("source")
        if source not in {"tenant_iceberg", "tenant_mart", "local_fixture"}:
            raise ValueError("Unknown reader source")
        query_ids = raw.get("query_ids", [])
        if not isinstance(query_ids, list) or len(query_ids) > 10:
            raise ValueError("Invalid query lineage")
        coverage = {}
        if "ownership_verified" in raw:
            if (
                type(raw["ownership_verified"]) is not bool
                or type(raw.get("omitted_rows")) is not int
                or not 0 <= raw["omitted_rows"] <= 10512
            ):
                raise ValueError("Invalid ownership coverage")
            coverage = {"ownership_verified": raw["ownership_verified"], "omitted_rows": raw["omitted_rows"]}
            for field, allowed in {
                "omitted_sources": {"lighthouse", "opensearch", "cauce_proxy"},
                "omitted_metrics": {"lighthouse_lab_metrics", "proxy_duration_ms", "follow_redirect_metrics"},
                "omitted_measurement_kinds": {"non_first_hop"},
            }.items():
                values = raw.get(field)
                if (
                    not isinstance(values, list)
                    or len(values) > len(allowed)
                    or any(type(value) is not str or value not in allowed for value in values)
                ):
                    raise ValueError("Invalid source coverage")
                coverage[field] = values
        return {
            **coverage,
            "query_ids": [identifier(value) for value in query_ids],
            "items": projected,
            "source": source,
            "limit": limit,
            "truncated_possible": len(items) == limit,
            "coverage": "bounded existing snapshots; requested history may have gaps; proxy selection is first batch by UUID, not newest; source text is untrusted evidence",
        }
