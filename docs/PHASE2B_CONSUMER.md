# Cauce analytical consumer: local increment

This increment is **not deployed**. It adds a recoverable consumer, closed SQL
plans, a read-only Glue schema planner, and namespace deletion/retention building
blocks. Production, its dashboard and the Cauce repository were not changed.
No Hito B service, backfill or paid cloud resource was started.

## Implemented path

The consumer accepts only a persisted server `job_id`. It resolves user,
namespace, host, immutable manifest and source versions from the existing outbox
and receipt. A machine token may expire or rotate after acceptance; the worker
does not need that credential to process an already accepted job.

Each namespace requires an immutable `host_config_version` captured from its
verified host. Both the host generation and the namespace pin are checked in the
authorization transaction. A changed and reverified URL cannot silently retarget
an older machine token. Missing pins fail closed. Any host configuration version
bump requires explicit namespace regeneration; this can include non-URL edits if
the existing host API increments its version for those fields.

The namespace maintains one assigned analytical job. A separate execution lease
fences overlapping invocations of that job, and checkpoints verify its owner.
The 1,020-second execution lease assumes deployment exclusively in a Lambda with
a maximum hard timeout of 900 seconds plus SDK/network grace. It is not a safe
lease configuration for an unbounded long-running worker. A running query retains
the namespace assignment between polls so another job cannot race its MERGE.

For each job, the consumer:

1. Validates exact source shape and server scope; filters events already outside
   the 30-day window before first processing.
2. Persists an immutable SQL plan and atomically reserves the existing user/global
   query budget with the query intent. Deterministic Athena client tokens recover
   a lost start response without another query reservation.
3. Checks for conflicting payload hashes, executes insert-only MERGE statements,
   and queries the inserted identities back. SQL is server-built; callers cannot
   supply table names, object keys, user selectors or arbitrary queries.
4. Checks every returned field, count, identity and payload against the accepted
   source before publishing immutable evidence linked to the successful query IDs.
   Missing rows, duplicate rows or altered values produce a quarantined failure.

Retryable Athena failures have at most three attempts per phase, each with a new
intent and separate budget reservation. Permanent failures stop the job. Unknown
query states keep the namespace assigned rather than assuming a query terminated.
Queries still running after the phase deadline are cancelled before release.

If a suspended job crosses the retention boundary, it cannot start a stale MERGE.
A known query is drained/cancelled. A lost-start intent without a query ID stays
blocked for reconciliation under a revoked namespace; it is not replayed as a new
write into the active analytical dataset.

The consumer is a trusted backend component, not a public API or general LLM tool.
An authenticated API must create/authorize jobs separately before queueing their
server IDs. Existing deployed workers cannot pick up these records accidentally:
their `pending` query remains separate from this outbox's `proxy_pending` state.

## Table and marts

The additive plan creates `connectivity_copilot.proxy_events`, Parquet/ZSTD in
`warehouse/proxy_events/`, partitioned by day, user and namespace. No existing
table is changed. The Glue planner validates format, column schema and location;
actual Iceberg partition/snapshot metadata still requires deployment verification.

Athena timestamps use milliseconds; `observed_at_text` preserves the original UTC
precision. Zero, unknown and not-applicable timing values remain distinct. The
minute mart contains event counts, HTTP 5xx, incomplete transfers, means,
**approximate** p95, DNS sample counts and unknown/not-applicable counts. It does
not infer total request volume, pre-log loss, availability or business success.
Its bounded row limit requires truncation reporting in the future API wrapper.

Every query is capped at 240,000 UTF-8 bytes, below Athena's documented 262,144-byte
limit. Large MERGEs are split deterministically; read-side joins carry only IDs
and hashes. Each statement is transactional in Athena engine 3, but an entire
multi-statement batch is not atomic. Earlier chunks may remain after a later
failure; no verified batch report is published until final evidence checks pass.

The new query reservation is 5,000 micro-USD per attempt, an engineering guard,
not a verified price or invoice. A normal three-query batch reserves 17,000 total
micro-USD including its earlier 2,000 admission reservation. Additional chunks
and retries reserve more; existing shared daily cost counters still bound starts.
The parent's read-only inspection found Athena engine 3, enforced workgroup
configuration and a 100,000,000-byte per-query scan cutoff. These values were not
changed. Cleanup queries need a separately bounded maintenance budget before
activation so erasure cannot be indefinitely blocked by an exhausted user budget.

## Erasure and retention

`ProxyDeletion.begin` revokes the namespace before waiting for bounded in-flight
Lambda operations to settle. The coordinator processes at most 25 receipt/job
references per call, checkpoints the returned cursor, recovers lost-start query
IDs from pinned intents and drains them before executing a scoped DELETE.
Missing or incompatible intents fail closed for operator reconciliation.

Only a successful logical DELETE permits version deletion under that exact
user/namespace's `proxy-raw/` and `proxy-evidence/` prefixes. Failed DELETEs or
partial S3 delete responses never claim completion. Retryable DELETE failures
are capped at three query intents. A repeated scoped version sweep checks for
late objects. The namespace tombstone remains; namespace IDs must never be reused.

The outcome is deliberately `awaiting_iceberg_rewrite_and_retention`, **not erased**.
Athena DELETE writes position-delete files. Snapshot expiry/VACUUM alone does not
prove removed-row bytes vanished from current live data files. Production must
perform partition-scoped rewrite/OPTIMIZE or verified whole-file removal, expire
superseded snapshots, and verify S3 version removal before claiming physical
erasure. No such destructive cloud maintenance was executed here.

