> Deployment update: see [live AWS evidence and remaining blockers](docs/DEPLOYMENT.md). Earlier local-first instructions below remain useful for development.

# Connectivity Copilot

A local, verifiable first slice of application connectivity investigation. **Not a deployed
cloud platform and not a production scanner.** No GitHub Actions.

## Quick start (Python 3.11+, Node 22+, curl)

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install -e . --no-deps
.venv/bin/python -m copilot.cli replay fixtures/replay.json
.venv/bin/python -m copilot.cli export data/measurements.parquet
.venv/bin/uvicorn copilot.api:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```sh
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open http://localhost:3000. API docs: http://127.0.0.1:8000/docs.
`NUXT_PUBLIC_API_BASE` can override the frontend API address.
The supplied fixture is **synthetic replay**, not an actual outage. It has historical timestamps
and is deliberately shown as stale. Empty or unreachable API never silently falls back to fake data.

## Collect from an authorized target
Copy `config.example.json` outside version control, enter an authorization reference and exact
HTTPS URL(s). Then run (this makes a real GET):

```sh
.venv/bin/python -m copilot.cli probe https://YOUR-APP.example/ --config /path/to/approved.json
```

No query strings, credentials, private addresses, redirects or non-443 ports. One request per
command. No port discovery. Never assume adding a URL itself grants permission. Do not commit
private measurements or authorization documents. `data/` is ignored.

## Check
```sh
.venv/bin/pytest -q
cd frontend
npm run build
```

See [status](docs/STATUS.md), [architecture](docs/ARCHITECTURE.md) and [validation](docs/VALIDATION.md).
Cloud query/storage contracts use injected clients and are unit-tested; they do not create SDK
clients or invoke AWS by default. The deployment foundation and Iceberg SQL are explicitly unexecuted.
No AWS/Bedrock calls are made by the local demo.
