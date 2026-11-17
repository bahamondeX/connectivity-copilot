# Cauce: additive, inactive release plan

This increment prepares infrastructure and release checks. **Nothing was deployed or activated.**
The production demo, Google login, Cauce repository and existing stacks were not modified.

## Read-only observations

AWS account `414135856271`, region `us-east-1`, checked November 17, 2026:

- Existing stacks: ConnectivityCopilotRuntime, Identity, Tenants, Operations and Toolkit. None is recreated by this plan.
- HTTP API `vlmj7ea8uh` exists. Control table has the sparse `PendingJobs` GSI.
- Existing `connectivity-copilot` workgroup enforces Athena engine 3, a 100,000,000-byte query cutoff, SSE-S3 and `s3://connectivity-copilot-414135856271-us-east-1/athena-results/`.
- `GetTable(connectivity_copilot, proxy_events)` returned EntityNotFoundException. No proxy-prefixed Lambda functions or SQS queues were returned.

These are point-in-time observations. Repeat immediately before deployment; stop on conflicts.

## New stack and runtime contract

Pure builder: `infra/proxy_release.py`; intended stack name `ConnectivityCopilotProxy`.
The reviewed example is `infra/proxy/inactive.template.json`. **Its artifact SHA and version are placeholders; do not deploy the example.** Regenerate with the final build's content-addressed key and the actual uploaded S3 object VersionId.

| Resource | Name / contract | Initial state |
|---|---|---|
| Iceberg table | `connectivity_copilot.proxy_events` | New v2 table; no records |
| Table storage | Existing lake `/warehouse/proxy_events/` | Parquet, ZSTD |
| Partition transforms | day(observed_at), identity(user_id), identity(namespace_id) | Stable field IDs from ordered closed schema |
| Queue | `connectivity-copilot-proxy-jobs` | SSE-SQS; 5,400s visibility; 4-day message retention |
| DLQ | `connectivity-copilot-proxy-dlq` | SSE-SQS; 14 days; maxReceiveCount=5 |
| Ingest Lambda | `connectivity-copilot-proxy-ingest`, `proxy_runtime.ingest_handler` | Concurrency 0; 29s timeout |
| Dispatcher Lambda | `connectivity-copilot-proxy-dispatcher`, `proxy_runtime.dispatcher_handler` | Concurrency 0; disabled minute rule |
| Consumer Lambda | `connectivity-copilot-proxy-consumer`, `proxy_runtime.consumer_handler` | Concurrency 0; 900s timeout; disabled mapping |
| Purge Lambda | `connectivity-copilot-proxy-purge`, `proxy_runtime.purge_handler` | Concurrency 0; 900s timeout; disabled minute rule |
| Machine API integration | Existing HTTP API, new AWS_PROXY integration | **No public routes** |

All functions: Python 3.12, 512 MiB. All resources have Retain deletion/replacement policies.
There is no bucket, bucket policy, lifecycle, database, user pool, existing table, domain or existing function resource in the new stack.

Environment: `LAKE_BUCKET=connectivity-copilot-414135856271-us-east-1`,
`PROXY_WORKER_TIMEOUT_SECONDS=900`; dispatcher also receives `PROXY_JOBS_QUEUE_URL` from the new queue.
Management stays disabled. Queue messages contain only `{job_id: UUID}`.
Consumer mapping uses batch size 1 and ReportBatchItemFailures. Once verified, use concurrency 1 initially; visibility must remain at least six times the worker timeout.

## IAM workflow and boundaries

The source-derived baseline is reproducible with Autopilot 0.4.0:

```sh
DISABLE_IAM_POLICY_AUTOPILOT_TELEMETRY=true uvx iam-policy-autopilot@latest generate-policies \
  "$PWD/copilot/proxy_consumer.py" "$PWD/copilot/proxy_store.py" \
  "$PWD/copilot/proxy_retention.py" "$PWD/copilot/proxy_control.py" \
  "$PWD/copilot/tenant_store.py" "$PWD/deploy/proxy_runtime.py" \
  --account 414135856271 --region us-east-1 \
  --service-hints s3 dynamodb athena sqs --pretty
```

