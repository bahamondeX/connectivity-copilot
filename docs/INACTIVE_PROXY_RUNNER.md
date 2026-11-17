# CREATE-only inactive proxy release runner

`scripts/apply_inactive_proxy.py` prepares and executes an **inert additive**
`ConnectivityCopilotProxy` stack from the committed `infra.proxy_release.template`
and its reviewed plan. This increment is local code only: no AWS call, resource
creation, data ingestion or target probe was performed by the implementing agent.

After the root artifact release and its source freeze have finished, from a clean
committed checkout:

```sh
.venv/bin/python scripts/apply_inactive_proxy.py prepare \
  --artifact-receipt .build/releases/artifacts-20261117-v1.json \
  --receipt .build/releases/inactive-proxy-v1.json
.venv/bin/python scripts/apply_inactive_proxy.py execute \
  --receipt .build/releases/inactive-proxy-v1.json
```

Select the actual root artifact receipt that contains the uploaded Lambda version;
a preparing artifact-release receipt is acceptable only because the **selected
Lambda object itself** is reverified locally and remotely. No artifact is uploaded
by this runner. A local read-only check of the existing real ZIP confirmed
`8fff435dbfa45b46e337c18fe237fd6ea1000912506fffb2084e05b56c3b625f`
and its first-party contents match the reviewed worktree HEAD `9b728f5`.
That is a local source/ZIP result, not a remote S3 or deployment result.

## Preparation and guards

Each action freshly checks STS account 414135856271 and region us-east-1. The runner
pins clean Git HEAD plus actual tracked-source bytes and reuses `verify_zip` to
compare every packaged first-party source with HEAD. S3 bucket versioning, object
SHA256/returned checksum, AES256 encryption, pinned version and latest key version
are checked using the existing immutable remote verifier, with expected account
ownership. The concrete key/version replace only Code in the committed inert plan.
Generated identity documents remain unedited Autopilot output; every role's reviewed
boundary and SQL/platform dependency policy is mandatory. A changed plan fails
closed rather than rebuilding broad grants.

Prepare requires the stack to be absent and checks named collisions for all four
functions, roles, boundaries, log groups, both queues, the dispatcher/purge rules,
Glue `proxy_events`, and an orphan `warehouse/proxy_events/` S3 prefix. AccessDenied
is an error, never absence. Checks are repeated before CREATE planning. Existing
stacks are not silently adopted or updated: use their original receipt to recover.
A CREATE preview creates only a CloudFormation REVIEW_IN_PROGRESS placeholder and
change set; it does not yet create application functions or Glue metadata.

All policy documents are freshly validated by paginated Access Analyzer review;
ERROR, SECURITY_WARNING and unknown finding types block the run. The exact
100 custom-policy simulations, retaining the original 32 base cases, run against these
concrete identity/boundary documents, including raw PutObject **ingest only**,
evidence PutObject **consumer only**, purge version deletion, forbidden outside
prefix/bucket access, KMS decryption and PassRole. Truncated, missing-context,
unknown or unexpected decisions fail. The receipt binds every policy hash,
findings, explicit simulated contexts and all 100 decisions. This remains simulation of custom policies, not a
proof of live SCP/resource-policy effects or application tenant isolation.

The existing Athena workgroup must remain enabled, configuration-enforced, engine 3,
and capped at 100,000,000 bytes per query. No SQL is executed by this runner.

Only CREATE/Add changes for the **complete exact** generated resource set/types
are accepted; Proxy-prefixed unknown names, duplicates, omissions, modifications,
replacements, unrelated resources or altered change-set templates/pages fail.
There are no routes in the template, all four functions reserve concurrency 0,
consumer mapping is disabled and both EventBridge rules remain DISABLED.
Original source/template/change identity, review nonce, concrete artifact and
private execution intent are persisted through atomic mode 0600 writes. Existing
receipt paths are not overwritten during prepare.

## Execution and truthful readback

Execute rechecks source, local/remote artifact, policy hashes/fresh 100-case review,
engine/cost guard, exact change-set ARN/template/all change pages, original review
nonce and named resource ownership. It persists a stable client token and intent
before ExecuteChangeSet with rollback enabled. Lost execute acknowledgements and
execution timeouts recover through the **same receipt**, following the same change
set without creating or executing a replacement plan. Named resources encountered
during recovery must belong to exact logical resources in that stack and match
its unchanged template. Progress prints every poll; sleeps are two/five seconds,
with finite polling bounds and SDK timeouts. Creation failure never means success.

Final readback verifies CFN CREATE_COMPLETE/exact template/ownership; Lambda code
SHA, runtime/handler/role/timeouts/memory/environment, active successful creation
and reserved concurrency 0; all trust/inline/boundary documents and empty attached
policy lists; rules DISABLED; mapping Disabled; no route pointing to the new
integration or POST/ANY ingest prefix; and empty private encrypted queues with
planned retention/redrive/visibility settings. Missing queue counts are unknown,
not assumed zero. It does not enable functions, rules, routes or proxy flags.

