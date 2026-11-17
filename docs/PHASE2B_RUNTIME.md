# Cauce owner control plane and dedicated runtime

This increment is **local implementation**, not deployment evidence. It builds on
`d595a3d` consumer, with no AWS writes, provider secret reads, or external probes.
Existing private API behavior is preserved unless `PROXY_MANAGEMENT_ENABLED=1`.
Do not enable that flag before IAM, queue, table and tenant-erasure gates below.

## Routes and identity

All owner routes use the existing Cognito verifier and API quota dependency.
No request can select a user ID, bucket, SQL, queue, object key or evidence owner.
Requests have closed schemas. Responses are `private, no-store`.

| Route | Contract |
|---|---|
| GET `/v1/proxy/namespaces` | Raw array, owned active namespace metadata |
| POST same | `{host_id:UUID, route_id, upstream_id?:string|null, transport?:unknown|tcp|tls|unix}`, required UUID `Idempotency-Key`; 201 |
| DELETE `/v1/proxy/namespaces/{namespace_id}` | Revoke namespace access and queue erasure; 202, **not physical-erasure completion** |
| GET `/v1/proxy/namespaces/{namespace_id}/tokens` | Raw array `{token_id,created_epoch,expires_at,status}`; no secret/digest |
| POST same | `{ttl_seconds?:int3600..604800,replace_token_id?:UUID|null}`, required UUID `Idempotency-Key`; 201 returns plaintext `token` once |
| DELETE `/v1/proxy/namespaces/{namespace_id}/tokens/{token_id}` | Revoke only the owned token |
| GET `/v1/proxy/namespaces/{namespace_id}/jobs/{job_id}` | Owned status/phase/query IDs/error-code metadata, no plans or S3 refs |
| GET same + `/evidence` | Only a completed owned job, immutable version/hash-verified evidence with matching user/namespace/host/query lineage |

Namespace, host and job IDs are UUIDs. Route/upstream IDs match
`^[A-Za-z0-9_.:-]{1,64}$`. The host must belong to the caller, be active and have
unexpired verified ownership. The immutable `host_config_version` pin is copied
from that host by the server. Any later host-generation change invalidates the
old namespace; create a new namespace/token. Transport denotes socket transport,
not HTTP protocol version.

## Credential lifecycle and atomic limits

- At most three active namespaces per user, enforced by a transactional counter.
- At most four unexpired active token slots per namespace, enforced by version
  compare-and-swap in the same transaction as credential/index creation.
- Token format is `cc_ingest_v1.<uuid>.<256-bit-url-safe-random-value>`.
  Only SHA-256 digest, scope, identity, timestamps and revocation flags are stored.
- Plaintext appears only in the successful creation response. No retrieval API,
  storage, log, URL parameter, or later replay can recover it. A repeated successful
  request returns 409 `token_already_issued_secret_not_retrievable`. If a response
  is lost, revoke the metadata-visible token and issue a fresh request/token.
- Rotation revokes the selected old token atomically while creating its replacement.
  TTL is 1 hour through 7 days, independent of DynamoDB TTL eventual cleanup.
- Owner index: `USER#sub / INGEST_NS#namespace`.
  Namespace token index: `INGEST#sub#namespace / TOKEN#token_uuid`.
  Token metadata: `INGEST_TOKEN#token_uuid / META`.
  These indexes are written atomically, so cleanup does not scan every token.

## Runtime boundaries

`proxy_runtime.ingest_handler` wraps the bounded authenticated ingest app:
POST `/v1/ingest/cauce-proposal` (JSON) and
POST `/v1/ingest/proxy-events` (NDJSON). It is separate from Cognito owner routes.
The server determines identity from the machine token. The store independently
rechecks ownership/host generation/proof/quota/global pause at persistence time.

`proxy_runtime.dispatcher_handler` queries `PendingJobs` with
`dispatch_state=proxy_pending`. It conditionally claims a poll window, sends only
`{job_id:UUID}` to **PROXY_JOBS_QUEUE_URL**, and retains the outbox marker until the
consumer reaches a terminal state. It never calls legacy `mark_dispatched`.
At most 100 entries are inspected and 10 sent per invocation; 60-second retry
windows survive crashes and SQS failures. Use a dedicated one-minute Scheduler.

`proxy_runtime.consumer_handler` consumes the dedicated queue only. Configure
SQS event source `ReportBatchItemFailures`, batch size 1, reserved concurrency 1
initially, DLQ maxReceiveCount >=5, worker hard timeout <=900 seconds and queue
visibility >=6 times that timeout. Read-only API evidence fetch does not run SQL.
Nonterminal queries stay discoverable for later polls rather than hot retries.
A `retention_reconciliation_required` result quiesces its namespace and fails the
message; alarm/DLQ investigation is required, never blindly replay a stale MERGE.

