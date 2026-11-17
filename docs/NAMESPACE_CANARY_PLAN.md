# Namespace-isolated canary proposal, local preparation only

No production activation, cloud write, query, invocation, route or configuration
change occurred in this task. The deployed recovery remains inactive. This branch
does not modify its source-pinned checkout or its completed deployment receipt.

## Exact proposed real trial

One newly designated **synthetic namespace owned by Oscar**, one already verified
owned host, one persisted server-generated job, one synthetic event (<=4096 encoded
bytes). No real traffic capture, third-party probes, user payloads, secrets or personal
measurements. Do not enable public ingress, SQS mapping, dispatcher, purge or either
schedule. The ordinary dispatcher/purge enumerate pending namespaces and are not
appropriate canary entry points.

Use a **dedicated canary execution path**, not unrestricted activation of the current
consumer. Its deployment must hard-pin namespace/user/host/job and exact SQL hashes,
reject every other identity/job/SQL/token, have concurrency 1, a <=120s timeout, no
route/event source, and a verified independent expiry/watchdog. Existing four proxy
functions stay at concurrency 0. A separate reviewed artifact/function/least-privilege
role or equivalent isolated executor is still to be implemented and approved; the
current deployed consumer does not enforce this contract. Do not reuse broad local
operator credentials as the isolation boundary.

One invocation, no automatic retries. Up to three exact queries: conflict check,
insert-only merge, evidence read. Each query remains in the enforced Athena engine3
workgroup with <=100MB scan cutoff. Maximum nine status reads, two bounded result
reads, and three no-retry decisions. A separate restoration allowance permits at most
three StopQueryExecution calls plus three terminal-state reads. No query DELETE,
DROP, purge, namespace enumeration, arbitrary SQL or model invocation.

Direct DynamoDB/S3/SDK calls also require a durable pre-call counter and no automatic
SDK retries in the future live adapter. The local contract currently bounds consumer
analytics calls, one normalized row, result bytes and four immutable evidence writes;
it does **not** meter every underlying DDB/S3 request or provider-side retries.

## Local implementation and evidence

`scripts/namespace_canary_contract.py` exercises the actual ProxyConsumer with the
existing local DynamoDB/S3 test doubles and fake Athena. Mapping/job are checked
before acquisition and on worker context; rows are hash-pinned; writes are restricted
to that namespace/job's evidence prefix. Each query must equal a generated closed SQL
plan and attempt-zero token; a phase cannot be started twice. A callback journals
counts/IDs before analytics calls. SQL text and credentials are not put in that journal.

Tests cover the real three-phase consumer path, foreign namespace/job/path rejection,
SQL/token/retry rejection, bounded status/result handling, timeout before query start,
lost start acknowledgement, pending-query cancellation, failed control readback, and
cancellation despite journal failure. This is **not AWS IAM/tenant isolation or Athena
engine3 proof**. No live adapter is present and no executable CLI activates anything.

## Cost assumptions, not a guaranteed invoice cap

- Three Athena queries at 100MB each: nominal scan component <=US$0.0015 at $5/TB.
- One 512MB Lambda, <=120s: roughly US$0.001 compute plus request charge at
  $0.0000166667/GB-second, before free tier/discounts; initialization may add billing.
- <=10MB log ingestion: roughly US$0.005 at $0.50/GB, plus storage.
- Small bounded DDB/S3/control calls and metadata storage must be counted by the
  future adapter. Existing shared service charges are not attributable to this run.

The existing consumer reserves 5000 microUSD per query in its own application budget,
so three starts reserve US$0.015. This is a software reservation, not measured AWS
spend or an account-level stop.

