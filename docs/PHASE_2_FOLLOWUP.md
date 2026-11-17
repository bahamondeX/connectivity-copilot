> Latest verification: the owner explicitly approved the one-time manual operation on 2026-11-17 at 03:29:46 UTC. It executed once; all four Athena queries succeeded. The older blocked/pending-manual statements below are historical. See the completion section at the end.

# Phase 2 follow-up — 2026-11-17 UTC

This update supersedes the earlier pending-retention/test-user statements in the Phase2 handoff. The owner's specific approval covered the sole Google test user and the 30/1/7-day retention periods. The later full-scope instruction is recorded in the roadmap; it does not remove budget ceilings or mandatory confirmations.

## Completed and verified

- Google Cloud project `connectivity-copilot-20261116`: Audience now shows **1 user (1 test, 0 other)**, `the designated owner email`. The existing OAuth client/sole Cognito redirect was preserved. No second client or secret rotation was created.
- Nine exact S3 lifecycle rules were read back and compared with the approved source. Tenant and legacy raw/evidence/cache current objects expire after 30 days, their noncurrent versions after 1 day; Athena outputs 7 days/noncurrent 1 day; both warehouse prefixes have noncurrent-version expiry 7 days only. No rule expires CURRENT Iceberg files. Existing unrelated rules are preserved.
- `ConnectivityCopilotTenants` UPDATE_COMPLETE. The only functional CloudFormation change was `TenantRetentionSchedule.State=ENABLED`; the schedule runs `cron(0 4 * * ? *)`, 04:00 UTC / 23:00 America/Lima. Private routes, code, concurrency and other resources were preserved.
- Read-only Athena verification: 472 tenant rows, 422 source legacy rows, 0 rows older 30 days in either table at the recorded check. Queries: `c68970be-87bb-422b-919b-2129c5577ffd` and `71e9a566-64ee-486a-bb45-da19ae2ff8ed`. These are time-specific counts, not a frozen live total.
- Frontend privacy now describes the configured policy. Production Vercel deployment `dpl_4FJivfs9HrGSmSfib84RNZVVXi1M` is READY and assigned to connectivity.oscarbahamonde.com. Google login remains disabled.
- 182 Python tests, 3 Node security tests, Ruff/mypy and the Nuxt production build passed before publication. No backend Lambda source change was made; existing deployment artifact hashes remain unchanged.

## Not executed / remaining blockers

The attempt to manually invoke production maintenance DELETE/VACUUM was rejected by automatic approval review: it requires confirmation of that concrete manual permanent-deletion action immediately before execution. No manual invocation occurred; do not claim a successful cleanup run or retry indirectly. Configuration and eligible-row checks were verified using reads only. The existing recurring schedule implements the independently approved retention policy; its first actual run still needs observation.

Google's sole test user is saved, but the secret still has no Secrets Manager version and no Google Cognito provider exists (metadata-only checks). The existing one-time client-creation modal is in the original Chrome tab; old-tab browser handles report a disconnected debugger. Fresh Google console tabs work. Attempting the documented native Chrome fallback produced a pending user gate: **Allow Computer Use to use "Google Chrome"?** (`crimson-tooth-50724119`). The earlier **Allow download from https://console.cloud.google.com?** gate also has no confirmed receipt. Do not infer gate completion from chat consent, retrieve secret values, inspect clipboard/browser internals, scan Downloads or create/rotate a substitute credential. The owner must accept the actual UI gate before the original one-time download can continue.

Real native email confirmation/HostedUI callback and Google login/linking remain unverified. The two original host ownership proofs are still unverified; only passive probes run. No later phase is declared implemented by this follow-up.

## Five-line status

1. DONE: sole Google test user saved; nine retention rules and daily schedule enabled/read back.
2. TESTED:182 Python+3Node, Nuxt build; two read-only Athena count/expiry queries and schedule-only deployment guard.
3. DEPLOYED: private application remains available; updated privacy published; backend artifact unchanged.
4. BLOCKED: native Chrome/download UI gate, real Google/native confirmation; manual cleanup was not run after review rejection.
5. COST: attributed invoice remains unknown; no OpenSearch/backfill/new always-on service enabled; source backup follows the final commit.

## Read-only IAM verification

A principal-policy simulation returned explicitDeny attributed to AWS Organizations, including for allowed warehouse paths, even with region/TLS context. No organizational or role policy was changed. This simulation is not used as a successful IAM check. AWS notes that simulation can differ from live behavior: https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html .

A separate real read-only Lambda check then used the existing maintenance role: both current Iceberg metadata GETs succeeded and GET of the existing artifact outside its prefix returned AccessDenied. Response bodies were closed without being read. The disposable Lambda was removed in finally. No lake write/delete or production maintenance invocation occurred. Receipt: `evidence/phase2-retention-live-read-iam.json`; reproducible QA script: `scripts/verify_retention_read_iam.py`. Write/delete/VACUUM execution remains unverified; the live read check does not prove those actions.

## Prepared concrete manual check

`scripts/verify_retention_operation.py` defaults to read-only counts. Its separate `--execute-approved-cleanup` flag is reserved for a fresh explicit confirmation of ONE invocation of `connectivity-copilot-tenant-maintenance`: the two fixed Connectivity Iceberg tables, rows older 30 days, then VACUUM according to their existing snapshot policy. It refuses a deleted owner, a mismatched migration owner and unreviewed Lambda artifact hash. The flag was NOT run. Three new guard tests verify that default mode never requests a Lambda client and that deleted-owner/unreviewed-code cases cannot invoke it. Final local quality check: 185 Python tests +3 Node tests, Ruff/format and mypy passed.

## Manual operation completed — 2026-11-17 UTC

The exact owner approval was verified in the conversation before execution. The reviewed script checked account 414135856271/assumed role, active original owner, migration marker, configured retention, deployed artifact hash and handler before invoking the existing maintenance Lambda once.

- `retention_delete_query_id`: `b7d92647-92c6-4282-977a-67a4c396b96f`, SUCCEEDED.
- `vacuum_query_id`: `15431f7b-fed6-46b6-a452-a7bb5405153e`, SUCCEEDED.
- `legacy_delete_query_id`: `5786f1fe-fbf0-4f0d-8bca-716a61845400`, SUCCEEDED.
- `legacy_vacuum_query_id`: `2be5dde7-5d6b-4bfa-9d47-4f842c1ee9eb`, SUCCEEDED.

Counts before/after: 484/484 tenant rows, 422/422 legacy rows; 0 rows older 30 days. The check verified the operation and preserved visible history; it does not claim that expired rows were deleted when none existed. Receipt: `evidence/phase2-manual-retention-operation.json`. Real maintenance success supersedes the earlier inconclusive organization-policy simulation for this executed operation.

Google remains disabled. A fresh browser inventory no longer contained the original Google project tabs or one-time secret modal. The existing client still exists with its sole Cognito return; its details page explicitly states that an existing secret cannot be viewed/downloaded again. It offers Add client secret, which has NOT been clicked. Google documentation: https://developers.google.com/identity/protocols/oauth2/web-server#creatingcred . If the original JSON survives, obtain only its exact local path and use the existing opaque uploader. Otherwise a human must perform the credential-change step; do not create/rotate credentials through an alternate route or print a secret. No Google login/linking success is claimed.

Five-line update: manual operation executed/verified once; 484/484 and 422/422 preserved; private app unchanged; Google awaits original JSON or human credential replacement; invoice attribution remains unknown and no OpenSearch/backfill enabled.