Glue readback verifies exact schema/location/type ICEBERG. The bounded versioned
S3 metadata JSON must prove format-version 2, the current schema, default partition
spec day(observed_at)/identity(user_id)/identity(namespace_id), configured
Parquet/zstd, and no snapshots/current snapshot. The metadata pointer is reread to
reject a concurrent change. Only metadata is read, never tenant data files. This
proves the table metadata was empty at read time; it is **not** an executed Athena
canary, write/read/delete integration test, or proof that tenant isolation works.
Creating the Glue resource through CFN writes new Iceberg metadata into the owned
warehouse prefix; the runner itself performs no S3 PutObject or event-data write.
An owned-namespace canary remains a separate authorized step after ownership proof.

## Limits and recovery

No activation, Cauce repository edit, public-target probe, retention job execution,
lifecycle modification, cleanup or permanent deletion is included. The committed
inactive resource plan retains its already reviewed queue/log retention settings;
this runner does not create new retention policies outside that exact plan.
Failed CREATE may leave retained partial resources: inspect the same stack/receipt;
never bypass ownership checks or silently delete resources to rerun.

Prepare timeout/ack loss retains a `preparing` receipt for inspection; it does not
silently retry CREATE or execute an unreviewed preview. Execute timeout is resumable.
A successful complete receipt can be rechecked without mutations, but any source,
artifact, deployment/activation or metadata-state change requires fresh review.
The runner is not a rollback/destroy tool and will not update an existing stack.
Cloud costs and service availability must be recorded from real execution; no
production completion or zero-cost claim follows from these local tests.

Local tests cover full fake CREATE/readback, ownership/collision rejection,
all-page changes, fresh policy review and 100 cases, execution pin drift, lost ACK,
activation rejection, engine/cost checks, metadata/partition/schema failures and
local+remote artifact-verifier contracts. Existing release-artifact tests cover
actual ZIP/remote cryptographic verification. All are local fakes; none contacts AWS.
Official [Glue Table Ref semantics](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-glue-table.html)
confirm that its physical reference is the table name; real readback remains
necessary before relying on it. See also the existing guarded IAM runner docs for
[ExecuteChangeSet recovery](https://docs.aws.amazon.com/AWSCloudFormation/latest/APIReference/API_ExecuteChangeSet.html).

Validation: 65 focused runner/proxy-plan/artifact-release tests pass, including
41 inactive-runner tests. Ruff checks/format (137 files) and mypy (84 source
files) pass. `--help` and the real local ZIP verification run without AWS calls.

## Complete adversarial simulation context correction

The first real preparation attempt stopped **before any receipt or CREATE** because
IAM reported missing `kms:ViaService` on an expected-deny Athena case. That key
belongs to a broad generated KMS statement, rather than the requested Athena
operation. The fix does not discard or excuse missing context: every simulation
supplies explicit `kms:ViaService` and `s3:prefix` string ContextEntries, and any
remaining missing key at response/evaluation/per-resource level still aborts.
Unknown condition keys in a proposed policy require explicit review before any
simulation. No condition key or value is learned from an actual user request.

The original 32 checks use `kms:ViaService=s3.us-east-1.amazonaws.com` and
`s3:prefix=warehouse/proxy_events/`, intentionally satisfying the relevant broad
identity-policy conditions. Additional cases cover KMS Decrypt, GenerateDataKey,
PassRole and artifact-prefix denials under the three s3/dynamodb/sqs ViaService
values, including contexts where generated KMS allows would otherwise match.
ListBucket cases separately exercise four allowed warehouse/query-result prefixes
and four disallowed nonempty prefixes (root slash, sibling warehouse name, raw
prefix, artifact prefix). Only consumer/purge may list the approved SQL prefixes;
ingest/dispatcher remain denied. The full matrix is 25 cases per role, **100 total**.
Receipts include case IDs, provided contexts, expected results, policy hashes and
actual simulator decisions. The standalone read-only `verify_proxy_iam.py` now
reuses this same validator rather than its previous weaker missing-context path.

These are deliberately adversarial **injected simulator inputs**, not assertions
that real AWS service calls carry these contexts. IAM simulation does not execute
the simulated action and does not establish live SCP/resource-policy permissions
or app-level tenant isolation. The known missing key is never a bypass exception:
if IAM still reports it (or any unknown key) despite the supplied context, the
runner fails closed and does not create a change set. The next real read-only
verification remains for the release operator; the implementing agent performed
no AWS calls. Official [SimulateCustomPolicy context behavior](https://docs.aws.amazon.com/IAM/latest/APIReference/API_SimulateCustomPolicy.html)
and [ContextEntry typing](https://docs.aws.amazon.com/IAM/latest/APIReference/API_ContextEntry.html)
were checked before this correction.
