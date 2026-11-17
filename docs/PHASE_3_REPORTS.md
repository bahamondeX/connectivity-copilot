# Phase3: local typed and verified reports

Status: implemented and tested locally on branch `phase3-reports` from `58d71a1`. No AWS, DNS, IAM, retention, production or Cauce resources were changed. No model was invoked. Integration and deployment require root review and real private runtime verification.

## Behavior and security boundary

The existing LangGraph flow is now `retrieve → explain → verify`. The server retrieves the authorized pinned Athena snapshot first. Signed tenant service verification and model-quota claiming remain in place; the tenant tool response must also match the requested query ID before the model runs. There are no new tools, AWS permissions, dependencies or external actions.

`copilot/agent_reports.py` defines strict Pydantic draft, observation and report schemas. The model selects aggregate claims using a zero-based fact index, one allowed numeric metric, an exact value and the snapshot query ID. The deterministic verifier rejects numeric mismatches, nonexistent facts, foreign queries, duplicate claims, invented metrics, non-finite values, booleans, missing claims when aggregate evidence exists, arbitrary prose and extra fields. Evidence identifiers, labels, measurement kind, times, coverage and confidence come exclusively from the server-owned snapshot. The model cannot provide or override those fields.

Published `answer` is rendered deterministically; arbitrary model prose is never displayed. The model can select only three prewritten cautious investigation suggestions. These appear separately under `report.hypotheses` and explicitly state that a contribution is unproven. Observed confidence means exact matching to the snapshot, not statistical confidence, causality, or full application availability. First-hop redirects never establish the final destination. Missing median values remain missing. Untrusted source text cannot create new schema fields or invoke tools. Existing target and vantage labels remain data and must be displayed as escaped text by consumers.

The API response retains the existing `answer`, evidence query and window fields and adds `report` with schema version1, language, verified observations, hypotheses, limitations, coverage and verification. The runtime accepts `language: es|en` (default `es`); frontend/BFF language forwarding is a separate integration step. Machine metric identifiers remain stable across languages.

On any invalid model draft, the entire draft is discarded. A fallback publishes at most120 canonical aggregate observations from the same authorized snapshot and no model-selected hypotheses. Coverage records eligible and published counts so omitted observations are explicit. No alternate query or retry is performed. A model transport/permission failure still fails the request as before. Snapshots without eligible aggregate facts produce an insufficient-evidence report and no invented numbers.

`report.verification.rejected_model_reports` is a deterministic per-response counter (0or1), with status `verified` or `fallback`. It is available for later metrics aggregation. This change does not deploy a CloudWatch metric or alarm, and does not claim measured model rejection rates.

## Local verification

- `ruff check` and format checks across Python sources/tests; full `mypy`.
- Full offline Python suite:209 tests passed, including22 new report/runtime tests.
- Frontend security suite:3 tests passed using existing main-worktree dependencies; no dependency changes.
- New evals cover hallucinated values, foreign query/fact/evidence, missing observations, invented metrics, unsupported BGP causality, injection, timestamp spoofing, duplicate claims, booleans, NaN, raw prose, missing provenance, incomplete/empty evidence, bounded fallback, es/en, foreign tenant tool response rejection, signed-context requirement, the actual mocked Bedrock explain/verify path and the complete runtime graph/response contract, and preservation of signed-context verification/model quota claiming through that graph.
- Tests use mocked clients and mocked model outputs only. They are collected by the existing `make ci` pytest command. No paid judge, active probe, scan, deployment or external model call occurred. One existing AgentCore SDK Pydantic deprecation warning is emitted during import.

## Remaining verification and next step

Root should review/cherry-pick the commit, integrate UI/BFF language/report rendering, build the existing ARM64 artifact with the pinned dependencies, preserve a rollback artifact, and test the private signed-tenant path with a bounded paid invocation under existing approvals. Verify UI → API → pinned evidence → agent report with matching query IDs and an actual report/fallback payload. Record actual Bedrock cost and rejection status. Until then this document establishes local behavior only.

The report currently consumes connectivity snapshot `facts`; Cauce event aggregates must first be explicitly mapped to an approved server-computed metric schema. The untrusted-text eval tests the common evidence boundary, not compatibility with a live Cauce collector. No live Cauce integration or prompt-injection success rate is claimed. Paid LLM judging remains manual/capped; no additional HitoB expense is authorized by this local change.
