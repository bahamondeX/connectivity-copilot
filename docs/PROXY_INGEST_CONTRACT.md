# Cauce ingress: local contract foundation

Status: implemented and tested locally; **not deployed and not collector interoperability proof**.
No proxy repository files, running containers, AWS resources or production routes
were changed for this work. Google OAuth is independent and remains blocked on
the owner's downloaded credential JSON path.

This is the initial foundation receipt. The subsequent durable SDK adapter and
successful, narrowly scoped real-collector test are documented in
[PHASE2B_DURABILITY.md](PHASE2B_DURABILITY.md). Neither increment is deployed.

## Source and privacy boundary

The vendored `urn:cauce:access-log:1.1` schema accepts source versions 1.0/1.1;
version 1.0 supports HTTP/1.1 only. See `copilot/schemas/CAUCE-NOTICE.md` for
provenance and the adjacent Apache-2.0 license. Test fixtures are source-produced
HTTP/1.1 and HTTP/2 example records, not production customer traffic.

An authenticated, server-owned mapping supplies user, namespace, host, route,
optional upstream and explicit transport. Events cannot supply tenant identity.
Mappings are immutable for a namespace: changes require a new namespace.
The canonical row strips paths and arbitrary error text, rejects headers, bodies,
cookies and unknown source fields, and scopes hashed connection references by
namespace and proxy instance. Parser errors expose static codes, never raw input.
The transport adapter must not log request bodies, tokens or validation values.

Preserve `observed`, `unknown`, and `not_applicable` per timing; never convert null
to zero. Only explicit transport/reuse evidence permits not-applicable inference.
`headers_ms` includes more than application execution. HTTP 200 with a complete
transfer does not prove business or gRPC success. Loss before JSONL emission is
unmeasured; accepted records cannot establish total request coverage.

## Two distinct proposed endpoints

These routes exist in the dependency-injected local adapter
`deploy/proxy_ingest_api.py`, not as deployed endpoints. There is deliberately no
default app, cloud handler or fallback authenticator. The live build allowlist
does not include this adapter.

| Proposed route | Input | Success contract |
| --- | --- | --- |
| `/v1/ingest/cauce-proposal` | JSON `proposal-1` envelope | 200, exactly `batch_id` and `accepted_count` |
| `/v1/ingest/proxy-events` | NDJSON plus batch UUID header | 202 for valid lines; 207 with zero-based line errors for partial rejection |

Both accept identity encoding or one complete gzip member. Compressed and
decompressed bodies are bounded to 524,288 bytes; batches to 128 events; NDJSON
lines to 16,384 bytes. Truncated/concatenated gzip, duplicate JSON object keys,
nonfinite numbers, unsupported protocols and unmapped routes are rejected.
Transport must bound the incoming stream before buffering, reject unsupported
methods/media types, and authenticate before schema work.

Cauce's current proposal collector requires a full-batch ACK and rejects extra
ACK fields. It cannot use a partial NDJSON ACK. A bad proposal rejects the entire
batch before persistence; an operator must fix a poisoned batch. Identical events
within a batch produce one canonical row but count as accepted at each position,
so the full ACK matches the collector's event count. Conflicting content for the
same stable event ID rejects the batch. Accepted means durable queueing, never
that Athena processing has completed.

## Idempotency and required durable sink

`prepare_batch` is pure validation. `accept_batch` calls an injected `DurableSink`
and only returns an ACK after a receipt matches both batch UUID and canonical
digest. Tests use an explicitly in-memory fake; it is not a production sink.
The sink must satisfy all these requirements before an endpoint ships (see the
follow-up document for implemented controls and remaining deployment gates):

1. Authenticate a high-entropy, expiring machine token with only a stored digest;
   bind its namespace and mapping on the server. Recheck current token, active
   user, host, namespace and global pause when reserving work.
2. Scope receipts by user + namespace + batch UUID. Same content returns the
   original receipt without another quota charge; changed content returns 409.
3. Atomically reserve quota before object writes; persist only sanitized canonical
   rows in S3; then atomically commit the durable receipt and outbox in DynamoDB.
   Never ACK an SQS-only message.
   Recover pending outbox jobs and handle orphan S3 objects with scoped cleanup.
4. Merge into Iceberg by authenticated namespace + instance + event, checking
   canonical payload hashes across different batches. Batch receipts alone do
   not deduplicate an event retried under another batch UUID.
5. Make deletion/revocation races fail closed, purge namespace data with host or
   account deletion, and apply the approved retention policy to new prefixes and
   table snapshots. Add narrowly scoped IAM and byte/request/global budgets.

The digest includes sanitized rows, acceptance counts and static line errors;
rejected raw content is neither retained nor hashed. Source timestamps must be
UTC within 30 days back/5 minutes ahead of validation. Retries after that window
are rejected by the current validation layer; durable receipt lookup before
revalidation needs a bounded, authenticated replay design before production.

## Verification and next integration gate

Run `make ci` for validation of the full repository.
Tests cover real source examples, identity injection, privacy filtering,
zero/null semantics, gzip limits, whole-batch vs partial behavior, duplicate and
conflicting IDs, tenant-scoped receipts and storage failures without success ACK.

Before deployment: implement the durable sink/token lifecycle and exact API
routes, AWS quota/retention/deletion integration and a recovery test. Then run an
actual Cauce collector against the service in an isolated environment, including
lost ACK, retry, invalid batch, expired/revoked token, cross-tenant access, worker
failure and deleted-host races. Do not claim compatibility until that passes.

## Local validation receipt

On 2026-11-17, `make ci` completed successfully: Ruff lint/format, mypy
(54 source files), 229 Python tests and 3 frontend security tests. Of these,
44 Python tests cover the new parser, ingress contract and HTTP adapter.
The node tests ran under the local Node v26.12.0, not production Node 22.
The isolated frontend dependencies were installed from the existing lockfile
with lifecycle scripts disabled; the shared Python environment was not modified.
Lambda/dev lockfiles now explicitly include the already-used jsonschema 4.26.0
dependency and the schema/license files are included in Python package data.
No AWS deployment, extra resource cost or Google credential change occurred.
