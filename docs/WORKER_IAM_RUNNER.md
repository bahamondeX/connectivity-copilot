# Guarded worker baseline IAM runner

`scripts/apply_worker_iam.py` provides an executable `prepare` / `execute` workflow
for the exact generated worker-policy plan already approved in
`infra/worker_iam`. This increment is code tested with fake control planes only;
it has not called AWS or applied a policy/change set.

From a clean, committed checkout with its pinned `.venv` and a valid session:

```sh
.venv/bin/python scripts/apply_worker_iam.py prepare \
  --receipt .build/worker-iam-execution.json --enable-mcp
.venv/bin/python scripts/apply_worker_iam.py execute \
  --receipt .build/worker-iam-execution.json
```

Omit `--enable-mcp` to prepare the IAM-only change. `execute` takes its MCP choice
exclusively from the pinned receipt. This is intended before artifact-release
prepare, which must then read the newly deployed IAM/flag template afresh.
`--help` performs no AWS calls. Import performs no calls. The runner never uploads
artifacts, invokes applications, changes OAuth, modifies the proxy, calls IAM
policy mutation APIs directly, or applies an arbitrary replacement template.

## Guarded behavior

Both actions freshly check STS account **414135856271** and session region
**us-east-1**. Prepare pins clean Git HEAD and hashes actual bytes of all tracked
regular source files. It verifies stable `ConnectivityCopilotTenants` identity,
status/update nonce/template and the actual named worker role. GetRole, paginated
inline/attached policy lists, every inline document, and any boundary default
version/document are read. The role must match the exact approved old trust,
inline policy, no attached managed policies and no existing boundary. SDK/input
provenance and reviewed generation hashes remain enforced by `worker_iam_guard`.

No policy is manually reconstructed from application code. The existing unedited
Autopilot-generated document and approved old policy feed `desired_template`.
The reviewed boundary limits their effective intersection to existing capabilities
plus the workgroup read and two table condition-check grants. The optional MCP
change affects only `TenantApi.Environment.Variables.MCP_ENABLED=1`.

Generated and boundary policies are freshly reviewed through IAM Access Analyzer
`ValidatePolicy`, consuming every paginator page with a finite bound. ERROR,
SECURITY_WARNING or unknown finding types block preparation/execution. Other
warnings/suggestions are retained in the private receipt; the existing pinned
SAR authorization review is still verified. This validates syntax/best practices;
it is not a proof of all effective authorization paths, SCPs or external resource
policy behavior.

Prepare creates only an UPDATE change set with named-IAM capability and previous
parameter values; no parameter values are written into the receipt. Every change
page and its identity/template are checked by `guard_iam_delta`, rejecting unrelated
resources, replacement and unreviewed properties. Original/desired templates,
actual IAM snapshot/hashes, generation review, source pin, stack nonce, change-set
ARN and all-change hash are saved. Receipts and atomic temporary files are created
with mode **0600 before writing**, flushed/fsynced and atomically replaced. Keep
receipts private; they contain infrastructure/rollback state but no credential
values. Existing paths are not overwritten during prepare.

Execute validates the same source, snapshots, regenerated expected plan and fresh
Access Analyzer findings. Before first execution it rereads the exact change-set
ARN, all change pages and its saved template, stack nonce/original template and
actual old IAM state. It persists execution intent and a stable client token before
calling ExecuteChangeSet with rollback explicitly enabled. A lost acknowledgement
leaves that intent intact. Re-running **the same execute command/receipt** either
retries an AVAILABLE exact change set with the same token after old-state checks,
or follows its already in-progress/completed execution without issuing a second
execution. It never creates a replacement change set during execute.

Polling prints a small progress event at each iteration and sleeps only two seconds
for change-set preparation or five seconds for stack execution. Poll/page bounds
and SDK network/retry timeouts apply; it does not hide a multi-minute waiter call.
Execute timeout preserves the receipt for resumption. Stack rollback/failure,
nonce drift, altered source, IAM drift, altered change pages/template or final
readback mismatch causes an error; success is never asserted from an ACK alone.

Final validation rereads deployed CFN template, exact role/trust/stable metadata,
all inline policies, empty attached policies, boundary ARN and default-version
policy document. A changed boundary version during a read is rejected. A complete
receipt pins final stack state and IAM readback; rerunning it validates current
state and performs no mutation. Actual API environment/functional MCP verification
belongs to the subsequent authenticated deployment checks, not this IAM runner.

## Recovery and rollback limits

Execute ACK loss and execution timeouts are resumable with the same receipt.
Prepare creation failure/timeout leaves a `preparing` receipt for inspection and
does not silently retry creation or execute it. Inspect that exact saved change-set
name/ARN and resolve its state before choosing a new plan; do not delete or edit
the receipt to force execution. No cloud cleanup is automatic.

The receipt includes both the exact original template and the reviewed role-only
rollback template. They are evidence, not an automatically executed rollback.
After a later artifact release, use `worker_iam_guard.rollback_template` against a
**fresh current template** so IAM removal preserves newer artifacts; use the
separate MCP-flag rollback helper if reverting that flag is requested. Do not
blindly apply an old original template over a newer release. CloudFormation's
normal rollback remains enabled for the forward change itself.

Official behavior references: [ExecuteChangeSet client tokens and rollback](https://docs.aws.amazon.com/AWSCloudFormation/latest/APIReference/API_ExecuteChangeSet.html),
[Access Analyzer ValidatePolicy and pagination](https://docs.aws.amazon.com/access-analyzer/latest/APIReference/API_ValidatePolicy.html).
No real AWS permission simulation, deployment, availability or cost result is
claimed by local fake-SDK tests.

## Exact derived ARN references in CloudFormation previews

A real prepare-only preview on 2026-11-17 was rejected safely before execution:
CloudFormation also reported two unchanged resources as dynamic dependencies of
planned parent changes. The worker guard now recognizes only these exact sites:

| Unchanged resource | Exact existing property | Parent that must actually change |
| --- | --- | --- |
| TenantWorker / AWS::Lambda::Function | Role = GetAtt(TenantWorkerRole, Arn) | TenantWorkerRole |
| TenantApiIntegration / AWS::ApiGatewayV2::Integration | IntegrationUri = GetAtt(TenantApi, Arn) | TenantApi, only when its MCP flag actually changes |

For each accepted dependency, the **entire raw child resource** must remain equal
between original and desired templates, including metadata. The server change
must be Modify, nonreplacement, scope Properties only, with exactly one detail:
Properties / that exact property / RequiresRecreation Never, Evaluation Dynamic,
ChangeSource ResourceAttribute, and CausingEntity exactly the planned parent's
`.Arn`. The existing property must be the exact GetAtt array, not a literal ARN,
Ref, Sub or shorthand. Duplicate dependencies, missing/unplanned parent changes,
extra details, DirectModification, other causes, replacement, altered targets and
any raw child-template edit remain rejected. Original mandatory role/boundary/API
change entries still must be present; derived entries cannot substitute for them.

`scripts/derived_reference_guard.py` is a pure reusable checker receiving only a
static reviewed call-site rule map; it grants no generic scope-Properties exception.
Artifact-release guard integration is handled separately with its own explicit
sites/parents and tests. This change performs no CloudFormation operation. The
previous `preparing` receipt/change set is not modified or executed; the release
operator must prepare a **new receipt** from the newly committed reviewed source.

Focused runner/worker-guard verification now passes 71 tests, including real-shape
positive fixtures and negative changed-ARN/template/source/DirectModification/
replacement/target/duplicate/unplanned-parent cases. Ruff/format and mypy pass.
