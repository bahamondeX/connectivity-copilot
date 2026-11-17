# Proxy Glue creation failure and local correction

The authorized inactive CREATE on 2026-11-17 failed at `ProxyEventsTable` with:
`Table metadata is expected only via TableInput or via IcebergTableInput inside OpenTableFormatInput`.
CloudFormation began rollback. No activation was attempted.

The template supplied both `TableInput` (Name/TableType) and the full
`OpenTableFormatInput.IcebergInput.IcebergTableInput`. JSON-schema validation
accepted that shape, but Glue rejected its semantic conflict. The local correction
uses the current CloudFormation **top-level `Name: proxy_events`**, removes
`TableInput`, and keeps the complete Iceberg schema, partition spec, format and
location unchanged. Do not rename the CFN key to `CreateIcebergTableInput`: that
is the Glue API spelling, not CloudFormation's property name.

Sources verified during diagnosis:
- [AWS::Glue::Table](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-glue-table.html)
  documents top-level Name and optional TableInput.
- [Glue CreateTable](https://docs.aws.amazon.com/glue/latest/webapi/API_CreateTable.html)
  documents the corresponding API shape.

Regression assertions require Name at top level and absence of TableInput. The
fake CFN resource-name resolver now matches that property. The corrected resource
passes the actual regional AWS::Glue::Table JSON schema previously fetched read-only.
This is a local correction, **not proof of successful service creation**.

## Recovery must not replay CREATE blindly

The existing receipt is an executed, failed plan, not a successful release. Preserve
it unchanged. Main and its source pin remain unchanged; this correction lives on
an isolated review branch. No new change set or cloud update was performed for it.

Initial readback during rollback showed nine retained resources: four IAM managed
boundaries, four log groups, and the private SSE-SQS DLQ. All were DELETE_SKIPPED.
DLQ counts read zero visible/in-flight. Lambda list showed no proxy functions;
API routes were unchanged, with no proxy ingest route. These are timestamped
observations, not a guarantee against subsequent changes. Final rollback state
must be checked again before planning recovery.

The existing CREATE-only runner deliberately rejects an existing stack and named
resource collisions. It cannot safely resume this failed deployment by changing
its source or receipt. Do not disable those checks. Before any recovery execution:

1. Confirm terminal rollback state and inventory every retained physical resource,
   ownership, attachment/policy state, and any Glue table or S3 metadata side effect.
2. Review a distinct recovery plan that reconciles those resources without deleting
   user data or expanding permissions. Evaluate CloudFormation resource-import
   compatibility and stack-state restrictions; do not assume import/update works.
3. Preserve original receipts and bind a new reviewed plan to the corrected source,
   resource inventory and immutable artifact. No silent adoption or fresh CREATE
   under a different name to bypass collisions.
4. Obtain any approval needed for the concrete recovery action. Deletion, policy
   replacement, activation and public routing are not part of this local fix.
5. Re-run all inactive readbacks after a successful recovery. The local canary lab
   does not establish deployment success or authorize activation.

Final readback in this recovery session: stack reached **ROLLBACK_COMPLETE**.
`GetTable` returned EntityNotFoundException; the owned warehouse/proxy_events/
prefix listed zero keys (not truncated). All four retained managed policies had
AttachmentCount=0 and PermissionsBoundaryUsageCount=0. No deletion or new change
set was executed. Full local CI passes: 619 Python tests, 8 skipped, 18 frontend
tests; Ruff and mypy pass. These checks leave live recreation unverified.

## Physical inventory correction and concrete no-delete option

A deeper service-level read supersedes the initial CFN inventory: the four log
groups marked DELETE_SKIPPED do **not** exist (`DescribeLogGroups` returned none).
Only **five** physical retained resources were verified: four managed IAM boundary
policies with exact reviewed documents and zero attachment/boundary uses, and one
DLQ with 14-day retention, SSE-SQS, no access/redrive policy and zero visible,
in-flight or delayed messages. CFN historical records alone are insufficient.

AWS documents that ROLLBACK_COMPLETE permits only delete, so in-place Update or
Import is not a recovery route. All three resource types support import, and the
actual GetTemplateSummary returned PolicyArn, LogGroupName and QueueUrl as import
identifiers. However, DescribeStackResources still resolves the actual retained
physical identifiers to the failed stack. Import into another stack must not be
assumed possible while association remains; no IMPORT preview was created.
Sources: [stack states](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/view-stack-events.html),
[import validation](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/import-resources-manually.html),
[supported types](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/resource-import-supported-resources.html).

A concrete **no-delete, no-import** alternative is a separately reviewed
`ConnectivityCopilotProxyRecovery` stack containing only the **21 missing resources**.
It references the four existing boundary ARNs and DLQ ARN literally; it does not
recreate, modify or claim ownership of them. The old stack is left untouched.
The four absent log groups are created with their original retention; existing
Lambda DependsOn relationships to those newly created logs remain intact.
The combined physical resource set is still the original 26, not duplicate fleets.
Tradeoff: five external dependencies remain outside the new stack's lifecycle and
must be checked independently before every future update. This is an explicit
split-stack design, not a way to bypass the CREATE-only runner's collision guards.

`scripts/plan_proxy_recovery.py` is a **pure local review planner**, not a deployment
runner or complete security validator. It requires the observed five-resource
inventory and four-log absence, rejects activation flags and old Glue shape, removes
only the five retained definitions, and resolves their existing references. Its
input assertions are not authenticated evidence. The generated illustrative plan
still contains the committed placeholder Code pins; it is not deployable until a
reviewed runner binds the actual immutable artifact and verifies every property.

Before preparing any cloud change set: implement a dedicated runner binding source,
artifact, readback inventory and original stack identity; verify no collisions for
all 21 additions; re-run full IAM review for policies plus existing boundaries;
require exact Add-only 21-resource change set; preserve concurrency=0, disabled rules
and mapping, no route; perform composite post-deploy verification against new stack
and the five external resources. Existing apply_inactive_proxy.py must not be used
unchanged: it expects all 26 resources owned by one CREATE_COMPLETE stack.

Permissions needed: existing CloudFormation create/execute/describe and resource
creation/read privileges for those 21 types, IAM named-role creation and PassRole
for the four reviewed roles, and reading existing policy versions/queue settings.
No policy-version modification, deletion, import, attachment to third-party roles,
new credentials or Hito B permissions are needed. Effective IAM/SCP permission for
the new stack name has not been proven; do not expand grants on denial.

Incremental cost model is unchanged from the original inactive plan: no Lambda
invocations, SQS polling, enabled schedules, new KMS keys or provisioned compute.
The five reused resources avoid duplication. Metadata/control API/storage charges
may accrue; $0.10/month remains a planning margin, not a measured or enforced cap.
The current five unused/empty retained resources have no workload activity observed.

Required owner approval before execution: explicitly approve creation of the new
21-resource **inactive** recovery stack, reusing the four exact boundaries and DLQ
without modifying them, leaving the failed stack intact and accepting split lifecycle.
No activation, cleanup/deletion, public route, paid analysis, OpenSearch or backfill
is included. An alternative that deletes only the failed stack shell then imports
resources would need separate review/approval and archival of state; it has not been
prepared or executed and is not part of this no-delete proposal.

## Dedicated preflight runner, no cloud execution

`audit_proxy_recovery.py` adds read-only `audit` and `check` operations. No audit
was run against AWS during this implementation. Tests use fake clients only.
The executable interface cannot create or execute a change set. `execute()` rejects
unconditionally until composite post-deployment readback and authorization are
reviewed. This is a dedicated **preflight runner**, not a completed deploy runner.

It verifies STS account/region, the exact failed stack ARN/state and historical
26-resource template; the new stack must be absent. It reads actual policy documents,
IDs and default versions twice, prohibits any existing uses, and rechecks the DLQ
identity, timestamps, retention, encryption, absent policies and all three zero counts.
It verifies missing roles/functions/logs/jobs queue/rules/table and empty S3 metadata
prefix. AccessDenied is never interpreted as absence. Paginations have finite bounds.
Routes and enforced Athena engine/scan cap are checked; no query is executed.

Source tree and immutable local/remote Lambda artifact are verified through the
existing release verifier. The reviewed 26-resource template produces the 21-resource
split plan and existing 100-case IAM review. Before/after snapshots and source hashes
must match. Exclusive private receipts bind source, artifact, exact template and
observed external state. Check redoes all verification and rejects drift. The status
is `audited_not_prepared`, never deployed. Failed audit leaves a marker; it is not
silently resumed. The offline change guard accepts only all 21 Add actions with exact
types/template, no omitted/duplicated/foreign/Modify/Remove/Replace changes.

Limits: observations are not atomic across AWS, queue counts are approximate, and a
read-only preflight cannot reserve names or prove effective future IAM/SCP grants.
A future apply implementation needs immediate repeated guards, fresh named change-set
review, stable execution token, composite ownership/readback, and crash recovery.
No approval or receipt can substitute for those checks; this increment leaves apply
disabled rather than declaring an unimplemented safe deployment path complete.

## Authorized dedicated apply path (subsequent increment)

`apply_proxy_recovery.py` now supplies separate `prepare` and `execute` commands for
this exact split topology. This supersedes the earlier statement that no apply
implementation exists; the read-only audit CLI still never applies changes.

Prepare uses the complete audit twice around review, binds the immutable artifact,
source, five dependency identities/hashes, original failed-stack ARN and exact
21-resource template into a private receipt, then creates a CREATE-only change set.
Unknown/extra/missing/replaced/modified resources fail closed. A prepared preview
must remain REVIEW_IN_PROGRESS with the exact nonce. No existing stack is updated,
and no import/delete API is implemented. Lost prepare ACK requires manual inspection,
not a new CREATE attempt.

Execute reloads all pins, re-verifies the local/remote artifact and full IAM matrix,
checks every change page and exact template, repeats absence/dependency checks before
execution, journals a deterministic execution token, and enables rollback. A lost
execute ACK or polling timeout resumes only the same receipt/change set. Rollback or
any non-CREATE_COMPLETE terminal state fails, never silently starts a replacement.

Composite readback verifies exactly 21 owned resources with correct types/physical
names and CREATE_COMPLETE states; adds only the five reviewed external identities;
checks the four Lambdas' code/configuration and concurrency zero, exact role trust,
inline policies and boundaries, empty encrypted queues, disabled schedules/mapping,
no ingest route, empty logs/14-day retention, and empty Iceberg v2 metadata with the
reviewed schema/partition spec. It confirms the old stack is untouched; policy IDs
and versions unchanged, with each boundary used only by its one reviewed new role;
and the DLQ timestamps/security configuration unchanged. Any mismatch leaves the
receipt executing/incomplete for inspection rather than claiming success.

All tests for this implementation use local fake AWS services. The runner cannot
protect against a concurrent external actor after final readback; there is no global
AWS transaction. IAM custom-policy simulation does not prove live tenant isolation.
Successful infrastructure creation is not permission to activate traffic or run a
canary, model, OpenSearch, backfill or destructive cleanup.