`infra/proxy/autopilot-baseline.json` is generated output, **not safe to attach alone**.
The plan retains that output for provenance but pairs every role with a distinct, mandatory permissions boundary. Only the intersection is effective. Boundary and SQL/platform permissions are independently checked against the AWS Service Authorization Reference, which is the supported exception to source-based generation. `infra/proxy/authorization-review.json` records 30 verified actions and reference versions.

Boundaries constrain exact project tables, PendingJobs index, function log groups, queue, workgroup, catalog/database/proxy_events table and S3 prefixes. No IAM, KMS, replication, Object Lambda, governance bypass, ACL, retention/legal-hold or arbitrary resource access survives the boundary. Ingest/dispatcher cannot execute Athena. Only the eraser can delete raw/evidence object versions. Consumer/purge can change current warehouse objects through the existing Athena service path; they cannot delete warehouse historical versions directly.

Athena SQL reads/writes require explicit catalog and storage permissions not inferred from StartQueryExecution. The plan includes GetDatabase/GetTable/GetPartitions/UpdateTable and narrowly scoped S3 access. Lambda's SQS poller and logging are also platform dependencies, separate from source SDK calls. Runtime user isolation still relies on server-owned namespace checks and fixed SQL; a shared service role does not implement per-user row security by itself.

Before applying, validate generated identity policies AND boundaries with IAM Access Analyzer, then simulate positive and negative action/resource pairs. Test actual negative access after creation while concurrency remains zero. Do not remove a boundary to work around an AccessDenied. Resource policies granting directly to session principals can bypass boundary implicit denials: verify there are no such grants for these new roles.

Existing `infra/tenant_services.py` changes are separate from the new stack:

- Tenant worker gains the explicitly requested ConditionCheckItem on users/hosts and GetWorkGroup on the single existing workgroup for baseline checks.
- Only when `ProxyManagementEnabled` is true: API and worker gain Query on control and ConditionCheckItem on users/hosts/control; API additionally gains GetObject/GetObjectVersion on proxy-evidence. API/worker receive `PROXY_MANAGEMENT_ENABLED=1` together.
- Leave the flag false until the new resources, IAM and namespace/erasure path have been verified. No proxy Athena access is added to the API.

These existing-role/feature-flag changes require their own narrowly reviewed change set. They deliberately fail the artifact-only guard below.

## Artifact-only release with TenantActive already true

Executable release: `scripts/release_artifacts.py` (no side effects on import).
After committing the reviewed source and building `.build/manifest.json`:

```sh
.venv/bin/python scripts/release_artifacts.py prepare --receipt .build/releases/reviewed-release.json
.venv/bin/python scripts/release_artifacts.py execute --receipt .build/releases/reviewed-release.json
```

`prepare` **does perform cloud writes when the operator runs it**: conditional immutable S3 uploads and creation of two UPDATE change sets; it never executes them. Both ZIPs must match their manifest SHA/key and first-party Git HEAD bytes from a clean checkout. Uploaded objects require versioning, AES256, SHA-256 checksums and full read-back hash verification. An existing content-addressed key is reused only after verifying its bytes and exact latest VersionId. Both Lambda and AgentCore artifacts are version-pinned; the [AgentCore S3Location schema supports VersionId](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-bedrockagentcore-runtime-s3location.html).

Receipts are atomically written with mode 0600 and record source commit, original/desired templates, their hashes, stack ID/LastUpdatedTime, exact change-set IDs, all-page change fingerprints and prior keys/VersionIds for rollback. A preexisting receipt is not overwritten by prepare; use a new filename after correcting a blocked preparation. Partial preparations record known uploads and change-set intents. The script does not automatically delete or execute abandoned change sets.

