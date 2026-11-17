# Inactive CloudFormation candidate and independent observer

`infra.canary_template.template(pin, artifact_key, artifact_version, topic_arn,
architecture="x86_64")` is a pure builder for **28 new resources**. It performs no
AWS call. The artifact key must be `canary-artifacts/<pin.code_sha256>.zip`; S3
ObjectVersion is mandatory. AWS does not hash ZIP bytes against the metadata field:
the release operator must verify the actual version's bytes before creating the
change set. Architecture must match the rebuilt Linux lockfile artifact.

The initial 21-resource inventory is extended by Observer, ObserverRole,
ObserverBoundary, ObserverLogs, ObserverAsyncConfig, ObserverSchedule and
ObserverErrorAlarm. All three functions start with reserved concurrency zero;
all three one-shot schedules are DISABLED; all four alarm actions start disabled.
No routes, function URLs, event-source mappings, public invocation grants, existing
function mutations, schedule activation, ledger arming or invocation occur.

The observer's only data-plane write is SNS incident publication to the existing
exact topic. It does not alter ledger, namespace, job, queries or Lambda controls.
Implicit log delivery and exact async failure queue delivery are separately scoped.
The Lambda runs at expiry+360s (Scheduler has minute precision), reads actual
concurrency, namespace enabled/synthetic/mapping state, job dispatchability, failure
queue counts and terminal Athena query status. It reads the journal only to discover
pinned query IDs and detect incomplete discovery. A RESTORED label is never accepted
as evidence. Unknown IDs, mismatched counts/scope, nonterminal queries, failed reads
and failure-queue messages are incidents. QUIESCENT means only inactive controls,
not that all three query phases or event ingestion succeeded. Post-trial event/evidence
validation remains the release operator's separate acceptance check.

The observer publishes **only an incident**, not a test or success message. Topic
subscription and policy may be inspected read-only; an unperformed delivery test must
be disclosed. CloudWatch observer Errors and the shared failure queue cover observer
exceptions/timeout/delivery failures. No mechanism can promise delivery during a
regional/service outage. Duplicate deliveries may incur small additional cost.

## IAM provenance

Existing generated source baseline and SQL/log supplement remain capped by independent
per-role boundaries. The observer runtime baseline was generated with
`DISABLE_IAM_POLICY_AUTOPILOT_TELEMETRY=true uvx iam-policy-autopilot@0.4.0 generate-policies
<absolute repo>/deploy/canary_observer.py --region us-east-1 --account 414135856271
--service-hints dynamodb lambda athena sqs sns sts --pretty`.
Its injected DynamoDB store is covered by the prior generated baseline, and its
boundary permits only three exact partition keys with mandatory Null=false.
Observer boundary grants no Put/Update/Delete/Query/Scan, Athena Start/Stop,
Lambda mutation, model or IAM administration. It excludes generated optional KMS
permissions; an encrypted SNS topic requiring a customer key needs separate review.

Scheduler trust restricts SourceAccount and the exact dedicated schedule group;
its identity and boundary allow only watchdog/observer invocation and exact DLQ send.
Queue policy enforces TLS and denies SendMessage except the exact three function
roles and Scheduler role. Lambda execution roles use the Lambda service trust;
no unsupported SourceArn trust condition is assumed for Lambda's role assumption.

All stateful evidence (two original logs, observer logs, failure queue) uses Retain
on deletion/replacement. Schedules are retained by normal NONE completion behavior;
CloudFormation's Scheduler resource does not expose ActionAfterCompletion, so that
API-only field is omitted. There is no silent automatic cleanup or indefinite
monitoring authorization: four alarms cost approximately $0.40/month plus variable
metrics/logs/requests/notifications, subject to pricing review and approved lifecycle.

## Validation and remaining release gates

- Focused template/runtime/observer tests: 26 passed before final documentation edits.
- Schema: current `uvx --from cfn-lint cfn-lint <rendered-template>` passed.
- Prior local permission matrix remains supplemental, not actual deployed IAM proof.
- Final whole-branch CI, Linux package import/runtime checks, exact-pin IAM simulation,
  actual CloudFormation change set review, AWS identity/region check and arm workflow
  acceptance are still required. No template, role, function, schedule or alert from
  this work has been created in AWS.
