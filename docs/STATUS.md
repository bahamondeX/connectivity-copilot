# Implementation status

## Working locally
- CLI HTTPS collector with exact URL allowlist, public DNS validation and curl IP pinning.
- DNS lookup time, TCP connect time, TLS handshake interval, post-TLS TTFB, total HTTP time.
- TLS certificate verification by curl, but no expiry/issuer inventory yet.
- SQLite idempotency by event ID; bounded Parquet export with explicit schema and UTC timestamps.
- FastAPI read-only measurements/diagnosis, LangGraph deterministic assessment, LangChain read-only tool.
- Nuxt dashboard with replay/live provenance, stale-data flag, evidence IDs and no fabricated fallback.
- RIPEstat public prefix context adapter, fetched once in this environment without probing the prefix.

## Integration code, NOT end-to-end validated in cloud
- Injected-client S3 raw writer, bounded Athena query, lexical OpenSearch retrieval (unit tests only).
- Lambda handler: packaging contract only. Requires curl binary and a durable S3 write before scheduling.
- SQL template: Iceberg v2 table and MERGE; staging registration/catalog and IAM still need wiring.
- Terraform foundation: S3, Glue catalog and capped Athena workgroup; no provider validation or apply.

## Pending
- Bedrock model calls, AgentCore deployment and auth, MCP server, embedding/hybrid search.
- Multi-region collector deployment, Globalping / Atlas integration, full RIS MRT backfill.
- Durable scheduler/event IDs, DLQ, retries, workload rate controls, raw-to-Iceberg manifest and commits.
- Production auth, tenant isolation, retention, observability and measured budget.
- Big Data benchmark: current small fixtures do NOT demonstrate high-volume data processing.

No cloud resource has been created. No production target was probed. No GitHub Actions.
The missing original attachment is not present in this workspace; implementation follows the delegated written scope.
