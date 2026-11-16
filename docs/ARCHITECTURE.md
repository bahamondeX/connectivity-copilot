# Architecture and boundaries

Local verified path:
CLI collection / labeled replay -> SQLite event store -> Parquet export
                                   -> FastAPI -> LangGraph evidence assessment -> Nuxt
Public RIPEstat context -> separate JSON capture -> read-only API -> dashboard

Planned AWS path:
EventBridge Scheduler -> Lambda collectors -> S3 raw + immutable batch manifest
-> normalized Parquet staging -> single-writer Athena MERGE -> Iceberg metadata in Glue
-> hourly marts -> FastAPI / read-only Lambda tools -> LangGraph + Bedrock on AgentCore
Documents stored in S3 -> approved text chunks -> OpenSearch -> evidence tool

Separate ingestion time, source observation time and provider query time. An ASN context
snapshot cannot prove a BGP change or application outage. Do not merge these semantics.

## Data correctness
Stable scheduler event ID + target + vantage required for deployed idempotency. Generate a
new ID for a distinct observation. Never deduplicate legitimate measurements by timing value.
Partition Iceberg by day(observed_at); avoid high-cardinality target partitions. Register staging
and serialize commits. Reconcile raw input count, staging count and table count. Exporting Parquet
is not an Iceberg commit. Preserve partial/error outcomes. Local export excludes addresses list;
original records retain DNS answers. Need timestamp normalization to UTC in Athena staging.

## Production gating
Targets are operator-managed exact URLs; no dashboard endpoint executes probes. Authentication
and tenant authorization must be added before exposing this local API. No Nuclei/ZAP or scanning.
Curl pins the validated public IP, verifies TLS and disables proxies/redirects; DNS failures return
an error observation. DNS lookup timeout currently depends on the OS resolver; a Lambda deployment
must impose an overall invocation timeout and configure a bounded DNS resolver. Lambda needs curl.
A query cutoff is per query, not a monthly budget. No paid invocation until budget is authorized.

## Sizing and costs, not a quote
10 targets * 3 vantages * 288 cycles/day = 8,640 measurements/day at 5-minute cadence.
Measure bytes/event and retained days; do not call this Big Data until real volume is benchmarked.
Cost dimensions: Lambda requests/GB-seconds, S3 storage/requests, Athena scanned bytes,
OpenSearch baseline/OCUs, AgentCore CPU/memory, Bedrock tokens, API and frontend hosting.
No fixed dollar estimate is asserted without region/model/retention. Avoid NAT gateway unless needed.
For scale demonstration, add licensed RIS historical windows, count real records and file bytes,
and measure Parquet compression, Athena scan reduction and snapshot correctness.

## Official references
- https://stat.ripe.net/docs/data-api/api-endpoints/prefix-overview
- https://docs.aws.amazon.com/athena/latest/ug/querying-iceberg-creating-tables.html
- https://docs.langchain.com/oss/python/langgraph/graph-api
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started.html

AgentCore runtime/model integration is pending: verify its current HTTP container contract,
ARM64 packaging, inbound authentication, scoped execution role and model access before deployment.
The current deterministic graph is not an LLM and does not execute arbitrary tools or remediation.

## RIS coverage warning
RIPEstat BGP Updates queries by ASN omit withdrawals because withdrawal messages have no AS path.
Never label an ASN query's withdrawal count complete. For prefix-based history reconstruct state
from the applicable snapshot and updates, retaining collector/peer perspective. BGPlay history
availability must be checked for the requested period (parent research notes index starts in 2024).
- https://stat.ripe.net/docs/data-api/api-endpoints/bgp-updates.html
- https://stat.ripe.net/docs/data-api/api-endpoints/bgplay.html
Current code uses only prefix-overview; it makes no withdrawal-count or BGP incident claims.

## Timing contract (backward-compatible correction)
`dns_ms` measures the OS resolver plus validation. Existing `total_ms` remains curl's
`time_total * 1000`, excluding the separate pre-curl DNS lookup because --resolve pins the IP.
It is NOT whole-probe elapsed time. `median_total_ms` retains that legacy meaning.
New `end_to_end_ms` uses the monotonic clock from immediately before DNS resolution through
curl process completion: DNS, validation, subprocess launch/collection and HTTP transfer.
It excludes URL authorization, persistence and later JSON parsing. Therefore it can exceed
`dns_ms + total_ms`; do not interpret that difference as network latency.
Failures keep completed-duration metrics null; status/error records the failed observation.
HTTP 4xx/5xx responses with a completed curl transfer retain timings and status=http_error.
New `median_end_to_end_ms` and `end_to_end_samples` use only measured non-null values.
Historical records without this field remain null (no reconstructed or mixed legacy totals).
Parquet gains a nullable double; existing AWS deployments would require the additive SQL
migration, staging schema update and view replacement. No deployment currently exists.
