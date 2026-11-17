# Reconcile CDK after the guarded worker IAM change

`WorkerBaselineEnabled` is a local IaC switch. It is **not enabled by this change**, and this increment makes no AWS calls or deployments.

With the switch absent/false, TenantWorkerRole renders the original approved `TenantResources` inline identity exactly, without the earlier handwritten GetWorkGroup/ConditionCheckItem additions. No baseline boundary is created. This preserves the declared pre-apply state; do not use that state for a deployment after the guarded IAM delta has been applied.

After the IAM-only change has been successfully applied and verified, set `WorkerBaselineEnabled=true` in the project configuration before the next full CDK synth. The constructor then uses `infra/worker_baseline.py`, which delegates to the same `worker_iam_guard.desired_template` planner used for the reviewed IAM delta. `load_inputs` verifies generated baseline, approved role, authorization review, runtime source and SDK hashes. No new identity policy is handwritten, and the generated document is not edited.

Before replacing its role properties, the constructor compares the normally rendered pre-baseline role properties against the exact approved original. Any base role/trust/policy drift raises `worker_base_identity_drift_requires_review`; it is not silently overwritten. The resulting logical IDs and properties match the planner:

- `TenantWorkerRole`: original trust and TenantResources preserved; unedited AutopilotGeneratedBaseline appended; PermissionsBoundary refers to TenantWorkerBaselineBoundary.
- `TenantWorkerBaselineBoundary`: exact planner-managed policy name, description and document. Its lifecycle intentionally matches the reviewed IAM plan, which adds no DeletionPolicy or UpdateReplacePolicy. No extra Retain lifecycle delta is introduced here. The existing worker role retains its original Retain policies.

`WorkerBaselineEnabled` and `ProxyManagementEnabled` cannot be combined by this reviewed increment. The baseline approval does not cover future proxy role permissions; those require a separately reviewed plan. Existing `McpEnabled` behavior is preserved independently. No artifact, auth-hook, OAuth, API route, queue, schedule, collection flag or proxy activation changes are made.

Tests synthesize the actual CDK constructs locally and compare the two resources byte-for-byte to the IAM planner output. They also compare every other resource before/after the flag, verify exact preflag identity, reject identity drift/proxy activation and reject tampered provenance inputs. **31 focused CDK/IAM tests passed**. Ruff and mypy also passed.

CDK reports schema warning E3510 for the unedited generated PolicyDocument `Id: IamPolicyAutopilot`. This warning was observed and reported, not suppressed or removed from the generated document. Deployment still requires the IAM workflow's Access Analyzer/simulation and exact reviewed change-set validation; local synthesis is not proof that AWS accepted or applied that policy.

Artifact-only deployments remain separate and must be prepared after all IAM/environment changes, since those updates invalidate saved stack nonces. A later full synth still requires a complete production diff; this reconciliation aligns only the worker role and baseline boundary with the approved IAM plan, not unrelated configuration/artifact drift.
