# Current Phase 2 operations

[Phase 2 handoff](PHASE_2_HANDOFF.md) is authoritative. Legacy schedules must stay off and public data routes must stay private. Daily retention is disabled pending specific approval. Do not execute the historical Phase 1 deployment, collector invocation or scheduler-enabling commands below after tenant cutover. The source deployment command has a live-tenant guard.

## Historical runbook

# Local operation — Phase 1

Run from the repository root. Use AWS CLI login/SSO or an assumed role in account 414135856271, us-east-1; no static keys or GitHub credentials are required. Never paste keys or OAuth secrets into chat or source.

1. `make setup` installs pinned local Python tooling and CDK CLI. `make hooks` enables the pre-push gate. `make ci` is offline/unit validation, with mocked AWS; it does not prove cloud behavior.
2. One-time bootstrap (already executed for this account): `COPILOT_IMPORT=1 JSII_RUNTIME_PACKAGE_CACHE=disabled PATH="$PWD/.venv/bin:$PATH" infra/node_modules/.bin/cdk bootstrap aws://414135856271/us-east-1 --qualifier ccopilot --toolkit-stack-name ConnectivityCopilotToolkit --template infra/bootstrap.yaml`.
3. One-time adoption (already executed): `COPILOT_IMPORT=1 JSII_RUNTIME_PACKAGE_CACHE=disabled .venv/bin/python scripts/adopt.py`. Imports only the exact inventory in `infra/cdk/baseline.json`; no resource recreation. Detect drift before applying changes. All adopted resources retain data on removal and stack termination protection is enabled.
4. Commit reviewed changes, then `make deploy`. It runs CI, builds pinned platform-specific ZIPs, uploads them, synthesizes CDK, checks change sets and rejects removal/replacement, pauses only the two Connectivity schedules, adds missing Iceberg columns, executes `cdk deploy`, waits for AgentCore READY, performs one owner-only collect and one bounded analysis, then runs `make backup`. Schedule states are restored in `finally`. A failed deployment does not authorize a destructive retry; inspect stack events and fix the specific issue. SDK login requires botocore[crt] (included).
5. `PYTHONPATH=.:deploy AWS_DEFAULT_REGION=us-east-1 .venv/bin/python scripts/verify_iam.py` verifies simulated write/read denials and performs a live forbidden GET under each actual role using a temporary Lambda. It deletes the test function in `finally`, reuses existing project log groups, never reads response bodies and never writes outside-prefix data.
6. `make frontend` builds Nuxt locally. Use the validated npm11.20.0 (pinned by make frontend and the Vercel install command). Publish source files with frontend/ path prefixes through the connected Vercel deployment API to existing project `prj_J3GI6UcSfKkiLoLrUEycpUJAbW5v`, team `team_Uh5rQpSSvJP0ncjAS5Vn2zrM`; no Git integration. Check `/overview` first. Retain the previous Vercel deployment ID for rollback. AWS `make deploy` does not silently claim to have deployed Vercel.
7. `make backup` creates a verified `git bundle --all` and `git archive HEAD` ZIP in the private versioned KMS bucket. Only committed source is included. Latest receipt is `.build/backups/latest.json`. Restore to an isolated directory: download a version, verify SHA256 from receipt, `git clone <file.bundle> restored`. Do not restore over a live repository or data lake.

## Rollback and pause

- Before updating, retain `.build/manifest.json` and the checked change-set receipt plus `infra/cdk/baseline.json`. The baseline preserves pre-Phase-1 role policies and artifact keys. CloudFormation automatically rolls back failed updates; retained lake/catalog/API/schedules are outside the adopted stack.
- For application rollback, pause the two Connectivity schedules, restore the previous manifest and policies through a reviewed commit, run CI/CDK diff, then deploy. Keep added Iceberg columns: old collectors insert their original columns and historical queries remain compatible. Do not drop/recreate the table or delete current data/metadata files. Restore the matching earlier Vercel deployment if needed.
- Emergency cost stop: disable `connectivity-probes` and `connectivity-analysis` in Scheduler group `connectivity-copilot` (copy full current parameters on update). This stops periodic collection/model invocation, not existing storage/KMS charges or in-flight executions. The public API serves cached results without model calls; freshness becomes stale. Re-enable only these schedules to resume.
- OpenSearch, backfill and CodeBuild are OFF. Do not start them in Phase 1. Their future switches and budget ceilings must exist before trial resources are enabled.

## Explicit pending items

Administrator, alarm and abuse email values remain placeholders. No notification delivery is claimed. Budget delivery at 50/80/100% awaits a real destination; Phase 1 does not enable costly trials. Google OAuth setup and Cognito managed-domain redirect URIs depend on the actual Phase 2 pool/client/domain; document exact values then. User will load Google Client Secret directly into Secrets Manager; password login must function independently. Proxy integration remains a later versioned contract with its separate repository untouched.

### Scheduler resume correction

The first Phase 1 deployment updated both stacks, collected four real rows, ran AgentCore with the same query ID and wrote the encrypted backup successfully. The command then failed while re-enabling a rate schedule because its old StartDate was more than five minutes in the past. The local deploy helper now omits only past StartDate when enabling; future starts are preserved. Both schedules were restored and regression tests cover this case. Re-enabling re-anchors the rate cadence; the configured 5/15 minute intervals and scheduled-time-based identity are unchanged. `.build/schedules-before.json` is the recovery receipt for the states captured by subsequent deployments.

CDK version reporting is disabled. The preflight gate allows removal only of `AWS::CDK::Metadata` (a stateless telemetry marker inserted by the first CLI deploy); all other removals and possible replacements remain forbidden. This exception is covered by a negative S3-removal test. A preflight rejection before the schedule pause leaves collection untouched.

## Phase 2 identity / blocked deployment checkpoint

Use `docs/PHASE_2_HANDOFF.md` before proceeding. Identity is deployed; tenant API/UI/agent/cutover are not. `make deploy-phase2-staged` is deliberately isolated and refuses active schedule/agent flags. It requires a freshly built artifact pinned in `infra/auth-config.json`, matching source ZIP, clean commits and temporary AWS credentials. Do not substitute the Phase1 `make deploy`.

Google setup: use only isolated project connectivity-copilot-20261116, app Connectivity Copilot, External audience, owner/support/contact the designated owner email, basic openid/email/profile. Obtain action-time confirmation before accepting User Data Policy or creating new OAuth credentials. Web client redirect is exactly `https://connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com/oauth2/idpresponse`; optional JavaScript origin is the Cognito domain. No other project/client should be changed. Upload newly downloaded client_id/client_secret opaquely into the existing Google secret; do not fetch or print its value. Use CloudFormation dynamic references when adding Google IdP, map email/email_verified and verify app-client mapped-attribute permissions. Keep Google disabled until actual sign-in and same-email/unverified/different-user tests pass. Google does not automatically merge Cognito users.

Native registration must continue requiring the actual email code. Cognito default sending has a small daily quota; verify account quota and delivery before relying on production volume. Switch to an explicitly verified SES sender/domain when necessary; do not invent support/alarm addresses or assert that a message arrived. Official guidance: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-email.html and https://docs.aws.amazon.com/cognito/latest/developerguide/quotas.html .