`proxy_runtime.purge_handler` performs bounded erasure-coordinator steps over
`proxy_purge_pending`, respecting the 1020-second revoke/worker settle barrier.
Run separately on a minute schedule with concurrency 1 and timeout <=900s. Do not
send erasure payloads to either legacy worker or ingest consumer. Already-deleted
namespaces keep their stable erasure request. Erasure state remains
`awaiting_iceberg_rewrite_and_retention` until an additional verified rewrite,
snapshot and S3 version removal process proves physical erasure. Daily polling
in that state is reconciliation, not an erasure-completion claim.

`TenantJobs.purge` has an optional control-plane hook before tenant/host cleanup.
It discovers all owned namespaces (including tombstones), revokes them and queues
stable namespace erasure jobs even after user/host tombstoning. Enable the flag on
the tenant worker as well as API. The owner namespace/token indexes remain until
physical erasure is verified; expired/revoked token metadata has bounded TTL.
No destructive lifecycle policy is applied by this code or increment.

## Deployment gates and least-privilege approach

1. Read current resources and compare before any mutation. Preserve existing API,
   demo, auth and tenant worker behavior. `scripts/proxy_schema.py` only plans:
   apply/verify the precise `connectivity_copilot.proxy_events` Iceberg schema and
   location, actual `connectivity-copilot` workgroup and correct lake bucket.
2. Build the pinned artifact; allowlist now contains `proxy_ingest_api.py`,
   `proxy_management.py`, `proxy_runtime.py`. Copilot schemas are packaged too.
3. Provision separate ingress, dispatcher, consumer and erasure Lambda roles and
   the proxy queue/DLQ/event source/schedules. Scope trust to Lambda and scheduler
   source/account where supported. Keep API/ingress/consumer concurrency bounded.
4. Generate/review policies from the exact Python sources with AWS IAM Autopilot.
   **Do not apply `.build/proxy-iam-baseline.json`**: its wildcard accounts,
   buckets/tables/keys, Object Lambda, ACL/legal hold/governance/replication powers
   are not required. Use resource boundaries and Service Authorization Reference
   for constructs unsupported by that generator. No role should read Cognito
   provider details, Secrets Manager, arbitrary buckets or another project.
5. Role separation: owner API needs existing JWT auth plus users/hosts reads and
   control scoped reads/transactions; no Athena or SQL writes. Machine ingress
   needs users/hosts/control guards+receipts/quotas and immutable Put/Get/Head in
   proxy-raw/proxy-evidence prefixes only. Dispatcher needs PendingJobs query,
   scoped outbox UpdateItem and SendMessage to one proxy queue only. Consumer needs
   scoped control/tenant guards, immutable evidence access, exact-workgroup Athena
   Start/Get/Stop/GetResults, exact Glue database/table and warehouse/results S3
   permissions required by those SQL operations. Erasure alone needs version list
   and DeleteObjectVersion on owned proxy raw/evidence prefixes plus exact-table
   SQL DELETE. Neither ingress nor consumer needs S3 delete/version bypass powers.
6. An IAM baseline based only on Python SDK calls is insufficient: SQL-issued
   Iceberg MERGE/DELETE also requires Glue and warehouse/result S3 authorization.
   Validate with policy simulation and one controlled owned-namespace end-to-end
   test; prove negative cross-tenant and non-project-resource access. Do not use
   broad baseline permissions to make a failing test pass.
7. Add exact API Gateway routes only, JWT authorizer on owner routes and bounded
   payload/rate protections on machine ingress before enabling public access.
   Reject unknown machine tokens before parsing; API Gateway/WAF limits are also
   necessary against unauthenticated token-lookup cost amplification.
8. Enable optional owner panel only after backend contracts work. Production test
   must prove user -> verified host -> namespace -> one-time token -> actual Cauce
   collector -> S3 receipt -> SQS -> Athena engine3 -> verified evidence -> UI.
   Local FakeAthena tests do **not** establish live engine3/IAM compatibility.
9. Prove host/account deletion discovers namespaces and quiesces workers; verify
   stale-query reconciliation and 1020-second barrier against actual configured
   Lambda timeout. Establish alarms on failed messages, age/backlog, Athena scans,
   throttles, retention reconciliation and budget thresholds.

Runtime clients reuse explicit us-east-1 SDK config with bounded timeouts and
standard retries. Machine runtime rejects any lake bucket other than
`connectivity-copilot-414135856271-us-east-1`. No new provider calls/model invocations
or cloud costs occurred during this implementation.

The bounded owner job discovery route is GET
`/v1/proxy/namespaces/{namespace_id}/jobs?after_batch_id=UUID&limit=25`, returning
`{items:[{job_id,status,...}],next_batch_id:UUID|null}`. Cursor keys are rebuilt
with the authenticated owner/namespace server-side. Pages follow batch UUID key
order, not chronological order; use `created_epoch` when displaying a page.
Avoid API Gateway request/response body data tracing: successful token responses
contain one-time credentials and must not be captured by access/debug logs.
