# Canary and UI integrated release — 2026-11-17

## Scope and current state

This release integrates namespace-isolated canary source from `2c00bbc` and the
professional onboarding UI from `8f337bc`. The initial integrated tree passed
817 Python tests (8 skipped), 21 frontend tests, Ruff, format, mypy and Nuxt build.
Later canary infrastructure/orchestration additions require a fresh final run.

Read-only AWS verification confirmed the existing ProxyRecovery stack remains
CREATE_COMPLETE and inactive: four concurrency-zero functions, two disabled
rules and a disabled event mapping. No dedicated canary existed at inspection.
The selected owner's first-party host is verified and enabled; authorization is
rechecked transactionally immediately before any synthetic admission.

The existing SNS topic has one confirmed subscription to the owner's email.
Its SourceOwner policy supports CloudWatch publication; no policy/subscription
was modified and no test notification was sent. End-to-end email delivery is
not newly verified. The independent observer publishes only actual incidents.

## Controlled trial and retained infrastructure

The new dedicated canary template contains 28 resources. It has no public route,
function URL, external event source or production traffic. All functions and
schedules are initially disabled. Admission is limited to one synthetic row,
one owner/namespace/host/job, at most three exact query tokens, nine workload
status reads and two result reads; an independent watchdog restores inactivity.
The separate observer checks real controls and query states rather than treating
the ledger's RESTORED label as proof.

After the trial, retain the dedicated resources inactive and retain synthetic
row, logs and evidence. Do not delete application data or activate the shared
proxy dispatcher, consumer mapping, purge, OpenSearch or paid-model paths.

Expected execution cost is cents; $0.25 is a conservative planning estimate, not
an AWS billing cap. Four retained standard-resolution alarms have a reference
price of ~$0.40/month before free tier, plus variable custom metrics, requests,
log and evidence storage. These are not an all-inclusive cost guarantee.
[CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/).

## UI publication

Publish only after the bounded trial's measured outcome and restoration are
verified. Preserve existing Vercel environment variables, Cognito/Google settings,
private BFF routes and PKCE/cookie controls. A landing deployment does not enable
continuous proxy collection. Native signup/email delivery and a fresh Google
exchange must be distinguished from redirect-only tests.

## Execution receipt

Pending. No new canary infrastructure or production frontend change has been
performed as of this document's initial creation. Final resource IDs, source
hashes, query outcomes, restoration readback and deployment URL belong here only
after verification.

## Final pre-deployment validation

Integrated source passed **843 Python tests, 8 skipped, 21 frontend tests**, Ruff,
format, mypy and Nuxt build. The skipped tests are not counted as passed.
The locked Linux x86_64 ZIP imported both handlers in an official Python3.12.16
container with network disabled, read-only filesystem and no credentials.
First-party ZIP bytes matched all34 runtime source files. Independent security
review found no execution-blocking flaw in the final admission order or scopes.

Exact-run IAM custom simulation: **77/77 cases passed**, with no Access Analyzer
findings across14 identity/boundary documents. This is not a live role test.
The existing artifact bucket's ownership was checked with ExpectedBucketOwner,
all four public-access blocks are enabled, ACL grants only its owner, AES256 is
configured and versioning is enabled.

The release operator will not equate FINALIZED_INACTIVE with functional success:
a successful trial additionally needs job.status=done, all three query phases
SUCCEEDED, and evidence matching the pinned synthetic row.

### First live attempt: failed closed, not a functional pass

The first dedicated stack reached CREATE_COMPLETE and its inert synthetic
bootstrap passed readback. One preflight read timed out before mutation; a
separate readback confirmed no ledger, zero concurrency and disabled alarms
before the next attempt. The single accepted Lambda invocation then failed
before source reads or query submission: the SDK selected the legacy global
S3 endpoint, rejected by the strict regional endpoint guard. Query start count
and intents remained zero. Watchdogs stopped actual admission and the final
watchdog reported RESTORED. The failure queue message is retained, not drained.
Independent observer and failed-closeout receipts remain required; this result
must not be presented as a passed canary.

