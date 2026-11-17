# Connectivity Copilot execution roadmap

The owner requested completion of the full project, not only the pilot. Execute the approved specification in order and preserve a working private deployment between phases. No GitHub Actions or changes to the separate reverse-proxy repository. Account414135856271/us-east-1; verify before every release. Existing runtime, lake and user history must not be duplicated or replaced.

## Current evidence

- Phase0 audit and Phase1 are completed; historical reports are retained.
- Phase2 private API/UI, quotas, SSRF, tenant isolation, real Iceberg/Athena/signed-agent flow and422-row migration are deployed/tested. See `PHASE_2_HANDOFF.md` and the newer `PHASE_2_FOLLOWUP.md`.
- Google credential transfer and actual owner login/linking through the direct Google button are verified; the native sub and history were preserved. Audience remains the authorized test audience. New-user native email delivery is not newly verified. Private series UI is deployed and verified; newer backend increments await deployment.

## Hito A sequence

1. Finish Phase2 external authentication checks; keep the existing native private application available.
2. Phase2B: publish the actual versioned proxy-ingest contract/OpenAPI, separate namespace-scoped hashed machine tokens, bounded JSONL batches, partial errors, durable at-least-once delivery/deduplication, sensitive-data rejection and a separate tenant Iceberg table. Do not assert compatibility until the proxy's real JSON Schema and collector output have been tested. Coordinate only by contract; do not edit its repository.
3. Phase3: structured Pydantic reports, deterministic numeric verifier/rejection metric, language control, and security/claim evals including proxy prompt injection and unsupported causality. Deterministic evals belong in `make ci`; paid LLM judging is manual and capped.
4. Phase4 minimum: real sample-size-aware baselines, robust anomaly detection, percentiles/availability and a Lambda tool. Missing history means no baseline, not an invented anomaly.
5. Phase6 thin slice: verified-host Lighthouse findings with tenant-filtered OpenSearch; authenticated read-only MCP tools. A real ownership proof is required first. No active scan against an unverified or unowned target.
6. Phase7 thin slice: actual series, baseline/anomaly display, structured reports, evidence drilldown and a reproducible five-minute interview demo/replay mode.
7. Close Hito A with measured evidence, costs and a working application. Follow the specification's checkpoint before costly Hito B work unless the owner's newer instruction clearly resolves that specific checkpoint.

## Hito B

Public-source licensing/API verification and idempotent ingestion/DQ; >10M-row reproducible backfill; additional vantages/regions; complete OpenSearch/MCP/REST/SSE; complete UI/admin engineering metrics; operational alarms, budgets, edge controls, privacy/export, threat model and functioning guarded release/seed/demo/backup/destroy commands.

## Budgets and external prerequisites

Core target US$10–30/month is a planning target, not an AWS invoice cap. OpenSearch test maximum US$25 total; backfill maximum US$15 once. Configure 50/80/100% budget notifications and component kill switches before expensive tests; stop before exceeding these ceilings. Do not substitute generic unlimited-cost language for the explicit caps. Actual attribution is not yet verified. Alarm/support/abuse addresses beyond the explicitly provided administrator remain unspecified; do not invent them.

Remaining external inputs/actions include real host ownership proof, public Google audience if required, newly registered email delivery, and alarm/support destinations. The published Cauce schema and actual collector were tested locally with lost-ACK retry; its live AWS integration is still pending. Continue independent reversible work while waiting; never silently waive these requirements or label an integration verified from a synthetic fixture.
