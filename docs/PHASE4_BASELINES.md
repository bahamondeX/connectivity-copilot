# Phase 4: bounded baseline foundation

Implemented locally only. No deployment, cloud query, target probe, new AWS resource,
proxy-repository modification or additional cloud cost was performed for this increment.
There is no claim that sufficient real history currently exists.

## Algorithm and applicability

`copilot.baselines.baseline_snapshot` is a pure deterministic helper. Historical
`[window_start, split_at)` and current `[split_at, window_end)` windows are disjoint,
UTC and at most seven days in total. Each metric needs at least 20 non-null historical
samples spanning 24 hours and five current non-null samples. The latest current observation must be within 900 seconds
of the requested window end; stale windows report `stale_current` without a score. Otherwise the result
explicitly reports `insufficient_history` or `insufficient_current`. No historical
values are reconstructed. Null and measured zero remain different.

Probe groups use user/host/target/vantage/mode/measurement_kind. Unknown or missing
measurement kinds are rejected; historical callers must supply an explicitly validated
legacy label themselves. First-hop and follow-redirect measurements, replay/live
and different observation points never combine. Cauce groups use
user/namespace/host/route/protocol/upstream, and only client-reported duration and
observed headers timers are considered. The vendored Cauce canonical schema in the
separate Connectivity ingestion worktree was read; Cauce source was not modified.
`headers_state=unknown/not_applicable` does not become zero. Headers and duration
are never mapped to probe transfer/end-to-end metrics or backend-only execution.

Median, exact linearly interpolated p95 (Hyndman/Fan type 7), unscaled MAD and metric
coverage are emitted with sample counts and first/last timestamps. An upward current
median shift greater than 3.5 times `1.4826 * historical MAD` is labeled `elevated`.
This is a descriptive heuristic, **not a calibrated probability, hypothesis test,
confidence interval, seasonality model or root-cause inference**. A flat MAD produces
`zero_dispersion` and no score. Robustness to outliers does not remove selection,
autocorrelation or missingness bias. An unchanged median can conceal tail regressions;
p95 is descriptive and is not currently assigned its own anomaly score.

HTTP 200–399 response counts and separate redirect counts are emitted rather than
calling redirects application availability. There is no final-destination or business
success claim. Optional expected sample counts require a trusted server-owned probe
cadence; they do not describe total Cauce request coverage. Metric coverage means
non-null measurements divided by rows received, not completeness of scheduled runs.
No availability SLO or statistically calibrated confidence estimate is claimed.

## Read-only Lambda/tool integration contract

`copilot.baseline_queries.historical_query` builds fixed-table, principal/host-scoped
SQL and optional canonical namespace UUID. Maximum seven-day window, 10,000 rows
plus one overflow sentinel; malformed identifiers fail closed. `read_baseline` is a
dependency-injected Lambda/tool integration helper, not a deployed handler or route.
It authorizes before and after reads, rejects overflow and foreign host/namespace
rows, then validates tenant/scope, timestamps, metric values and unique evidence IDs.
The same snapshot input is safe for concurrent calls without shared mutable state.

The caller must supply trusted `authorize(principal, host_id, namespace_id)` enforcing
current host/namespace ownership, account enabled state and deletion fences;
`reader(sql, max_rows)` must bound Athena pagination and return query ID, actual query
statistics and rows. Workgroup scan-byte and query-budget guards are mandatory:
`LIMIT` bounds returned rows, **not billed bytes scanned**. Existing production reader
and authorization must be adapted and verified before wiring this helper into
`deploy/tenant_workers.py`. No new IAM privileges are required by the pure helper;
a cloud tool must reuse narrowly scoped tenant measurement reads and its existing
workgroup/results permissions, not table mutation or broad S3 access.

Recommended report integration key is `diagnosis.baselines` (or a separately
versioned authenticated endpoint); root owns final wiring. Output schema:

```text
schema_version: baseline-1
user_id, source, window_start, split_at, window_end, policy, limitations
groups[]:
  dimensions: strict source-specific group dimensions
  metrics.<metric>:
    historical/current:
      rows, samples, missing_samples, coverage_fraction
      median_ms, p95_ms, mad_ms, first_observed_at, last_observed_at
    historical_span_seconds, current_latest_age_seconds
    baseline_status: ready | insufficient_history
    anomaly_status: insufficient_history | insufficient_current | stale_current | zero_dispersion |
                    elevated | within_threshold
    robust_median_shift: number | null
    confidence: descriptive_only_no_probability
    threshold: 3.5
  response_summary: probe only, response/redirect/expected sample counts
query_id, query_statistics, truncated_possible: emitted by read_baseline
```

This schema intentionally has no free-text anomaly evidence supplied by a client.
Structured agent numeric verification must explicitly add baseline metrics to its
allowlist before making numeric baseline claims; current Phase 3 verifier does not
consume them. Never send another user's rows to a model. Evidence should retain the
source query ID and windows. UI must show empty groups or insufficient history honestly.

## Local evidence and remaining work

