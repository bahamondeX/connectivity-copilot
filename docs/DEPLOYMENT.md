# Current verified status — 2026-11-17

Google sign-in was verified in the real Chrome session through Cognito to the
private dashboard, including the direct Google button after redeployment.
The confirmed native administrator retained sub
`64f864b8-2091-708a-e408-35a7e08e8678`, its two existing hosts and Athena evidence.
The Google provider was added by a guarded Identity-stack update without replacing
the pool/client or changing other resources. The credential was uploaded opaquely
to the existing Secrets Manager secret; no secret value was printed or retrieved.

Production frontend is `dpl_HCBpz9gZwC9Fapkz724hYkhAPwP1`, READY, assigned to
https://connectivity.oscarbahamonde.com. The new private dashboard displays pinned
Athena evidence as separate measured series and paginates within the same query.
The live Chrome check loaded 200 then 400 of 627 rows. A server-rendering cookie
forwarding issue found in the first publication was corrected in `04c3530` and
verified in the actual deployed session. [UI receipt](evidence/README.md).
Google's audience is still the authorized test audience; this does not certify
general-public Google access. Native registration still requires email confirmation;
delivery to a newly registered user's mailbox is not newly verified by this test.

The earlier retention follow-up and one-time maintenance receipt remain valid.
The guarded backend release is complete: AgentCore DEFAULT **10 READY** and all
five active tenant Lambdas use the version-pinned `8fff435d…625f` archive.
Identity hooks and legacy function code were not updated. The worker's original
IAM permissions were preserved with the reviewed boundary and three additional
baseline authorization pairs; the private HTTP MCP flag is enabled.
[Backend release receipt](evidence/README.md) and
[IAM readback receipt](evidence/README.md).

Typed reports, es/en, budgeted baseline reads and the read-only HTTP MCP adapter
are deployed. Two real historical Athena queries succeeded under engine3 and
published four dimension groups; their EMF availability metric was extracted by
CloudWatch. This verifies the read pipeline, not that every group has enough
history for an anomaly. [Baseline receipt](evidence/README.md).
The paid-model/authenticated MCP client flow still requires its postrelease canary. Internal MCP
consumption by the agent is a separate, default-off increment under review.
Cauce infrastructure/ingress is not activated; domain ownership verification and
real AWS collector integration remain pending. Nameslink requested owner MFA
before saving the first TXT; no domain proof has been synthesized.
[Full execution roadmap](ROADMAP.md).

## Historical Phase2 snapshots

The dated records below preserve their original observations; pending-Google and
disabled-retention statements are superseded by the updates above and the
[retention follow-up](PHASE_2_FOLLOWUP.md).

# Current deployment — Phase 2 private production

Verified 2026-11-16: https://connectivity.oscarbahamonde.com . [Phase2 current report](PHASE_2_HANDOFF.md) and [live-state evidence](evidence/README.md) supersede all historical deployment instructions below. Production Vercel `dpl_GoZpaXtSvAgUKHRG2gJyh2jC81be`; AgentCoreDEFAULT 9 READY requires signed tenant context. Private data routes reject anonymous access. New dispatcher enabled; legacy schedules off/collector 0; retention maintenance off pending specific approval.422/422 rows migrated, 0 missing. Google and actual email/HostedUI completion remain pending. Do not run legacy `make deploy` or historical enable-scheduler scripts after cutover.

## Historical Phase1 and earlier record

# Current deployment — Phase 1

Verified 2026-11-16: https://connectivity.oscarbahamonde.com . [Phase 1 report](PHASE_1.md) is authoritative for the current state; [receipts](evidence/README.md), [runbook](RUNBOOK.md) and [architecture](ARCHITECTURE.md) record exact resources, source hashes, rollback and costs.

The active deployment path is make ci → fresh pinned build → safe CDK deploy → live collection/AgentCore verification → versioned SSE-KMS source backup → schedule restore. The deployed dashboard uses /overview to pair the same query/window; redirects are measured separately, and the 500-row query cutoff has been removed. AgentCore DEFAULT6 is READY. New backup bucket and key are private retained resources. No resource was duplicated or replaced.

Vercel uses project root frontend, Node22 and install command npx --yes npm@11.20.0 ci (matching the tested local npm). Source files must retain the frontend/ path prefix when published through the connected deployment API. The successful production deployment is dpl_BegafhegfK1LN4ncjsFQDrviTQvE. Earlier failed frontend builds did not replace the previous live deployment.

## Historical pre-Phase-1 deployment record

Everything below is dated history. In particular version4, never-followed redirects, LIMIT500, separate evidence queries, v1 patch packaging and older test counts are superseded by Phase 1. Historical deploy scripts/JSON snapshots are reference material; use the current Makefile/runbook.

# Connectivity Copilot: verified AWS deployment

Verified on 2026-11-16. Public dashboard: https://connectivity.oscarbahamonde.com .
The domain and TLS were configured by the parallel domain task. The AWS API is
https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com .

## Implemented flow

