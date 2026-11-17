> Current follow-up: [approved retention and Google test-user update](PHASE_2_FOLLOWUP.md) supersedes the earlier pending-retention/test-user statements below. [Full execution roadmap](ROADMAP.md).

# Phase 2 — private production deployed; Google and confirmation flow pending

Verified 2026-11-16, account 414135856271/us-east-1. This report supersedes earlier incomplete checkpoints. No later phase, GitHub Actions, proxy changes, OpenSearch or backfill was started.

## Published and verified

Production: https://connectivity.oscarbahamonde.com . Vercel deployment `dpl_GoZpaXtSvAgUKHRG2gJyh2jC81be`, target production, READY, custom domain assigned. Landing, login, illustrative demo and privacy return200. An anonymous dashboard redirects to login; the private BFF returns401. Browser inspection reached the actual Cognito login with production callback and S256 PKCE. This is **not** evidence of completing a real Hosted UI callback, email confirmation or Google login.

All four project stacks are UPDATE_COMPLETE. Cognito pool `us-east-1_2qsSljHrN`, public PKCE client `10fh6ou4al64f1p25qsp93rf2h`, domain `https://connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com`. Public self-registration requires email confirmation; password recovery and optional TOTP are configured. QA accounts were administratively confirmed without sending email, so delivery remains unverified.

The new dispatcher is ENABLED every five minutes. Legacy probe/analysis schedules are DISABLED and legacy collector reserved concurrency is0. Retention maintenance is DISABLED. The four former public data routes and `/v1/*` use the existing Cognito JWT authorizer and private tenant integration; anonymous overview/diagnosis/agent/measurements all returned401. `/health` remains public 200. No new runtime or replacement data resource was created.

Existing AgentCore DEFAULT **version9 READY**, with `REQUIRE_TENANT_SERVICE_CONTEXT=1`. Its LangGraph/Bedrock path accepts only KMS-signed, short-lived tenant context; tool identity and SQL filters come from server state, never the model. LangSmith tracing is off. Three DynamoDB tables are encrypted/on-demand with 7-day PITR; durable SQS jobs have bounded retries and a DLQ. Common hooks/tenant Lambda artifact SHA256 `67339e2cdfcef8d666ca4cb227b70f7d4d7ab952c8afc4e7ed9dc2c8e250df9c`; ARM agent artifact SHA256 `79ef1e3b73503978cb43319e824cb692aa36d79374fefae4825686a0bd5cb27f`. Old functions retain their original artifact.

## Preserved history and actual tests

The old pipeline was paused and fenced for its full180-second Lambda timeout plus5seconds; unfinished MERGEs into only the exact legacy table were checked before final copying. The final idempotent MERGE preserved **422 source rows,422 matching tenant rows,0 missing IDs** at cutoff `2026-11-16T23:20:52.564Z`. The source table was not edited or deleted. Owner sub `64f864b8-2091-708a-e408-35a7e08e8678` and stable two host UUIDs are recorded in the cutover receipt. Source count query `89b1d3dc-cde3-4867-903c-8d54400b5b9f`; final merge `89faf410-bdd9-4e83-a875-65ed32aaad7d`; missing-ID query `7b790f97-88f6-4603-a211-cab0f3c05b07`.

The new `tenant_measurements` is real Icebergv2/Parquet/ZSTD, registered in Glue, partitioned by day(observed_at),user_id. API/tools cannot choose arbitrary SQL or another user's query. Actual disposable-user tests passed:

- 29 real-JWT API checks: anonymous/unconfirmed401, foreign CRUD/evidence404, nonadmin403, metadata SSRF/injected tenant422, own CRUD successful and deleted sessions rejected. Receipt: `evidence/phase2-staging-api.json`.
- Two new users each produced one passive owner-authorized HTTPS measurement through SQS→worker→Iceberg/Athena. REST and signed-tool cross-user reads were denied. A real signed AgentCore/NovaLite call cited **the same query**, `f99c839e-dfeb-4d19-97e6-38881d983a69`, with one sample.
- Through the production domain, both valid QA sessions got their own BFF overview200/dashboard200, foreign evidence404 and cross-origin logout403. These sessions used real SDK-issued JWTs in memory; they did **not** test the Hosted UI authorization-code callback. Both disposable account purge jobs were awaited and completed; no email was sent to invented addresses.
- HTTP checks verified secure HttpOnly flow cookies, exact callback, PKCE, forged-state rejection, anonymous denial and Google503 while disabled. No Vercel error/fatal log groups were returned for the deployed release in the inspected10-minute window; that is a limited observation, not a zero-error guarantee.
- 182 Python tests,3 Node security tests, Ruff and mypy passed; Nuxt4.6.4 production builds passed locally and in Vercel. The final changes after the real integration test only make its receipt print after cleanup and update documentation.

The real scheduled owner run subsequently produced **424 owner-scoped samples** (422 migrated plus two new passive measurements), query `032b1527-32b3-492a-9e5e-bf84e09e612b`, at `2026-11-16T23:22:59.967322Z`. Both host records remained unverified; no ownership state was fabricated. Receipt: `evidence/phase2-owner-scheduler.json`.

Evidence: `evidence/phase2-live-state.json`, `phase2-cutover.json`, `phase2-production-http.json`, `phase2-production-worker-agent.json`; deployed source hashes in `deployed-source-manifest.json`. QA script: `scripts/verify_tenant_workers.py --verify-production-web` (creates only disposable users, two passive requests and one model call, then cleans up).

## Google: exact pending state

One web client was created in isolated project `connectivity-copilot-20261116` after the owner explicitly accepted the Google API Services User Data Policy and authorized client creation. Client ID `893590220125-sb3dp70jlfnjtboacu5bdejn11m1bcoj.apps.googleusercontent.com`; sole return `https://connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com/oauth2/idpresponse`, no JavaScript origins, scopes openid/email/profile only. Do not create another client or rotate its secret.

The new JSON download is pending the existing browser approval “Allow download from https://console.cloud.google.com?”. No file path was returned. The fresh credential was not printed or copied; Secrets Manager metadata still shows **no secret version**, and no Cognito Google provider is enabled. Do not read the stored secret, clipboard or browser internals, scan Downloads, or bypass a denied browser protocol.

Saving `the designated owner email` as the sole Google test user was rejected by automatic approval review: client creation/scopes did not specifically approve that access change. The Add users dialog contains the proposed email but it is **not saved**; project remains Testing. Ask for this specific approval before saving. `scripts/upload_google_oauth.py` accepts only the freshly downloaded exact client configuration, writes directly to the existing secret, refuses an overwrite and never retrieves stored credentials. Source uses CloudFormation dynamic references.

Linking source handles Cognito's lowercased `google_` prefix. Only one CONFIRMED native Gmail plus Google's verified authoritative email can be auto-linked; unverified/ambiguous/different or third-party nonauthoritative email fails closed. Owner admin requires the verified owner email and signed admin group. Local tests cover these cases; **actual Google same-sub linking remains unverified**. Enable Google only after safe upload/provider deployment and a real owner login, then verify the existing owner sub is preserved.

## Retention and safe continuation

Five existing lifecycle rules were read back: tenant raw/evidence/cache30days, noncurrent1day; Athena outputs7days, noncurrent1day; tenant warehouse **noncurrent versions only**7 days. No rule expires current Iceberg files. New table snapshots are min1/max-age1day; vacuum is not an exact deletion SLA. DynamoDB PITR7days and job/control TTLs are separate. A user-initiated delete revokes access and queues scoped physical deletion; S3/Iceberg versions can remain until their separate expiry/vacuum.

The attempted extension to legacy raw/evidence/public30days (noncurrent1day), legacy warehouse noncurrent7days, and daily old-row cleanup was **rejected by automatic approval review** for lack of explicit user-authored approval of those deletion periods. It was **not executed**. The cutover was interrupted before tenant activation, revised and completed with **RetentionEnabled=false**. Maintenance remains DISABLED; do not turn it on or invoke it as a workaround. Existing lifecycle rules were preserved. The privacy page discloses that database-row and legacy-history expiration is still pending; no90-day aggregate table is implemented. In particular, complete deletion of the original owner's legacy history is pending that approved maintenance path.