Commit `03ec13c` explicitly selects the S3 regional endpoint without weakening
the endpoint guard. A real-SDK offline regression and a no-network Linux x86_64
package smoke verify `https://s3.us-east-1.amazonaws.com`. Updated CI: **844
Python tests passed, 8 skipped, 21 frontend tests**, Ruff/format/mypy passed.
The replacement artifact SHA256 is
`e9d3a7bcbf1598dde0e95456bd6fe60003f16a94d9fcea7bbaee7446cc4641f5`;
full versioned S3 readback matches. Replacement exact-pin policy simulation
passed 77/77 checks with zero validation findings. The prepared change set has
28 additions only; no modification of the first stack or shared infrastructure.
Retaining both stacks would mean eight alarms (~$0.80/month reference price
before free tier), plus variable metrics, requests and storage costs.

### Unique-schedule revision and live functional result

The isolated replacement stack rolled back before bootstrap/admission because
CloudFormation considered the short Scheduler names `first`, `final`, `observe`
already owned by the first stack, despite distinct schedule groups. No consumer
ran. Only its three empty log groups and empty DLQ were retained; its functions,
roles and alarms were rolled back. No evidence was deleted manually.

Commit `1e36fa5` gives each schedule a run-unique physical name and validates both
its name and group. The final integrated CI passed **857 Python tests, 8 skipped,
21 frontend tests**, Ruff/format/mypy. Runtime artifact bytes were unchanged from
the regional-S3 correction. Exact-pin policy simulation again passed 77/77 with
zero findings. The next isolated stack completed successfully with 28 additions.

The successful workload run `e0f7f5eb-0ece-4e47-9741-aca328b8ee5d` reached
`job.status=done`. All three phases (`conflicts`, `merge`, `evidence`) returned
SUCCEEDED. Workload counters were start=3, status=6, rows=2, evidence=4. The
versioned evidence object passed full SHA256 readback and its one row exactly
matched the pinned synthetic fixture. Evidence query scanned 2,187 bytes;
this is synthetic correctness proof, not throughput or billing evidence.
Independent restoration observation and final inactivity verification are still
pending at the time of this entry. Production UI has not yet been changed.

## Retention and future retirement

Retain the first failed-run DLQ message and logs as diagnostic evidence. SQS has
14-day message retention; retaining the queue is not indefinite message archival.
The rolled-back stack retains only empty logs and an empty queue, with no
remaining functions or alarms. Both created stacks intentionally stay deployed
but inactive after closeout. Their original CloudFormation pin/schedule values
are deliberately drifted by the guarded one-shot runner; receipts capture the
actual pin. Do not run a blind update from the original template.

A future authorized retirement can remove the dedicated canary stack resources
through CloudFormation only after rechecking zero concurrency and disabled
schedules. The template's Retain policies preserve its log groups and DLQ;
synthetic S3/DynamoDB/Iceberg evidence is outside these stacks and is not removed
by stack deletion. Retired alarm configuration should be archived beforehand.
Do not delete the shared ProxyRecovery stack, application bucket or user data.

### Completed publication

The successful run's independent observer reported QUIESCENT with no issues and
all three query phases SUCCEEDED. The strict finalizer returned
FINALIZED_INACTIVE after reading back zero concurrency for all three dedicated
functions and DISABLED for all three schedules. Synthetic evidence is retained.
A final separate readback confirmed the four original shared proxy functions
still have concurrency0, its two rules are DISABLED and its event mapping is
Disabled. Continuous proxy ingestion was not enabled by this release.

Only after those checks, the tested frontend source was deployed to the existing
Vercel project. Deployment `dpl_pxMjH5KH4ah8if6BUW4HBwTCcSaM` is READY production,
with alias `https://connectivity.oscarbahamonde.com/` and no alias error. Vercel
build completed successfully. Existing environment/auth configuration was not
changed. Browser verification showed the new landing and CTA, the registration
choice page, and the Cognito signup form with email/password plus Google option.
No account was created and no email sent for testing. Fresh Google login and
email-delivery completion remain unverified; the existing Google test-audience
restriction was not changed. The live landing was left open for review.

GitHub/main was not changed. The integrated release stays on the local
`production-canary-ui` branch, avoiding publication of unrelated private receipts
or a blind sync of the 304-file difference from the remote baseline.
