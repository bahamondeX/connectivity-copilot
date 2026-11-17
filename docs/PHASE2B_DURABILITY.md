# Phase 2B: durable ingress increment

The follow-up local analytical consumer and erasure work is documented in
[PHASE2B_CONSUMER.md](PHASE2B_CONSUMER.md). Neither increment is deployed.

## Result and deployment boundary

`copilot/proxy_store.py` implements an injectable boto3-backed durable sink and
machine-token verifier. The local HTTP adapter now carries a server-issued grant
to the sink so token revocation can be checked again at commit time. No endpoint,
table, policy, schedule or production artifact was deployed in this increment.
No Hito B backfill, OpenSearch service or other paid resource was started.
Google OAuth remains independent, awaiting the owner's credential JSON path.

## Existing infrastructure checked by read-only AWS APIs

Account 414135856271, region us-east-1, was confirmed through STS. The live bucket
`connectivity-copilot-414135856271-us-east-1` has versioning Enabled and default
AES256 encryption. The control table is ACTIVE, on-demand, with `PendingJobs`
partitioned by `dispatch_state` and sorted by `created_epoch`.

Identity, Tenants, Runtime and Operations stacks were UPDATE_COMPLETE. Toolkit
was CREATE_COMPLETE. The separate Authentication stack remains ROLLBACK_COMPLETE;
this read does not establish its original failure cause, and it was not changed.
Gateway routes for overview/diagnosis/measurements/agent and `/v1/*` remain JWT
protected; only `/health` is anonymous. No dedicated ingest route exists there.
This is configuration inspection, not a new full browser-to-agent verification.

The real Cauce schema was read again without writing to its repository. SHA256
`ce7d9ceef5dbb30d507cc61e0d439fa08cb591fe0a7f0fe202d333e9cc653cd7`
still matches the vendored schema. Rust's current collector requires exactly the
batch UUID and full event count in its ACK; it has no partial-acceptance protocol.

## Persistence state machine

1. Verify an expiring `proxy:ingest` machine token using a stored SHA256 digest,
   constant-time comparison and a server-owned namespace mapping. Require active
   user, host, namespace and token, valid host ownership proof and no global pause.
2. Limit authenticated requests per token and globally per minute. Replay a
   matching completed receipt without repeating object writes or cost reservation.
3. Atomically create `ADMISSION#batch` with byte/batch counters and the existing
   user/global `COST#day` reservations. This happens **before** S3 writes. A failed
   attempt retains its conservative reservation; it is not an unmetered retry.
4. Limit pending upload attempts. Write sanitized events under
   `proxy-raw/user/namespace/events/stable-event-hash.json` with `IfNoneMatch=*`.
   Identical events across batches reuse the object; changed canonical content
   conflicts. Require non-null S3 version IDs. Write an immutable batch manifest
   referring to each exact version and SHA256 of the stored bytes.
5. Atomically recheck all authorization controls and the admission, then create
   `BATCH#batch` receipt and a separate `INGEST_JOB#job` outbox item. Only this
   completed transaction permits a full ACK. The final outbox item uses
   `dispatch_state=proxy_pending`; the deployed worker queries `pending`, so it
   cannot accidentally consume this new job type.

Receipt/admission keys include both user and namespace. Raw bearer values are
never persisted. The batch digest deliberately excludes token identity, allowing
an authorized same-namespace credential rotation to replay the same receipt.
Source events cannot override any authorization identity. Recovery reads the
scoped receipt, checks its manifest, and fetches version-pinned objects with
content-hash and tenant/host checks. It does not claim analytics completion.

