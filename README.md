# Connectivity Copilot

A private AWS application that collects bounded HTTPS observations, stores tenant-scoped data in Iceberg and explains a shared Athena evidence window with LangGraph and Bedrock on AgentCore.

**Application:** https://connectivity.oscarbahamonde.com · **Current state:** [Verified canary and production release](docs/PRODUCTION_CANARY_UI_RELEASE.md) · **Evidence:** [private receipt policy](docs/evidence/README.md) · **Operations:** [runbook](docs/RUNBOOK.md).

```mermaid
flowchart LR
  C[Cognito confirmed-email login] --> B[Nuxt private BFF]
  B --> F[JWT-protected FastAPI Lambda]
  F --> D[DynamoDB users and hosts]
  E[EventBridge every 5 minutes] --> J[Dispatcher and SQS jobs]
  D --> J
  J --> L[Bounded passive HTTPS worker]
  L --> A[Athena MERGE and scoped SELECT]
  A <--> I[S3 Iceberg and Glue]
  A --> S[Immutable tenant evidence]
  S --> F
  J --> K[KMS-signed tenant context]
  K --> G[AgentCore LangGraph Bedrock]
  G --> T[Read-only tenant Lambda tool]
  T --> S
  G --> F
```

The current production landing and Cognito registration entrypoints are deployed.
Native email/password and Google redirect paths are verified; a fresh account's
email confirmation and complete Google exchange remain untested. Google keeps
its existing test-audience restriction. Tenant data routes require authentication.

A namespace-isolated synthetic proxy canary completed three Athena phases and
verified its exact evidence row. Its dedicated functions and schedules are now
inactive with independent restoration proof. The shared proxy ingress, consumer,
dispatcher and purge remain disabled: this is not continuous proxy activation.
See the release report for retained resources, costs and historical attempts.

First-hop HTTP 302 does not confirm its destination or an application journey. Unverified hosts receive one passive request; real ownership proof is required for bounded same-host redirects. Refresh reads cached data. No active scanning or automatic remediation is implemented. Current volume is small; OpenSearch and large historical backfill remain outside this release; the read-only MCP implementation is covered by its separate documentation.

## Local quality and safe releases

Python 3.12, Node 22+, npm 11.20.0 and uv. No GitHub Actions or GitHub connection is required.

```sh
make setup
make hooks
make ci
make frontend
# Requires a temporary session in the documented project account and a clean commit:
make backup
```

The historical `make deploy` path is guarded and refuses to run after tenant cutover. Staging commands also refuse active cutover. The one-time cutover script refuses an already activated migration. Future production changes require a reviewed diff that preserves private routes, data resources and source-artifact matching; do not run old scheduler-enabling scripts. The current report records exact resources, versions, rollback limits and pending approvals. Do not upload full local Git bundles without a reachable-history secret review. This publication uses a reviewed source snapshot based on the remote branch, excluding private receipts and local-only history. GitHub synchronization is manual.

The legacy offline Python CLI can ingest labeled synthetic fixtures and export Parquet:

```sh
.venv/bin/python -m copilot.cli replay fixtures/replay.json
.venv/bin/python -m copilot.cli export data/measurements.parquet
```

The old SQLite REST interface does not implement the cloud `/overview` contract used by this frontend. No live AWS/model calls are made by those CLI replay commands. Private measurements and credentials must remain untracked.

[Architecture](docs/ARCHITECTURE.md) · [Audit](docs/AUDIT.md) · [Decisions and limitations](docs/DECISIONS.md) · [Verified receipts](docs/evidence/README.md).
