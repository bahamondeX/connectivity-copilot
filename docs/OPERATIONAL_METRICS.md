# Operational EMF metrics: local instrumentation

`copilot.operational_metrics` builds closed JSON Embedded Metric Format events.
The approved namespace is `ConnectivityCopilot`; the sole dimension is
`Component`, with only server-owned values `ReportVerifier` or `BaselineAnalysis`.
There are no user/host/namespace/query IDs, questions, model content, errors,
URLs, tokens, request IDs, free-text properties or arbitrary dimension inputs.
Builders are pure and do not print. Importing/reloading libraries emits nothing;
explicit emitters write one compact JSON line only at runtime decision boundaries.
No new AWS SDK calls, dependencies, permissions, alarms, resources or Lambda
functions were introduced. Five fixed custom metric series can incur CloudWatch
metric/log charges when deployed; this instrumentation is not a zero-cost claim.

## Decision and numeric meanings

`deploy/agent_runtime.verify` emits after a completed verification and deterministic
render, once on its own code path:

| Component | Metric | Unit | Value |
| --- | --- | --- | --- |
| ReportVerifier | RejectedModelReports | Count | 0 for verified model draft, 1 for rejected draft with deterministic fallback |
| ReportVerifier | VerifiedReports | Count | 1 for verified draft, 0 for rejected/fallback draft |
| BaselineAnalysis | BaselineUnavailable | Count | 0 for successful host comparison/read (including honestly insufficient history), 1 for unavailable comparison |
| BaselineAnalysis | BaselineQueryLatencyMs | Milliseconds | Measured Athena read interval, including query polling/result decoding, when a read was started |
| BaselineAnalysis | BaselineQueryScanBytes | Bytes | Actual `DataScannedInBytes` returned by a completed historical read, when known |

Report counters describe completed verifier decisions; retrieval/model failures or
invalid source provenance that prevent a verifier decision are not silently counted
as model rejections or verified reports. `copilot.agent_reports` remains pure:
local evaluators/shared library calls cannot double-count production decisions.
One completed decision emits both binary counters, whose sum is one in that event.
A verified draft means exact typed-claim/snapshot matching, not causal correctness,
statistical significance, or ultimate delivery of the HTTP response.

The baseline worker emits once per active host decision, including unavailable
query/guard/quota/refresh-limit results and security rejection before propagation.
Intentionally paused hosts do not emit attempted-comparison metrics. A query that
never starts has no query duration or scan-byte metric; unknown values are omitted,
not converted to zero. A measured zero remains zero. Insufficient history after a
successful read is an available calculation with its explicit baseline data status;
it is not a query failure. Query latency excludes preceding ownership/cost-guard
checks and budget reservation. Scan values are observed per read attempt; repeated
reads of an idempotently reused Athena query can repeat the same statistic. **Their
sum is not a deduplicated query count or AWS invoice.** No query IDs are logged to
try to deduplicate it.

## AWS format and delivery limits

The implementation follows the official [EMF specification](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html):
metrics/dimension values are top-level members, `_aws.Timestamp` uses current Unix
milliseconds, one metric directive selects `[["Component"]]`, numeric values are
finite and validated, and storage resolution is explicitly 60 seconds. EMF JSON
is emitted without a logging prefix; Lambda/AgentCore existing log delivery must
retain the JSON message for extraction. No custom high-resolution series or
high-cardinality identifiers are introduced. AWS documents at-least-once metric
extraction and possible duplicate metric values: one local emitter call does not
promise exactly-once metrics after runtime retries or log delivery. Timestamp
clock correctness, CloudWatch extraction, log delivery and the deployment itself
still require real-environment verification.

[Official client-library guidance](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Libraries.html)
is also reviewed. This small closed helper uses the existing stdout/log transport
and introduces no library agent, application logger reconfiguration or new IAM
permission. Monitoring should check `AWS/Logs` EMF parsing/validation errors before
relying on extracted values. This increment creates no alarms or dashboards.

## Local evidence and remaining check

Focused tests validate privacy/closed root keys and dimensions, exact 0/1 counts,
finite numeric constraints, omission versus zero, no import/library side effects,
actual verifier accepted/rejected paths and baseline success/guard-failure/security
rejection/query-timeout paths using fake Athena and Moto DynamoDB. The tests do
not call AWS, emit production logs, or prove metric extraction. Pending: deploy
through the authorized release, verify one accepted and rejected report plus
baseline event in existing logs, confirm extracted metric dimensions/values, and
record costs. Never paste raw evidence or credentials into an operational metric.

Validation: full `make ci` passed Ruff/format, mypy (70 source files), 432 Python
tests with eight external/lab skips, and 14 frontend tests. After adding the
query-timeout telemetry case, the focused operational suite passed all 27 tests.
The existing third-party AgentCore/Pydantic deprecation warning persists. No
production EMF extraction, new metric charges or alarm delivery is claimed tested.