Expected incremental trial cost is cents, not dollars. Propose an **authorization
ceiling of US$0.25 for one trial**, but do not claim a hard provider billing stop.
Operational limits and pre-reserved worst-case costs must be implemented before
proceeding; billing alerts have latency and cannot enforce a precise real-time cap.
Any additional runs, models, AgentCore calls, OpenSearch, backfill or production
traffic are excluded. Sources: [Lambda](https://aws.amazon.com/lambda/pricing/),
[Athena](https://aws.amazon.com/athena/pricing/),
[CloudWatch](https://aws.amazon.com/cloudwatch/pricing/).

## Restoration, failure and residual data

First stop admission for that dedicated canary and namespace only, restore its
concurrency to 0 and verify. Then stop each known outstanding query and read its
terminal status. Quiesce failure must not skip cancellation attempts. A lost query
start response is **unresolved**, not safely restored: retain exact token and reconcile
via an independently reviewed path; no blind replay. Deadline checks prevent new
calls but cannot interrupt a hung request. Process death/SIGKILL requires the independent
server-side watchdog; Python finally is insufficient. Concurrency 0 does not cancel
already-running Lambda work or Athena queries.

Never report completion unless the namespace is quiescent, all issued queries are
terminal, no pending canary job can dispatch, and unrelated state remains unchanged.
Leave the synthetic row, manifests, query results and evidence in their private
prefixes with a receipt. No automatic destructive cleanup or global purge is included.
Later deletion requires a separate scoped review/authorization; normal existing
retention behavior must be considered before choosing the synthetic fixture.

## Authorization and engineering gates still required

1. Select/verify the owner and fresh synthetic namespace/host/job; capture their exact
   non-secret identifiers and unchanged baseline. No wildcard namespace permission.
2. Implement and test the dedicated live adapter, least-privilege execution identity,
   durable counters, enforced per-query scan cap, external watchdog, crash/unknown-ACK
   reconciliation and complete restoration readback. Test denial of a second namespace.
3. Review the actual new artifact/change set and cost model. Only then ask for the
   concrete one-time test: provision/temporarily run that dedicated path, write one
   synthetic event, run up to three bounded queries, ceiling US$0.25, restore inert
   controls and retain evidence. Explicitly state no public traffic, no global
   schedulers/purge, no OpenSearch/HitoB, no automatic deletion.
4. Existing approval covered infrastructure only. It does **not** approve this real
   trial or activation. Obtain the new approval and recheck scope immediately before
   acting. A successful trial would still not authorize ongoing collection/production.

## Subsequent candidate durable adapter/watchdog implementation

`copilot/canary_control.py` now implements a candidate injectable live adapter and
watchdog core. No clients are constructed, no environment variables consumed, and
no handler/function/schedule is deployed by importing it. All validation so far is
local with fake AWS services. The previous contract rehearsal remains separate.

A `Pin` fixes run/user/namespace/host/job, the full mapping, one-row hash, expiry,
dedicated UUID-suffixed function name and code hash. `DynamoJournal` uses consistent
reads and revision-conditional PutItem on `CANARY_RUN#<uuid>/META`; initial creation
is conditional on absence. Lost CAS acknowledgements abort before the next external
action. Exactly one ARMED→RUNNING claim is allowed; replay after process restart
cannot reset counters or approve another SQL token. Records are private synthetic
control data, including exact approved SQL, not application logs. IAM must restrict
journal writes to this run and deny external users access to it.

Durable limits: three unique start intents, nine workload status calls, two result
calls, four evidence writes, 60 source DynamoDB calls and 10 source S3 calls. SDK
retries must be disabled. Source SDK before-call hooks charge the durable ledger
using a distinct unhooked journal client, then are removed on exit. The journal's
own get/conditional-put requests are additional bounded overhead, not included in
the 60 source calls. Source calls already in flight cannot be undone by a deadline.

The watchdog claims its own fenced generation/60s lease (maximum two attempts),
stops admission only to the marked synthetic namespace and its dedicated canary
function, and uses separate durable restoration counters. It checks exact synthetic
marker/mapping, function code/role/environment pin, 512MB memory and <=120s timeout
before setting namespace enabled=false and concurrency=0. It never changes the four
existing inactive proxy functions, their routes, mapping or schedules.

For an unknown StartQueryExecution ACK, it may submit **the exact persisted SQL and
same token once** to recover the query ID, then stop it. This is not a fourth unique
query, but if the original request never arrived, reconciliation can initiate that
previously reserved query before cancellation. The authorization must explicitly
include this possibility. Changed SQL/token is rejected. AWS documents idempotency:
[StartQueryExecution](https://docs.aws.amazon.com/athena/latest/APIReference/API_StartQueryExecution.html).
Each submit/reconciliation rechecks enforced Athena engine3 and <=100MB cutoff.

Restoration has <=3 reconciliation starts, <=3 stops and <=9 status reads total.
A known stop is not blindly repeated. A lost stop/second lost reconciliation ACK
may remain UNRESOLVED; no success is inferred. If the watchdog itself dies, another
attempt may take over only after its lease expires; stale generations cannot spend
restoration counters or finalize. Verification must wait until both admission expiry
and the latest claimed function start+120s have elapsed, plus 30s grace. This handles
late invocation: concurrency0 alone cannot kill running Lambda work.

Proposed independent schedule: first watchdog at admission expiry+30s, one final
attempt at expiry+150s, zero service-level retries and no recurring poller. These
schedules are **not created**. If the first restores safely, a second invocation
must be suppressed by the future orchestration layer; RESTORED cannot be reclaimed.
Unresolved states require an independent notification path, not an infinite retry.
No namespace deletion, query DELETE, object purge or credential rotation is included.

### Remaining gates before deployment or real test

- Package dedicated consumer/watchdog entry points from the reviewed commit with
  exact environment pins, fresh isolated source clients, explicit account/region
  verification, bounded SDK connect/read timeouts and no retries. Candidate module
  checks are not a substitute for deployment identity/endpoint validation.
- Produce/review least-privilege IAM and separate watchdog authority: exact synthetic
  DDB keys, journal key and S3 prefixes; the designated function's concurrency only;
  approved Athena workgroup/query controls. Shared Athena IAM is not row-level tenant
  isolation; closed SQL/data guards still need a real second-namespace denial test.
- Prepare/review the new artifact and inert infrastructure plan, then arm the durable
  record and independently verified one-shot watchdog/notification delivery before
  allowing the single canary invocation. No global source functions may be enabled.
- Live SDK event-hook behavior, conditional-write race behavior, scheduling/expiry,
  IAM/SCP effective permissions, result bytes and crash/readback scenarios still
  need verification in the real controlled environment. Unit fakes do not prove them.

Cost authorization proposal remains **one trial up to US$0.25**, not ongoing traffic.
The watchdog adds up to two 512MB/<=30s invocations (nominal compute ~US$0.0005 total),
conditional-journal reads/writes, at most three idempotent reconciliation submits,
and one-shot schedule delivery/control calls. Unique query count remains three;
scan component nominally <=US$0.0015. Journal payloads are capped at 200KB, so their
DDB capacity cost must account for payload size, not just API call count. Total
expected incremental cost remains cents under these assumptions, but a billing stop
at exactly US$0.25 is not guaranteed. No paid model, OpenSearch, backfill or Hito B.

Ask for approval only after final artifact/IAM/schedule review: one dedicated
namespace-pinned consumer and watchdog setup, one synthetic event, up to three unique
bounded queries plus exact-token reconciliation, one controlled invocation, up to
two watchdog invocations, restore inactive controls and retain synthetic evidence,
US$0.25 ceiling. Existing infrastructure approval is not this approval.

Admission-stop detail: the candidate watchdog independently attempts all three
verified scoped operations even if one fails: canary function concurrency0, synthetic
namespace disabled, and removal of only that job's dispatch_state/next_poll_epoch
with a canary_quiesced marker. It preserves the job result/status and all evidence.
Readback requires the job no longer be dispatchable. The worker itself also checks
the exact enabled synthetic namespace/run marker before running the consumer; a pin
alone cannot authorize an ordinary production namespace.

## Entrypoints and offline package review (2026-11-17)

Candidate `deploy/canary_runtime.py` now supplies separate consumer/watchdog
handlers with no import-time clients, no arming, no upload and no invocation CLI.
Environment pin and unqualified Lambda ARN must match; SDK STS identity must be the
exact account and dedicated role. Region is us-east-1; SDK endpoint overrides are
ignored and actual endpoint URLs checked. Explicit timeouts are 2s connect/3s read,
one total SDK attempt. The journal resource is distinct from hooked source clients.
An already RESTORED watchdog delivery returns without another restoration claim.
The watchdog suffix is `-wd` (the longer `-watchdog` exceeds Lambda's 64-character
name limit for this UUID-based prefix).

`scripts/package_canary.py` builds a deterministic offline candidate archive from
reviewed local dependencies, excluding old project handlers and replacing current
copilot source. It never installs dependencies or overwrites an existing archive.
The actual local package reused the prior artifact with verified SHA256
`8fff435dbfa45b46e337c18fe237fd6ea1000912506fffb2084e05b56c3b625f`.
Candidate archive SHA256:
`6e4e1afe4183ea1a89f41ce7e83a9e9c26eb249f2d424a5d9350950418a4fe06`
(37,361,448 bytes). Per-member manifest is retained locally. This is **not deployed
or approved**. Linux dependency provenance follows that prior reviewed artifact;
no fresh lockfile rebuild or Linux import/invocation has been claimed. Runtime pins
are environment variables, not archive content, avoiding a self-referential code hash.

### Independent infrastructure review inventory

The pure `scripts/plan_canary_trial.py` emits `REVIEW_ONLY_NOT_CLOUDFORMATION`:
16 proposed resources, not an executable change set:

- Two dedicated Lambda functions: consumer 512MB/120s and watchdog 512MB/30s,
  both initially concurrency0, no URL, routes, event mapping or public invoke policy.
- Three separate roles: consumer, watchdog, Scheduler. No role may modify IAM,
  existing proxy concurrency, routes, global schedules or account credentials.
- Two pre-created log groups, retention14days.
- One private encrypted failure queue, retention14days, no consumer/purge.
- Two asynchronous invoke configs: maximum retry attempts0, event age60seconds;
  failure destination must be the exact queue. Consumer trial invocation is synchronous.
- Two initially disabled one-shot UTC schedules, expiry+30s and expiry+150s;
  Scheduler delivery retries0, event age60seconds, exact watchdog ARN and run_id.
  Trust must restrict account and exact dedicated schedule group; role invoke permission
  must restrict exact watchdog ARN. Delivery-failure queue requires explicit wiring.
- One UNRESOLVED log metric filter; three ordinary alarms for unresolved status,
  watchdog errors/timeouts, and delivery failure queue depth. Alarm actions must point
  to a **verified existing destination**. No destination has been selected or subscribed.

The inventory is not a promise of final CFN count: role boundaries, queue resource
policy, a dedicated schedule group or notification resources can change that count.
The final change set must enumerate those explicitly before approval/deployment.
Existing S3, DDB, Glue/Iceberg and Athena resources remain external dependencies.
No change set or new cloud resource was created during this work.

### IAM baseline: generated, rejected for application

Autopilot 0.4.0 was run locally against runtime source. Reproduce the baseline with
this command (replace ROOT with this checkout's absolute directory):

```sh
DISABLE_IAM_POLICY_AUTOPILOT_TELEMETRY=true uvx iam-policy-autopilot@0.4.0 generate-policies \
  "$ROOT/deploy/canary_runtime.py" "$ROOT/copilot/canary_control.py" \
  "$ROOT/copilot/proxy_store.py" "$ROOT/copilot/tenant_store.py" \
  "$ROOT/copilot/proxy_consumer.py" \
  --region us-east-1 --account 414135856271 \
  --service-hints s3 dynamodb athena lambda sts --pretty
```

`CANARY_IAM_BASELINE_UNAPPROVED.json` preserves the output for review, **not attachment**.
Injected/dynamic clients and shared modules cause broad workgroup/table/function/S3
ARNs and unrelated DeleteItem/Query/replication/KMS/ObjectLambda/ACL grants. This
baseline does **not** meet minimum privilege. It cannot be deployed until roles are
split, exact resource conditions and independently reviewed boundaries are supplied,
and positive/negative authorization tests pass. No policy was attached or simulated
against AWS in this local-only stage.

Required restrictions for that review:
consumer writes only run journal, synthetic namespace/job and its permitted budget
rows; watchdog writes only journal/namespace/job and exact consumer concurrency;
Scheduler invokes only watchdog. DDB LeadingKeys must include Null=false alongside
ForAllValues, and does not restrict sort keys by itself. Evidence/raw S3 prefixes
must be exact synthetic owner+namespace. Logs must be exact function log groups.
No delete, IAM administration, new credentials, queue processing or model grants.

**Material shared-resource limitation:** the real consumer's cost reservations
update `USER#<owner>/COST#<day>` and `SYSTEM/COST#<day>`. Shared Iceberg metadata and
Athena result storage also require authority beyond a single namespace. IAM for
the existing workgroup is not per-query/row isolation. Reconciliation of a lost
Start ACK additionally requires the watchdog to start that same SQL, including a
possible INSERT-only MERGE. Current code guards limit intents, not IAM's potential
scope. A real trial approval must disclose these shared writes, or engineering must
first move the test to a dedicated table/workgroup and scoped reservation path.
Do not claim an IAM-isolated tenant test from the current candidate.

### Scheduling and recovery corrections

Scheduler has [60-second precision](https://docs.aws.amazon.com/scheduler/latest/UserGuide/schedule-types.html),
not an exact-second kill switch. Lambda asynchronous delivery can
[duplicate an event even after success](https://docs.aws.amazon.com/lambda/latest/dg/invocation-async-error-handling.html).
Retries0 is not a guarantee of exactly two billable watchdog invocations. Durable
claims bound useful restoration attempts to two; duplicate deliveries still consume
some Lambda/STS/DDB/log capacity. The second schedule is not deleted automatically;
RESTORED deliveries no-op, rather than promising suppression of all invocations.

Arming sequence, after separate approval: verify artifact and exact effective IAM;
verify alarm/failure destination delivery; establish fresh one-shot times and read
back both schedules; prepare exact synthetic namespace/job/receipt/raw object;
arm the durable record with <=120s window; enable only dedicated watchdog and its
schedules, verify readiness; permit one dedicated consumer invocation. If any
readback fails, do not invoke. Existing four functions/mappings/schedules stay inactive.
Finally verify consumer concurrency0, namespace disabled, job not dispatchable,
all known queries terminal and ledger RESTORED after the full execution window.
Keep records/evidence. UNRESOLVED requires human investigation, not another auto retry.
The watchdog has only30s; multiple network timeouts can exhaust this. Crash/timeout
and late delivery tests in a real controlled environment remain mandatory.

**Demo limitation:** ProxyConsumer returns `pending` for a still-running query.
This candidate permits only one consumer call, not a resuming poller. Consequently
it may only start/check/cancel the conflict query and never reach MERGE/evidence.
Local immediate-success fakes are not proof of a complete real Athena demo. A bounded
in-invocation polling adapter or separately authorized durable resume design must be
reviewed/tested before promising the end-to-end demo. Do not silently reinvoke.

### Revised cost/approval envelope

The earlier US$0.25 proposal covers a short execution trial, **not indefinite new
alarms**. AWS's [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/)
examples for US East show ordinary alarms at US$0.10 per alarm metric/month and
custom metrics at US$0.30/metric/month. Three retained alarms are about US$0.30/month;
one continuously published custom metric could add US$0.30/month, plus logs/storage,
SQS/DDB/S3 and notification usage. This is incremental to existing infrastructure,
without assuming free-tier credits. Metric publication billing may be prorated.
No automatic deletion or end-of-life cleanup has been approved or implemented.

Nominal per-trial compute/scan remains ~US$0.003 (three100MB queries, one512MB120s
consumer, two512MB30s watchdogs), before init/request/duplicate deliveries, ledger
size-based DDB capacity, S3, logs and alerts. Retained monitoring changes the budget;
**US$0.25 is not an all-in lifetime cap**. Billing limits are not realtime hard stops.
An approval-ready proposal therefore still needs final IAM/table isolation choice,
verified alert recipient, monitored retention/lifecycle and an explicit budget for
both one trial and recurring monitoring. None of these authorizations is inferred
from the existing inactive proxy approval. No OpenSearch, models, backfill or HitoB.

## Follow-up: bounded pending phases and smaller write scope

This section supersedes the preceding shared-cost and single-pending-call limitations
for the new candidate code, **not for deployed production**, which remains unchanged.

`CanaryTenantStore` now overrides only cost reservation: the actual consumer still
performs user/host/namespace/global-pause authorization checks, but reserves each
5000microUSD query against one `CANARY_BUDGET#<run>/META` item with a15000microUSD
ceiling. It never writes ordinary USER#/SYSTEM cost rows. The durable query ledger
still independently limits exactly three unique intents. This is a synthetic-test
reservation, not an invoice or replacement for production shared budgets.

`PollingAthena` now polls each existing query at most three times, two seconds
between reads, inside the single consumer invocation. It uses the unchanged durable
nine-status-call total and admission deadline; it never starts a replacement query
or reinvokes/resumes the consumer. A slow query remains pending after its allowance
and is left to the independent watchdog. Therefore fast/normal asynchronous queries
can advance conflict→INSERT-only MERGE→evidence in one invocation, but a120s demo
success is not guaranteed. Exceeding budget means safe incomplete evidence, not
increasing limits. Tests cover RUNNING/RUNNING/SUCCEEDED for all three phases with
exactly nine status calls, three unique starts, four evidence writes, all real
ProxyConsumer phases, unchanged shared cost items, and scoped15000microUSD reservation.

`infra/canary_boundary.py` supplies a separate **candidate permissions boundary**
for each workload role; it is not an identity policy or cloud deployment:

- Exact owner/namespace/job/journal/budget leading keys, mandatory Null=false;
  no DDB DeleteItem/Query, replication privileges, shared-cost writes or user mutations.
- Consumer may read authorization records and condition-check SYSTEM pause, not update it.
- Raw/evidence objects scoped to exact synthetic owner+namespace.
- Only watchdog may inspect/change concurrency of the exact dedicated consumer.
- Both roles constrained to existing approved Athena workgroup and proxy_events catalog;
  no model/IAM/SQS/credential authority. No S3 DeleteObject allowance.
- Logs restricted to each exact dedicated function group.

The baseline identity policy remains unapproved; the boundary cannot grant missing
identity permissions (notably Athena's transitive Glue/table rights). Final identity
policy/boundary intersection and effective IAM/SCP tests are still required. A real
Iceberg write needing object deletion would fail closed rather than widening the
boundary automatically. Structural local tests are **not IAM simulation**.

**Remaining shared surface is explicit:** INSERT-only MERGE still updates the shared
Iceberg table metadata and may read shared metadata/results; existing workgroup IAM
is not query-level access control. Namespace SQL/data guards are application controls,
not full AWS tenant isolation. Dedicated table/workgroup would give stronger isolation
but introduce extra resources and diverge from the currently deployed shared table.

Smallest useful proposed demo remains one synthetic namespace, one event, one job,
one consumer invocation, three bounded query phases and up to two durable watchdog
attempts. No global processing/dispatcher or real traffic, no deletion, no HitoB.
Success must mean matching event evidence and completed restoration, not merely
HTTP200 or started query. Failure/timeout remains an honest incomplete demo.
This keeps the complete final proxy scope unchanged while testing only one small
path. No live permission follows from these local changes; final IAM, alert wiring,
artifact review, lifecycle costs and real-trial authorization remain gates.

Updated candidate package (supersedes the earlier candidate hash, not production):
SHA256 `b482484f89cd569cb098d1400d97bddeec199241295d68acb8c5953cb5cfe843`,
37,362,555 bytes. Same verified prior dependency archive, current dedicated runtime
and scoped source. No upload. Manifest v2 retained beside the local archive.

## Permission intersection and alert readiness review

`scripts/audit_canary_permissions.py` is a deliberately conservative local subset
evaluator, not the AWS policy simulator. Fifteen cases per workload check journal,
foreign/mixed/missing keys, shared writes, purge/model/admin, workgroups/catalog and
consumer-vs-production concurrency. Unsupported policy features deny. The candidate
boundary passes these cases; the intersection with the saved generated identity
baseline **denies required Glue table updates**. Lambda log writes are also absent
from that baseline. A permissions boundary cannot add either permission. Therefore
the generated baseline plus boundary still cannot support a complete live demo.
Do not attach it as an allegedly validated minimal role. Runtime SQL transitive
permissions and Lambda log delivery need reviewed identity-side grants before actual
IAM simulation/readback. SCP/session/resource policies are not modeled by this tool.

`infra/canary_alerts.py` now produces concrete metric-filter/alarm properties,
parameterized only by the pin and an exact existing standard SNS topic in the same
account/region. It does not create a topic or subscribe recipients. All three alarm
actions start disabled. There is no false delivery receipt or automatically inferred
approval. Explicit UNRESOLVED emits a custom metric only on failure (no DefaultValue);
Lambda Errors covers watchdog exceptions/timeouts; failure-queue depth covers dropped
delivery. All are60second alarms. Missing metrics are not evidence of restoration:
a separately scheduled external deadline check must read the durable ledger and
alert if absent/not RESTORED. Live testing must confirm intended recipient, topic
policy, a benign test's actual receipt, enabled alarm readback and both Scheduler/
Lambda failure queue wiring. Notification delivery is currently **unverified**.

### Exact candidate inventory for next review:21 new resources

The earlier16-item inventory is superseded by21: two functions; three roles; three
separate managed permission boundaries; two log groups; one private failure queue
plus its source-restricted resource policy; one dedicated schedule group; two
one-shot schedules; two async-invoke configs; one metric filter; three alarms.
An existing SNS topic and recipient are dependencies, **not a new subscription**.
If no suitable approved topic exists, stop and revise count/cost/recipient proposal.
No stack/resource/alert has been created. This remains a review inventory, not
executable CFN, because identity policies/trust/notification review is unfinished.

Proposed explicit approval scope once gates are closed:
1. Create those21 dedicated resources inactive, exact reviewed artifact and scoped
   roles; no production proxy function changes, route, queue consumer or global scheduler.
2. Permit one synthetic event/job in one namespace with one consumer invocation,
   <=3unique queries, <=9status reads, <=2result reads, <=4evidence writes; one
   isolated15000microUSD reservation. Include shared Iceberg metadata/result storage
   writes and exact-token reconciliation which may initiate a previously reserved query.
3. Enable only the dedicated watchdog/two one-shot schedules and single consumer
   admission, verify restoration, retain evidence. Duplicated delivery can add billed
   invocations but not additional durable workload claims or query tokens.
4. Authorize a one-trial execution budget proposed atUS$0.25, explicitly **not a hard
   realtime invoice stop**. Retained three alarms approximatelyUS$0.30/month plus
   variable metric/log/storage/request/notification cost; if a custom metric is
   continuously active its reference rate isUS$0.30/month. No indefinite spend is
   implied. A precise monitoring retention period/cleanup approval is still required.
5. Keep HitoB, OpenSearch, paid models, real traffic, backfill and data deletion excluded.

For the interview deadline: do not replace missing cloud evidence with local test
results. The smallest already-verifiable deliverable is the local one-event three-
phase demo and restoration rehearsal. A live demo needs the above identity and alert
checks; requesting broad activation to save time would bypass the safety gates.

## Glue/log permission gap corrected; read-only AWS simulation

`infra/canary_supplement.py` adds the explicit non-SDK grants that static runtime
analysis cannot infer: existing proxy_events SQL catalog/storage rights (without
S3 DeleteObject) and only CreateLogStream/PutLogEvents for the exact dedicated
function's log streams. Log groups must already exist from infrastructure provisioning;
runtime cannot create/delete groups. There is no IAM PassRole, Glue PassConnection,
model permission, attachment action or resource creation in this supplement.
The generated SDK baseline remains unchanged and is never sufficient by itself.
The reviewed candidate is **baseline + supplement, capped by the independent boundary**.
This supersedes the earlier statement that the candidate lacks Glue/log permission;
it does not imply authorization to attach policies or execute the canary.

The named Glue/log actions and resource types were checked against the official
[Glue service reference](https://servicereference.us-east-1.amazonaws.com/v1/glue/glue.json)
and [Logs service reference](https://servicereference.us-east-1.amazonaws.com/v1/logs/logs.json).
Generic UpdateTable API variants list PassRole/PassConnection for other use cases;
those are not granted to this fixed Iceberg metadata use case. SQL metadata is still
shared. [Lambda logging](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-cloudwatchlogs.html)
also notes possible5–10minute log-delivery lag, so the log-derived alert alone is
not a timely safety mechanism. Keep the independent deadline ledger check.

`scripts/simulate_canary_permissions.py` performs only GetCallerIdentity,
Access Analyzer ValidatePolicy and IAM SimulateCustomPolicy. It uses distinct
synthetic review UUIDs, not an authorization for an actual namespace/job. It checks
the expected account, refuses overwriting a receipt, validates pagination completeness,
records policy hashes and does not attach/update/create/invoke anything.

Observed AWS result: **70/70 checks passed**, with **zero Access Analyzer findings**
across six documents (SDK baseline, supplement, boundary for each role). Positive
cases include the exact catalog/database/table and exact log streams; negative cases
include foreign catalog/table/logs, production concurrency, foreign/mixed/missing
DDB keys, shared cost mutations, purge, models, IAM administration, PassRole,
PassConnection and log-group creation/deletion. The previously failing Glue allowance
now succeeds through the complete intersection. Local tests separately verify the
baseline alone still denies it, proving the supplement is actually exercised.

Receipt is retained locally as `aws-simulation-v1.json` in the dedicated canary IAM
review output directory. It explicitly sets `cloud_resources_changed=false`,
`synthetic_scope_only=true`, `effective_role_permissions_verified=false`.
No real Glue/S3/log write or query was executed by the simulator. These results
are not proof of account SCPs/resource policies, future deployed role attachments,
Lambda trust, Lake Formation behavior, live Iceberg execution or namespace isolation.
Repeat simulation with the final real pin/ARNs and verify exact role attachments,
boundaries, permissions and alert delivery before any authorized invocation.

Latest real-resource readback and qualified Organizations simulation analysis are in
[CANARY_FINAL_READINESS.md](CANARY_FINAL_READINESS.md). In particular, the account is
the organization management account: a principal-simulator SCP denial is not a
proven live SCP blockade. No SCP changes are proposed. Existing Connectivity alarms
have no notification actions; subscription presence alone is not delivery proof.