EventBridge Scheduler -> Lambda HTTPS collector -> private S3 raw records ->
Athena MERGE into a real Iceberg table registered in Glue -> cached measurements
and deterministic diagnosis in S3 -> FastAPI Lambda/API Gateway -> Nuxt on Vercel.

A separate scheduled analysis calls AgentCore Runtime -> LangGraph -> read-only
Lambda evidence tool -> Athena -> Amazon Bedrock Nova Lite -> cached analysis.
The public UI reads that analysis; refresh does not invoke a model or a probe.

## Resources

- Account 414135856271, region us-east-1.
- Existing S3 bucket: connectivity-copilot-414135856271-us-east-1. Public access
  blocked at all four settings; default SSE-S3 encryption.
- Glue database connectivity_copilot; table measurements has table_type ICEBERG
  and versioned metadata under warehouse/measurements/metadata/.
- Athena workgroup connectivity-copilot, engine 3; enforced encrypted query
  results, 100,000,000-byte scan limit per query, CloudWatch metrics enabled.
- Existing Lambdas: connectivity-copilot-collector, connectivity-copilot-tool,
  connectivity-copilot-api. Collector reserved concurrency remains 1.
- Existing AgentCore runtime connectivity_copilot-335t2IFSMl, endpoint DEFAULT;
  version 4 verified READY. No duplicate endpoint was created.
- Scheduler group connectivity-copilot: connectivity-probes every 5 minutes;
  connectivity-analysis every 15 minutes. Both ENABLED.
- New scoped role connectivity-copilot-scheduler; collector added only the
  runtime invocation and SQS failure-delivery permissions it needs.
- Encrypted SQS queue connectivity-copilot-failures, retention 14 days, used for
  Scheduler delivery failures and asynchronous Lambda execution failures.
- CloudWatch alarms connectivity-copilot-collector-errors and
  connectivity-copilot-failure-queue. These currently have no notification
  destination; they are operational signals, not an outbound alerting service.
- Lambda logs retain 14 days. AgentCore DEFAULT logs retain 14 days and use
  dedicated KMS alias alias/connectivity-copilot-logs; key use by CloudWatch is
  restricted to this exact log group's encryption context.

## Measurement semantics

Only https://oscarbahamonde.com/ and https://voz.oscarbahamonde.com/ are allowlisted.
Each collection makes one bounded HTTPS GET per target from AWS us-east-1.
Public DNS answers are validated and a selected address is pinned. TLS certificate
verification remains enabled. No headers, cookies or response bodies are saved.

DNS, TCP and TLS are timed separately. total_ms excludes DNS; end_to_end_ms
includes it. post_tls_ttfb_ms measures completion of response headers, not the
first byte at wire level and not backend-only processing time.

HTTP 3xx is classified as redirect. Redirects are never followed. A 302 proves
only the first server returned a redirect; it does not prove destination or
application availability. Historical 3xx rows marked ok are counted as redirect
responses in current aggregate facts. No application outage or root cause is
asserted from these measurements alone.

## Evidence correctness and availability

The agent receives valid bounded JSON, retains query_id/generated_at, provides
counts of omitted rows and summaries of returned rows, and samples across groups.
The evidence tool caps its recent query at 500 rows; this is explicitly reported,
not represented as every observation in 24 hours. Numeric results come from
Athena. Freshness is recalculated by the API at serving time, so a collector that
stops cannot leave the cached diagnosis labelled fresh forever.

Probe jobs use id connectivity-probes:<aws.scheduler.scheduled-time>. Analysis
jobs use connectivity-analysis:<aws.scheduler.scheduled-time>. They DO NOT use
execution-id for batch identity: AWS documents it as unique per attempt. Raw
batches are immutable by stable identity; deterministic row IDs and Athena MERGE
avoid duplicated rows. Athena client request tokens also reuse the same MERGE.

Retries are limited to 2 with a 300-second event age. Failed analysis propagates
to the failure destination and retains the previous cached analysis, whose age
remains visible. Public API routes are read-only cached results, with throttling
2 requests/second and burst 10. Anonymous invocation of AgentCore returned 403;
its callable path uses AWS IAM. The public cached demo data is intentionally
visible. This does not constitute a multiuser authorization system.

## Verification

- Existing endpoint DEFAULT was inspected before any creation; it already existed.
- Real collector MERGE and read-query IDs were verified, as were Glue Iceberg
  metadata and live dashboard rendering/refresh.
- Replaying a real batch reused its batch ID and MERGE query ID, with four unique
  records remaining four at that point in the test.
- Automatic jobs subsequently generated 56 unique real records by 14:04 UTC,
  with 28 observations per target. This is a small continuous dataset, NOT Big Data.
- Agent analysis at 14:00 UTC cited query
  7853c338-3845-49b9-9ab6-072efc7dc0af and 54 samples, with latest evidence
  13:59:14 UTC. It preserved provenance and coverage.
- Failure queue had zero visible/in-flight messages at 14:07 UTC.
- 11 new local unittest checks pass: bounded evidence, missing provenance budgets,
  stale cached facts, stale underlying evidence and explicit 3xx semantics.
