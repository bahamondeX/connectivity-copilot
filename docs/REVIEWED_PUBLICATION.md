# Reviewed source publication and maintenance release

## Publication boundary

This release starts from remote main `ee36f175` and preserves its files/history.
The integrated source was copied into a clean publication branch. Twenty-six
private operational receipts were excluded without publishing the local worktree
history. The originals remain in the operator workspace. `docs/evidence/README.md`
explains historical receipt references; tools must fail closed when a required
private input is absent. README/status were corrected and private email/path text
removed from the published documentation. No GitHub Actions workflow is included.

A tracked-source credential-pattern scan found only explicit offline test
credentials (`localtest`, `offline-test`); no live credential patterns were found.
This is not a claim that pattern scans can prove absence of every possible secret.
The backup tool now includes HEAD ancestry only, not all local branches/tags, and
rejects private evidence paths anywhere in that ancestry before AWS operations.

## Confirmed corrections

- HTTP headers and body reads now enforce the absolute probe deadline on every
  socket receive, preventing a slow peer from extending the observation indefinitely.
  TLS certificate verification, destination restrictions and payload limits remain.
- Proxy ingestion reloads the job after obtaining its execution lease. Concurrent
  delivery cannot use an obsolete pending snapshot to repeat budget reservations.
- Selective artifact reconciliation can target only TenantApi and TenantWorker;
  per-resource version pins leave the dispatcher/tool/maintenance/agent unchanged.
- Dependency-directory symlinks are ignored along with ordinary node_modules.

## Deployment scope and rollback

Only the code locations of the active TenantApi and TenantWorker are eligible for
this maintenance deployment. Current concurrency is respectively3 and1; the
worker's existing SQS mapping is Enabled. No role, environment, identity provider,
schedule, route, schema, stored data or concurrency is part of the change.
The shared proxy and the retained canaries remain inactive.

The previous version-pinned Lambda artifact's full local SHA256 matches the live
API/worker code hash and the exact S3 version checksum. New and previous packages
have byte-identical dependencies. Only the reviewed first-party helpers differ;
no files are removed. The rollback template restores only the two old Code
properties; it must pass the same strict selected-resource guard. Offline Linux
import smoke and local regression tests precede activation. No production data
migration or account creation is needed.

Authentication checks are anonymous only: native login/signup and Google redirect
correctly with PKCE, state and nonce; private routes deny anonymous access. Fresh
email confirmation and full Google linking are not claimed, and the existing
Google test audience is unchanged. The earlier successful synthetic canary remains
a separate bounded correctness result, not ongoing throughput evidence.