The use of [conditional S3 writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
and [DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html)
follows their documented concurrency contracts. A DynamoDB transaction does not
make the preceding S3 writes part of the same atomic operation.

## Default local guardrails

| Control | Implemented default |
| --- | --- |
| Authenticated requests | 6 per token/minute; 30 globally/minute |
| New admitted batches | 240 per user/day; 2,400 globally/day |
| Reserved sanitized storage | 5 MiB per user/day; 50 MiB globally/day |
| Pending upload attempts | 4 per admission; completed receipt replays exempt |
| Cost reservation | 2,000 micro-USD per new admission against existing cost caps |
| Admission/receipt/outbox TTL attribute | 31 days; **not proof TTL is enabled or timely deletion** |

The byte reservation includes a conservative allowance for version references.
The cost reservation is an engineering guard, not an AWS quote or measured bill.
Retry-cap exhaustion requires an operator recovery procedure; it does not reset
after one minute. API responses distinguish that condition from a minute rate
limit and do not advertise a false short Retry-After. No quota management API or
token issuance UI was deployed. Limits are not yet a validated monthly invoice cap.

## What was tested

Local tests cover durable receipt replay, cross-batch event deduplication, changed
payload conflicts, namespace/row isolation, lost admission and commit responses,
partial S3 writes, version-pinned recovery, byte/batch/cost rollback, request and
retry caps, pending-job recovery, and revocation between upload and final commit
(token, namespace, host, user, global pause and expired ownership proof).

Moto is used only for simulated SDK behavior and deterministic stale-request
interleavings. Its [official FAQ](https://docs.getmoto.org/en/latest/docs/faq.html)
explicitly disclaims multithread safety. An initially intermittent threaded Moto
test was replaced rather than treated as proof of production isolation.

Two actual simultaneous-request cases passed against **DynamoDB Local 3.3.2**:
identical batch IDs produce one receipt/job/reservation; different batches with
the same event produce two receipts/jobs/reservations and one event object.
Each thread uses its own boto3 session/resource. S3 in these two tests is an
explicitly atomic in-memory fake; real cloud S3 contention/IAM remains untested.
The JVM uses only fictitious records/credentials, in-memory storage, a temporary
port and disabled telemetry, and is terminated by the fixture.

The JAR distribution was downloaded through the official AWS documentation link
and checked against its published archive checksum:
`7a94eb65f81aee270738751a4e5e3e6a7ad02a5d25194f55b83e08ec2ba6342b`.
This distribution is labeled `v2.x` in that link but its `-version` reports 3.3.2.

### Real collector interoperability, limited to the tested setup

An existing owner-built ARM64 Cauce collector was copied into temporary storage,
without rebuilding or modifying the proxy. Binary SHA256:
`956a428da3f333b367e1ebe62d92151b4541c40d7f44ca3598a2bf0d662ea1db`.
It sent two complete HTTP/1.1 fixture events through a loopback HTTPS server into
the real local API adapter and SDK sink with Moto S3/DynamoDB. TLS certificate
validation remained enabled, with an explicit temporary test CA.

The first request committed, but the harness replaced the network ACK with 503.
Cauce retained both events in its SQLite spool. On restart it sent the same batch
UUID, received the exact full ACK, and drained its spool to zero. There was one
outbox job, two unique events and one cost reservation per applicable budget.
This establishes local compatibility for this binary/contract/fixture setup;
it does not establish production AWS, all collector configurations, sustained
throughput, or live HTTP/2 traffic compatibility.

Reproduce the opt-in tests by setting `CAUCE_COLLECTOR_BINARY` to an existing
owner-selected binary and `DYNAMODB_LOCAL_JAR` to a verified official JAR, then
running `make ci`. Both integrations skip explicitly when these are absent.
They require local socket permission. Generated binaries, test keys and databases
are temporary or ignored build artifacts and are excluded from source archives.

Final combined `make ci` on 2026-11-17 passed with both opt-in integrations
enabled: **263 Python tests, 3 frontend security tests, Ruff lint/format and
mypy (55 source files)**. No tests were skipped in that combined run. Frontend
tests used local Node 26.12.0; production Node 22 was not revalidated here.

## Required before production activation

- Add owner-authenticated namespace provisioning and bounded token issuance,
  expiry, rotation and revocation, with no plaintext credential retrieval.
- Add the exact machine-authenticated gateway routes and a safe deployment plan;
  preserve existing Cognito routes, schedules and dashboard behavior. Configure
  gateway throttling before exposure: unknown-token lookups also cost capacity,
  and authenticated token counters alone do not bound anonymous request abuse.
- Implement the analytics consumer's Iceberg MERGE, stable-ID/hash checks, leases,
  retries/DLQ and evidence/query linkage. Durable queueing is not an analytics ACK.
- Integrate new prefixes/control records/table into host/account erasure and
  approved retention, including TTL configuration and expired admissions/outbox
  monitoring. No cleanup policy was silently activated by this code.
- Resolve the S3 orphan/purge race: a revoked request may already have uploaded
  sanitized objects but cannot get a receipt. A purge barrier/reconciliation after
  in-flight requests settle is required; denying the ACK alone is not erasure.
- Implement bounded operator recovery for exhausted pending attempts and alert
  on oldest pending work; run IAM, real AWS concurrency/failure, retention and
  deletion-race tests before public ingress. Verify aggregate service costs.

The disk became full during local verification. Only this worktree's regenerated
mypy cache and npm dependencies were pruned; `jose` was retained for frontend
security tests. Source, backups, the shared Python environment and proxy files
were preserved. A frontend build would require reinstalling its locked dependencies.