- Existing repository's full 28-test suite and frontend build were not rerun
  during this deployment continuation; no frontend code was changed.

## Cost estimate, not a bill or cap

At the configured cadence, expect 8,640 collection and 2,880 analysis invocations
per 30 days, plus read-tool/API requests, and 17,280 collected target observations.
Each collection runs a MERGE plus read; each analysis runs another evidence read:
20,160 Athena queries/month before retries and manual use. At Athena's minimum
10 MB per query, roughly 0.2 TB/month would be billed even for tiny result sets,
about US$1 using the US$5/TB on-demand reference. Growing snapshots/metadata and
larger scans can increase this. The 100 MB limit is per query, not a total budget.

Illustrative monthly AWS allowance for this small configuration: US$10-30,
including compute, AgentCore, Bedrock, S3/API/logs and a dedicated KMS key. This
is an estimate, not measured charges. Runtime session memory, model tokens,
traffic and retries must be monitored. KMS starts at US$1/key/month plus calls;
Athena, Lambda and AgentCore are usage-priced. Vercel/domain costs, tax and future
OpenSearch, additional regions or large historical loads are excluded.

Official pricing: https://aws.amazon.com/athena/pricing/ ,
https://aws.amazon.com/lambda/pricing/ ,
https://aws.amazon.com/bedrock/agentcore/pricing/ ,
https://aws.amazon.com/kms/pricing/ .

## Source packaging and rollback

deployment-artifacts.json records exact uploaded ZIP keys and SHA-256 hashes.
The Python update script patches the original private immutable v1 artifacts
downloaded from this project's S3 artifacts prefix; it is an operational update
script, not a complete fresh-account infrastructure deployment.

To stop recurring work, disable both named schedules in group connectivity-copilot
using scheduler update-schedule, preserving their full target configuration. To
roll back collector/API, use lambda update-function-code with the previous S3
artifact key. To roll back the agent, update the existing runtime to the previous
artifact, then verify DEFAULT's liveVersion and invoke it. Do not create another
runtime or endpoint as a rollback strategy.

No GitHub Actions were added. GitHub CLI credentials were invalid, the connector
could not be used in this task, and browser upload was blocked because the Chrome
extension lacks file-URL access. Updated source and this document were saved
locally and in the private deployment source bundle, then synchronized to GitHub
in the source-sync continuation below.

## Remaining scope

OpenSearch, MCP, Globalping/Atlas/RIS production collectors, multiple vantage
regions, browser journeys, real-user telemetry, voice-session telemetry and
large-volume backfills are not deployed by this continuation. There is no
automatic remediation, active pentest, proof of root cause or Big Data claim.

## Source synchronization review

Imported the partial Library bundle connectivity-copilot-deployed-source-2026-11-16.zip
(SHA-256 c074f25532c5446a3ec00d6bdcea7606fb8e58e00bcc07646b579eb5085420e8)
onto GitHub main c684cc70e132e588d0f9ddb7e4cee62128386f52. The 18 payload
files matched every size/hash in the supplied manifest, preserved as
docs/deployed-source-manifest.json. That manifest describes the input bundle;
this deployment document adds synchronization notes and therefore has a new hash.
All 17 deploy/ files remain byte-identical to the supplied bundle.

No files omitted by the partial bundle were deleted. The original local evidence
helper and tests are retained; the deployed agent instead uses deploy/evidence.py
with group-balanced samples and explicit redirect semantics. These are separate
implementations, not interchangeable packaging paths.

The original cloud test fixture now adds deploy/ to its import path to reproduce
the Lambda ZIP layout even when running only tests/. Full test suite: 39 passed;
original tests/ suite: 28 passed; preserved Nuxt production build: passed. No AWS
operations, probes, model calls or deploy scripts were executed during this sync.
Cloud verification statements above originate from the deployment bundle, not a
new live verification during source synchronization. No credential patterns or
GitHub Actions were found in the imported files.

Operational limitations retained from the source: configure_schedule.py creates
missing schedules but does not reconcile existing ones; enable_schedules.py is
not a complete configuration reconciler and can omit optional schedule settings
when enabling a disabled schedule. No automatic end date is configured. Alarm
actions are unset. deploy_update.py requires pre-existing v1 dependency ZIPs in
/tmp and does not rebuild dependencies from scratch. The JSON resource files are
point-in-time snapshots; DISABLED in schedule-resources.json precedes ENABLED in
enabled-schedules.json. Review live configuration before running these scripts.

## Phase 2 checkpoint (not complete)

An isolated Cognito/DynamoDB/SQS/KMS identity foundation and identity hooks have been deployed. The tenant API/workers/agent/UI and history migration/private cutover are not deployed. Production remains Phase1. AWS temporary CLI access expired before the first tenant-staging STS check; Google consent/client creation also remains pending. `docs/PHASE_2_HANDOFF.md` records exact evidence, code/deployment differences, costs and safe resumption. Do not infer multi-user production readiness from the presence of a Cognito pool or desired artifact IDs in configuration.
