PYTHON ?= .venv/bin/python
TOOLS = $(dir $(PYTHON))
export PATH := $(dir $(PYTHON)):$(PATH)
export PYTHONPATH := .:deploy
export AWS_DEFAULT_REGION := us-east-1
export AWS_EC2_METADATA_DISABLED := true
export JSII_RUNTIME_PACKAGE_CACHE := disabled
.PHONY: setup ci hooks build deploy backup synth frontend
setup:
	uv venv --python 3.12 .venv
	uv pip sync --python $(PYTHON) requirements-dev.lock
	npm ci --prefix infra --ignore-scripts
	npx --yes npm@11.20.0 ci --prefix frontend
hooks:
	$(TOOLS)pre-commit install --hook-type pre-push
ci:
	$(TOOLS)ruff check copilot deploy scripts infra tests
	$(TOOLS)ruff format --check copilot deploy scripts infra tests
	$(TOOLS)mypy
	$(PYTHON) -m pytest -q -p no:cacheprovider
	node --test frontend/tests/*.test.mjs
build:
	$(PYTHON) scripts/build.py
synth:
	$(PYTHON) infra/app.py
frontend:
	npx --yes npm@11.20.0 ci --prefix frontend
	npm run build --prefix frontend
deploy: ci
	$(PYTHON) scripts/deploy.py
backup:
	$(PYTHON) scripts/backup.py

# Requires a freshly built artifact pinned in infra/auth-config.json and a clean tree.
# Deliberately stages Identity/Tenants only; no history migration or live cutover.
deploy-phase2-staged: ci
	$(PYTHON) scripts/stage_tenants.py