`execute` requires the same clean source commit, revalidates ZIPs/S3 versions, all saved hashes, live stack nonces, change-set availability and exact saved templates. It executes only the recorded IDs. AgentRuntime runs first; DEFAULT must be READY, match the runtime version, and serve the exact new bucket/key/VersionId before any tenant stack execution. An execution intent is persisted before the API call, allowing safe recovery of a lost execution ACK without starting a second change set. A stale tenant plan is rejected before modifying the agent. Once an execution has started, run execute again with the same receipt to resume; do not rebuild/change source meanwhile.

IAM/environment changes must finish before prepare. Their later application invalidates saved nonces, requiring a fresh preparation. Rollback is reviewable data in the receipt, not an automatic action. The script preserves Identity/auth hooks and does not activate proxy resources or change endpoint routing. If DEFAULT never follows the new runtime version, execution stops before tenants and reports the readiness timeout; investigate rather than bypassing it.

Local validation: 20 release tests passed using Moto versioned S3, paginated fake CloudFormation and a schema-correct fake AgentCore response, including immutable reuse, source/stack drift, lost execute ACK recovery and DEFAULT gating. No live prepare or execute was performed by this increment.

`scripts/active_release_guard.py` is an **offline library**, not a deployment command. It leaves the earlier staging guard intact.
Fetch fresh Original templates for ConnectivityCopilotTenants and ConnectivityCopilotRuntime; do not build an active release from an old configuration snapshot.
Call `artifact_template(stack, current, lambda_code, agent_code)` to clone each live template and replace only:

- Tenants: TenantApi, TenantWorker, TenantTool, TenantDispatcher and TenantMaintenance `Code`.
- Runtime: AgentRuntime S3 code artifact. Existing legacy Lambda artifacts and roles remain byte-for-byte equivalent.

Lambda code requires the exact lake bucket, a SHA-256 content-addressed ZIP key and actual S3ObjectVersion. Agent code uses the exact bucket, content-addressed Prefix and VersionId. Verify local ZIP hashes, uploaded content and object versions first; content-addressed keys must never be overwritten. Preserve a rollback manifest with previous artifact keys/versions and endpoint/runtime versions. Updating AgentCore code still requires observing readiness and verifying which runtime version the DEFAULT endpoint serves; a successful stack update alone is insufficient.

After creating change sets, collect **all pages** of ResourceChange entries and call `guard_active_release(stack, current, desired, changes)`. It rejects addition/removal, True/Conditional replacement, changed OAuth/environment/role settings, changed top-level parameters/outputs, and all non-artifact changes. Metadata-only changes are accepted only when resource properties remain identical. Deploy only the exact template hash returned in the receipt; recheck stack state immediately before executing.

CloudFormation can report Properties modifications for unchanged ARN references when function code changes. The artifact guard accepts only the closed graph observed in the real prepared change set:

- TenantApiIntegration.IntegrationUri → TenantApi.Arn, with its one exact derived detail.
- TenantScheduleRole.Policies[0].PolicyDocument.Statement[0].Resource → TenantDispatcher.Arn, and TenantMaintenanceScheduleRole at the same policy path → TenantMaintenance.Arn. Each scheduler role must be entirely raw-identical, retain its exact known RoleName, and have its own Modify/False entry with one Policies/Dynamic/ResourceAttribute/Never detail.
- TenantSchedule.Target.Arn/RoleArn → TenantDispatcher.Arn/TenantScheduleRole.Arn; TenantRetentionSchedule similarly → TenantMaintenance.Arn/TenantMaintenanceScheduleRole.Arn. Each schedule must be entirely raw-identical and carry exactly two distinct Target/Dynamic/ResourceAttribute/Never details. The role parent must itself have passed the preceding closed-graph validation.