25 focused tests exercise robust outliers, threshold/sample/span boundaries, zero
versus null, exact p95, group isolation including first-hop/follow-redirect, poisoned
numbers, tenant contamination, duplicate identities, clock/window/overflow rejection,
redirect semantics, Cauce unknown phase state, bounded SQL, reauthorization and
20 concurrent deterministic computations. These are synthetic local fixtures; they
do not demonstrate real production history or collector interoperability.

Remaining: root-reviewed worker/API integration, packaged build allowlist, authenticated
read-only cloud verification, bounded Athena cost evidence, IAM policy review, real
history availability and tenant-authenticated UI display. No Phase 4 cloud completion
or production anomaly detection is claimed.

Validation on this branch: `make ci` passed Ruff checks/format, mypy (54 source
files), 212 Python tests (25 focused baseline tests), and three existing frontend
security tests. Python/frontend dependencies were reused through local symlinks;
no dependencies were installed or changed. This is branch-local validation, not a
production health result.

## Worker integration increment (local, not deployed)

`TenantJobs.snapshot` now calls the bounded reader and publishes the exact same
`diagnosis.baselines` in the tenant evidence snapshot, diagnosis cache and overview.
A fixed five-minute boundary closes each seven-day source window, with the latest
hour as current and the preceding six days/23 hours as history. Thus simultaneous
refreshes use identical SQL and Athena client request tokens per user/host/window.
The latest just-collected observation may fall after that closed boundary; it is
included in the ordinary diagnosis window and the following baseline slot.

At most three host reads run per refresh, with a shared 60-second polling/read
budget, at most 15 query polls per host, at most 12 result pages of 1,000 entries
and a 10,001-row overflow sentinel. Existing SDK retry/network timeouts and the
Lambda hard timeout also bound execution; the 60-second deadline is checked
between SDK calls and is not a network interruption mechanism. No unbounded
pagination, arbitrary SQL, tenant selector or caller-controlled source table is
accepted. Host enabled/configuration and account state are checked before and
after each read and again before publication. Cross-tenant/host evidence,
duplicate identities, malformed rows, unsupported kinds and overflow abort
publication rather than producing a partial statistical conclusion.

Before each read, `Analytics.verify_scan_guard()` verifies that the existing
`connectivity-copilot` Athena workgroup is ENABLED, enforces its configuration,
and has a positive scan cutoff no larger than **100,000,000 bytes**. No workgroup
setting is changed. Actual `DataScannedInBytes` is retained with each query ID;
excessive scans trigger cancellation/rejection, and successful historical reads
without actual scan statistics are rejected. The general reader now preserves
integer status/schema/count fields, validates duplicate result columns/shape,
and applies explicit row/page/poll/deadline bounds.

`TenantStore.reserve_baseline` atomically reserves 500 microUSD from the existing
user/global daily counters per stable server query digest and records a two-day
TTL reservation. This is a conservative guard allocation for the existing scan
cap, not a measured invoice or a new spending entitlement. The reservation
transaction checks enabled account and enabled/unremoved host/configuration.
Identical concurrent/retried occurrences reuse the same reservation and Athena
client token; a different occurrence produces a distinct digest/reservation.
An Athena failure may consume the reservation without a successful comparison;
there is no automatic refund or unbudgeted retry. The ordinary collection and
analysis caps remain in effect.

Combined snapshots add `status: ready | partial_unavailable`, `query_ids`,
`query_statistics: [{query_id, statistics}]`, and
`host_statuses: [{host_id, status, query_id?}]`. Per-host states are `ready`,
`paused`, `refresh_limit`, `quota_blocked`, or `query_unavailable`. SDK/query or
cost-guard failures remain explicitly visible while ordinary collection and
diagnosis can continue. No SDK exception text, SQL or credentials are sent to
UI. An empty **successfully read** group means insufficient history; an unavailable
query is not evidence of insufficient history. Frontend must render the distinction.
A sole query additionally populates `query_id` for the existing baseline component;
multiple-host lineage remains in `query_ids` and `host_statuses`.

Deployment needs a root-reviewed IAM addition: `athena:GetWorkGroup` on the
existing named workgroup and `dynamodb:ConditionCheckItem` on only the existing
users/hosts tables for the reservation fences, if not already granted. No IaC,
policy, agent-runtime or frontend file was changed by this increment. Without
the permissions/valid guard the optional baseline tool reports unavailable;
it does not issue an unguarded historical query. The build already copies all
`copilot` modules and `tenant_workers.py`; no build allowlist change is needed.

Local integration verification: `make ci` passed Ruff/format, mypy (66 source
files), **394 Python tests, seven intentional external/lab skips**, and four
existing frontend security tests. Fifteen new fake-Athena/Moto-DynamoDB tests
exercise SDK pagination/numeric decoding, tenant/host SQL filters, actual scan
lineage, same/different occurrence identities, budget caps and interleaved
conditional reservation retry, missing/weak/denied workgroup guards, foreign
rows, deletion during query, scan cancellation, bounded polling/rows, and identical
baseline publication in evidence/diagnosis/overview. External skipped tests are
not real AWS/collector proof. A third-party AgentCore Pydantic deprecation warning
remains. No AWS query/mutation, target probe, deployment or dependency installation
was executed; live IAM, real history and real AWS idempotency remain to be verified
by the authorized deployment workflow.