To finish Phase2, obtain the narrow Google test-user permission and browser download approval; complete actual native email confirmation/recovery and Google login/linking; separately confirm the exact proposed retention periods before enabling daily cleanup/legacy lifecycle. DNS/file ownership proof for the two hosts remains unverified: prior target authorization is not fabricated proof. Workers use a single passive request until real proof; verified ownership permits only bounded same-host redirects and expires after30days. First-hop302 does not prove the final destination or an application journey. No pentesting/scanners are implemented.

Owner access: use email login and owner-controlled “Forgot your password?” recovery, or linked Google once verified. Bootstrap used a random unretained password; no known owner password was changed or exposed. Do not create a duplicate owner. Alarm/support/abuse contact configuration, real email delivery and complete browser login need verification. LLM prose remains fallible; Phase3 verifier was not started. Historical analysis viewing is not implemented; a new snapshot intentionally hides an analysis from a different query.

## Operation, rollback, backup and costs

Do not run historical deployment/scheduler scripts. `scripts/deploy.py` refuses the legacy deployment after TenantActive; staging commands refuse live cutover. The one-time `scripts/cutover_tenants.py` refuses a repeated activated migration. Future releases need a reviewed diff with no replacements/removals, matching source artifacts and preservation of private routing. Recovery must keep collector 0/old schedules off and never automatically reopen public data. Rolling back the frontend must retain authentication and the BFF; restoring Phase1 would expose an unusable public-data design and is not an acceptable automatic rollback. Retained source table and encrypted/versioned source bundles preserve repair options.

GitHub synchronization is manual and has **not** been done for this local release. Source backup uses `make backup`, full Git bundle plus tracked-source ZIP, SSE-KMS/versioning; no raw measurements, user credentials or Google JSON. Before cutover, commit`3c1189f61835fa8450366c0a1e9d2a1f41bad128` was backed up at`20261116T231016Z`; the final release receives a fresh backup after this report. See `.build/backups/latest.json` for exact final object versions and hashes. Restore must preserve deletion tombstones. No other project's services were changed.

Actual attributable AWS/Vercel invoice cost remains **unmeasured**. The core US$10–30/month planning target is an estimate, not a guarantee or invoice limit. Signing KMS key list base is about US$1/month plus asymmetric operations; secret list storage is US$0.40/month plus API requests (currently empty, verify billing). Existing backup/log KMS keys, storage/PITR, Athena, Lambda/SQS and model/runtime use are separate. Public pricing references: https://aws.amazon.com/kms/pricing/ , https://aws.amazon.com/secrets-manager/pricing/ , https://aws.amazon.com/cognito/pricing/ . Cognito Lite's10,000 MAU free quota is shared per account/organization. App counters reserve500microUSD/probe and10,000/analysis with500,000/user/day and750,000global/day; they do not cap the AWS invoice. Beta max 10 profiles,3 hosts each,min 300 s,2 analyses/day. Two enabled owner hosts imply17,280 passive probe jobs/month at5-minute intervals before pauses/quota rejection; that is a workload estimate, not an observed bill. No OpenSearch/backfill was enabled.

## Five-line status

1. PUBLISHED: native private UI/API, tenant workers, Iceberg/Athena and signed AgentCore9; old public data routes closed.
2. VERIFIED:422/422 historical rows, 0 missing IDs;182 Python+3 Node tests; real two-user BFF/data/agent isolation and disposable cleanup.
3. PENDING: real email confirmation/HostedUI callback, Google credential/provider/linking, and host DNS/file proof.
4. BLOCKED: explicit Google test-user permission/download approval and exact new deletion-policy approval; maintenance stays off.
5. COST/BACKUP: invoiceunknown, US$10–30/month estimate; final encrypted/versioned source backup follows; no later phase started.
