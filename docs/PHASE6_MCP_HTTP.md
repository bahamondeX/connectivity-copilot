# Authenticated read-only MCP HTTP adapter (opt-in)

This increment implements local adapters and tests. It does not create an
OpenSearch collection, API Gateway route, IAM permission, provider credential,
AWS resource, or deployment. Existing functionality remains unchanged unless
`MCP_ENABLED=1` is set on the existing tenant API Lambda. Its `make_app` factory
also accepts the explicit `mcp_enabled=True` test/dependency-injection option.

## Protocol and authentication

The endpoint is `/v1/mcp`. POST supports stateless JSON responses using the
2025-03-26 and 2025-06-18 Streamable HTTP versions. Every RPC request uses the
existing Cognito JWT verification/account/API quota dependency. No identity,
tenant selector, session cookie, SQL, object key, endpoint or search DSL can be
provided in tool arguments. There are no server session IDs or SSE subscriptions.
An authenticated GET returns405; no listener stream is offered. An allowed-origin
browser preflight is metadata-only and returns204 without requiring credentials.

Supported messages:

- `initialize`: `protocolVersion`, capabilities object, and clientInfo with bounded
  name/version strings are required. Responds with the negotiated version and
  read-only tool capability.
- `notifications/initialized`: authenticated, returns202 with an empty body.
- `tools/list`: lists only tools with an actual configured reader. Search is not
  listed or callable when no real OpenSearch adapter is present.
- `tools/call`: closed host/window/limit schemas are enforced by ReadOnlyMCP.
  Unknown methods/arguments receive JSON-RPC errors, never fallback execution.

Clients send `Authorization: Bearer <Cognito-access-token>`,
`Content-Type: application/json`, `Accept: application/json, text/event-stream`
and, after initialization, `MCP-Protocol-Version: 2025-06-18` (or negotiated
2025-03-26). Missing version headers use2025-03-26 compatibility behavior.
HTTP legacy SSE/2024 transport is not exposed; existing transport-independent
ReadOnlyMCP2024 callers retain their existing contract.

This adapter provides authenticated transport with the existing Cognito client;
it does not implement OAuth dynamic client registration or MCP protected-resource
metadata/discovery. Clients must already obtain the intended Cognito token.
It should not be advertised as universal automatic OAuth onboarding.

Request bodies are capped at8KiB while streaming. JSON arrays/batches, duplicate
keys, nonfinite numbers, malformed UTF-8/JSON, identity injection and unknown
methods are rejected. Cookies are rejected. A present Origin must exactly equal
`https://connectivity.oscarbahamonde.com`; nonbrowser clients may omit Origin.
Responses are private/no-store. No token/request body or source evidence is logged.
Authentication/quota failures are HTTP401/429; unavailable/foreign tool evidence
returns a generic JSON-RPC error without resource names or owner information.

The protocol behavior follows the official JSON response/no-SSE option:
https://modelcontextprotocol.io/specification/2025-06-18/basic/transports

## Actual readers and provenance

`EvidenceReaders` always checks enabled account/global pause and owned active
host before and after reading evidence. Already-collected first_hop passive public
probe observations may be read without domain ownership proof, matching original
specification2.3.4 and2.5. This does not start a request, resolve DNS, scan, or add
an active fallback. Unverified/expired-proof hosts exclude follow_redirects,
unknown/non-first-hop kinds and all proxy sources, even if older richer samples
exist. Proxy reads still require unexpired ownership proof. Lighthouse/search
requirements remain unchanged and strict. `ownership_verified`, omitted_sources,
omitted_metrics, omitted_measurement_kinds and omitted_rows expose this coverage
restriction. Proof revocation during reading removes richer rows before return. It reads the
server's measurements cache pointer, validates its owner/queryUUID, then loads
that owner's query-keyed `tenant-evidence/sub/queryUUID.json` snapshot. It rejects
foreign rows, mismatched query identity, removed-host snapshots, missing timezone and
oversized snapshots. No caller can select a query ID or S3 object key. Existing probe snapshots are
trusted published S3 records; unlike proxy evidence this legacy reader does not
claim a version/hash proof or rerun the original Athena query.

If proxy management is also enabled, the reader enumerates owned namespace
metadata, filters the selected host and reads at most one completed server job per
namespace (up to three namespaces). Proxy evidence uses existing pinned S3 version,
SHA256 and tenant/host/namespace/query lineage checks. Batch enumeration follows
UUID order: this is a bounded evidence sample, **not newest/full history**.

`connectivity_evidence` returns at most50 projected rows, requested window1–168h,
and verified query UUID lineage. Raw user IDs, scope selectors, SQL, plans,
credentials, private fields and S3 references are removed. Final MCP text output
is capped32KB. Existing snapshots can cover less than the requested window;
coverage wording explicitly says this is not complete history.

`connectivity_marts` computes aggregates only from those actual bounded loaded
rows. Probe end_to_end_ms/DNS metrics and proxy duration_ms form distinct groups;
probe vantage/mode/measurement_kind remain separate. p50 is the exact median;
p95 uses nearest rank. No headers_ms-to-TTFB reinterpretation, absent numeric
metric substitution, completeness claim, new Athena query or model inference
occurs. These are snapshot-derived aggregates, not new materialized Iceberg marts.

Tools charge the existing atomic API quota additionally to transport auth quota.
The writes involved are authentication/account bookkeeping and quota counters;
tools never alter application data or start SQL/model/probe/index actions.
`search_evidence` is withheld until a genuine backend is explicitly supplied.

## Activation and canary

1. Build the pinned artifact; packaging now includes mcp_api.py/mcp_readers.py.
2. Verify the current API role reads tenant snapshots. Proxy evidence additionally
   requires already-reviewed control base Query and proxy-evidence GetObjectVersion
   grants; keep proxy management disabled otherwise. No Athena SQL privilege is
   needed for MCP snapshot tools and no OpenSearch resource is needed.
3. Set MCP_ENABLED=1 only after tests and add exact POST/GET `/v1/mcp` API Gateway
   routes to the existing API integration, preserving JWT/auth boundaries and
   throttles. Do not add a wildcard BFF route; frontend BFF/UI is unchanged.
4. Obtain a real existing Cognito session and initialize/list tools. A data call
   uses an owned active host and actual published first_hop snapshot. Unverified
   hosts can demonstrate passive reads, explicitly marked ownership_verified=false.
   Proxy/richer evidence still requires real verified ownership; pending DNS proof
   cannot be replaced by fixtures. A different user must fail to read the host.
5. Verify expired/revoked JWT, disallowed Origin, cookie auth, forged user/sql,
   unknown method, excessive body/window/limit and quota exhaustion denial.
   Confirm no SQL/model invocation occurred and query lineage matches the snapshot.
6. Rollback is removing exact routes and MCP_ENABLED. No database migration or
   data deletion is required.
