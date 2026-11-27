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

[Architecture](ARCHITECTURE.md) · [Audit](AUDIT.md) · [Decisions and limitations](DECISIONS.md) · [Verified receipts](evidence/README.md).