The lifecycle plan expires raw/evidence current objects after 30 days and their
noncurrent versions after one day. Warehouse rules cover noncurrent versions
after seven days only; they never expire current Iceberg metadata/data by age.
The plan is not applied or scheduled. No precise S3/TTL deletion SLA is claimed.

## IAM review and activation gates

IAM Policy Autopilot 0.4.0 generated a reproducible static baseline with telemetry
disabled. That baseline is **not deployable**: it includes unresolved resource
wildcards and irrelevant governance-retention, ACL, replication and Object Lambda
permissions. It has not been uploaded or attached. The assessment is stored in
`docs/evidence/phase2b-consumer-iam-review.json`; the raw baseline stays ignored in
`.build/`. Do not treat generated IAM as validated minimum privilege.

Exact regeneration command from this worktree (local output only):

```sh
DISABLE_IAM_POLICY_AUTOPILOT_TELEMETRY=true uvx iam-policy-autopilot@latest generate-policies \
  ./copilot/proxy_consumer.py \
  ./copilot/proxy_store.py \
  ./copilot/proxy_retention.py \
  ./copilot/tenant_store.py \
  ./scripts/proxy_schema.py \
  --region us-east-1 --account 414135856271 --service-hints s3 dynamodb athena glue --pretty
```

Separate producer, consumer and erasure roles must be reviewed and validated:
producer raw writes only; consumer pinned raw reads, evidence writes, this table's
warehouse/catalog and the exact existing Athena workgroup/results prefix; erasure
only approved namespace raw/evidence versions plus scoped analytical cleanup.
Application tenant checks remain necessary because a backend execution role
processes more than one user. Role simulation and real negative IAM tests remain
required before activation.

Remaining production gates are explicit:

- Namespace/token owner APIs and gateway throttling/routes are not deployed.
- No proxy Iceberg table, consumer Lambda, dispatcher/poller or DLQ is deployed.
- Real Athena/S3 contention, IAM and failure tests remain pending.
- Account/host namespace indexes and calls from `TenantJobs.purge` are missing;
  standalone namespace deletion is not complete account or host erasure.
- Token/control-record cleanup and archival intent retention need integration.
- Daily retention, physical rewrite, snapshot maintenance and reconciliation must
  be scheduled with the approved controls and required concrete confirmations.
- FastAPI marts, dashboard panels and agent tools do not yet expose this dataset.

The next concrete activation step is a reviewed isolated stack plan with narrowed
roles, the new table and owner namespace indexes, initially disabled ingress and
dispatch. Then run real cloud isolation/recovery/erasure tests before enabling
the low-frequency collector. Existing demo routes and schedules must remain pinned.

## Reproducing local checks

Use the shared Python environment read-only. The optional DuckDB 1.4.3 wheel is
installed only in `.build/sql-lab` from `requirements-sql-lab.in`; it is excluded
from Lambda and AgentCore packages. Example:

```sh
MYPY_CACHE_DIR=/dev/null make ci PYTHONPATH=.build/sql-lab:.:deploy
```

Set `CAUCE_COLLECTOR_BINARY` to an existing owner-built collector and
`DYNAMODB_LOCAL_JAR` to the checksum-verified official local JAR to opt into the
real local integrations. Tests copy the collector and use temporary storage,
verified loopback TLS, an explicit test CA, fictitious credentials and terminated
local processes. They do not modify Cauce or call real AWS.

DuckDB executes the actual conflict/MERGE/evidence SQL and writes Parquet/ZSTD;
it is not Athena engine 3 and these files are not an Iceberg table. The mart lab
uses an explicit `approx_percentile` to `approx_quantile` compatibility macro for
shape/scope checks, not proof of numerical equivalence. DynamoDB Local tests real
parallel transaction/fence behavior while S3 is an atomic fake. Moto tests are
single-threaded/deterministically interleaved rather than concurrency evidence.

Official references:
[Athena MERGE](https://docs.aws.amazon.com/athena/latest/ug/merge-into-statement.html),
[query limits](https://docs.aws.amazon.com/athena/latest/ug/service-limits.html),
[Iceberg DELETE](https://docs.aws.amazon.com/athena/latest/ug/querying-iceberg-delete.html).

## Verification receipt for this increment

The previously supplied collector release path was absent during this increment.
That integration initially failed explicitly rather than being silently skipped.
Only Cargo manifests/lockfile, Rust source, schemas and license were copied into
an ignored source snapshot; all 17 file hashes matched before and after copying.
The collector alone was rebuilt there with `--locked`, two build jobs and an
isolated Cargo home/target. The Cauce repository, its target, containers and state
were never modified. Snapshot hashes are in
`docs/evidence/cauce-collector-source-provenance.json`.

The new test binary SHA256 is
`c65a13ebbf983432120cf010cb1590c0072755afe00880e7b08658c7a0d0935a`.
It retained two fixture events when a committed ACK was hidden, reused its batch
UUID on retry, drained the spool to zero, and the local consumer executed the
closed SQL and exported two Parquet rows with verified evidence. Query IDs in
this SQL lab are local identifiers, not real AWS Athena execution IDs.

The final combined run on 2026-11-17 passed **298 Python tests and three frontend
tests, with zero skips**, plus Ruff lint/format and mypy (59 source files). This
includes the real copied-source collector, DynamoDB Local simultaneous writer
fences, SQL/Parquet checks and the host-generation pin regressions. Evidence is
recorded in `docs/evidence/phase2b-consumer-local.json`. Frontend security tests
used local Node 26.12.0; production Node 22 was not revalidated in this increment.
Historical phase-2B receipts remain labelled as the earlier increments.