The originating function must have a real artifact property change and its own Modify/False entry. Every nested reference must be the exact reviewed GetAtt path; no Ref/Sub or arbitrary resource traversal qualifies. DirectModification, unknown entities/sites, missing parent entries, missing/duplicate/extra details, edited role policies or trust, altered raw templates and replacements remain rejected. These CFN-reported IAM-role entries **do not authorize IAM identity changes or grant new permissions**: the complete role declaration and policy bytes must remain identical. No generic Scope=Properties allowance is introduced.

The local regression fixture contains only the relevant raw resources from the safely blocked artifact preparation receipt, with details matching the reported CFN shapes. Fifty focused release tests passed, including the complete graph and malicious/partial graph cases. No change set was executed while implementing this correction.

For the NEW proxy stack, `guard_changes(all_changes)` requires only Add actions on Proxy-prefixed logical IDs, with no replacement. Do not pass an update change set to its initial-creation mode.

## Safe progression and outstanding gates

1. Merge all source fixes, including nullable DML `varchar` compatibility; run combined CI and build final ZIPs. Preserve the demo and live OAuth configuration. **Release AgentRuntime first**, wait for readiness and verify DEFAULT serves the typed-report/language-capable version, then release the tenant API/worker artifact. The new worker sends a language field rejected by the older agent. Do not update auth-hook artifacts merely because a common ZIP was rebuilt; the artifact guard excludes the Identity stack.
2. Regenerate the inactive template with real artifact key/version. Recheck table/queue/function absence. Run schema/security checks and IAM review; prepare an isolated CREATE change set and validate every page before executing it.
3. Inspect actual Glue/Iceberg schema, field types/IDs, partition transforms, metadata location and S3 versioning. Run a scoped engine-3 MERGE/conflict/evidence canary and negative IAM tests using verified ownership. DuckDB is not this proof.
4. Verify account/host erasure hooks, index discovery, revocation and retained-query handling. Current logical erasure remains `awaiting_iceberg_rewrite_and_retention`; physical erasure needs verified rewrite plus snapshot/version reconciliation. No destructive lifecycle policy is included here.
5. Enable verified owner management in API and tenant worker together. Enable bounded worker concurrency/polling. Add ONLY exact POST `/v1/ingest/proxy-events` and `/v1/ingest/cauce-proposal` routes to the new integration; gateway authorization NONE is intentional only because machine bearer authorization is enforced inside the adapter. No wildcard machine route and no JWT authorizer on those two collector paths. Preserve existing owner JWT routes.
6. Verify real collector HTTPS ingestion → immutable evidence → Athena rows → owner API and dashboard; verify other users cannot read the evidence. Enable periodic rules after observing the canary; monitor DLQ, retries and Athena spend. Namespace creation must use a host whose ownership is actually verified; do not synthesize proof to unblock testing.

Root owns deployment and activation. None of these cloud mutations was executed by this increment.
No Hito B cost was incurred. Inactive functions and an empty queue/table do not establish a measured monthly bill; live polling, Athena and retained data require a usage-based estimate after canary.

## Validation performed

- 51 focused Python tests passed, including 13 new release/diff/security cases; Ruff and mypy passed (65 source files).
- `cfn-lint` accepted the generated CloudFormation template, including Glue OpenTableFormatInput Iceberg schema/partition properties.
- AWS `ValidateTemplate` accepted the compact 30,958-byte template and reported CAPABILITY_NAMED_IAM. This is syntax validation, not permission/runtime proof.
- cfn-guard is not installed; no cfn-guard run or CloudFormation change-set pre-deployment event check is claimed. Security assertions are covered by focused tests; account-level policy simulation and real engine-3 tests remain mandatory.

Official schema references: [IcebergInput](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-glue-table-iceberginput.html), [IcebergTableInput](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-glue-table-icebergtableinput.html), [IcebergStructField](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-glue-table-icebergstructfield.html), [IcebergPartitionField](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-glue-table-icebergpartitionfield.html).
