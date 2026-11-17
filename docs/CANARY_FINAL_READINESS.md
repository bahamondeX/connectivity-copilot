# Canary: evidence before the interview

## Demonstrable now

- Local one-event test exercises the real consumer through conflict check, insert-only
  merge and evidence after asynchronous RUNNING states; durable ceilings and recovery
  tested. It is not a cloud end-to-end demo.
- AWS custom-policy review:70/70 positive/negative cases passed and six policy
  documents validated without Access Analyzer findings. This is not role activation.
- Deployed stack `ConnectivityCopilotProxyRecovery` is CREATE_COMPLETE. Its actual ID
  ends `60cc0b00-e297-11f1-99c2-12ffdd874af9`, account414135856271, us-east-1.
- Four deployed functions `connectivity-copilot-proxy-{consumer,dispatcher,ingest,purge}`
  have reserved concurrency0, stateActive, LastUpdateSuccessful. Their code hash is
  still the previously deployed artifact, not the candidate canary ZIP.
- Existing EventBridge rules `connectivity-copilot-proxy-dispatcher` and
  `connectivity-copilot-proxy-purge` are DISABLED. These are Rules, **not Scheduler**.
- Consumer event mapping `ca4e28ca-7eb2-4c68-a032-c9f7ff6a5558` is Disabled.
- Real four roles have Lambda service trust, their matching retained boundaries,
  zero attached managed identity policies, and recorded hashes of actual inline policies.
- **No dedicated canary functions exist.** No real canary namespace/job/run was created.
  Therefore candidate run IDs cannot honestly be described as deployed resources.

Read-only receipt: `readiness-real-resources-v2.json`. The reader requires exactly
four functions, two schedules/rules and one mapping; empty inventory cannot pass.
The earlier v1 omitted EventBridge Rules and is superseded by v2.

## Effective-policy caveat: simulation is not the live request

SimulatePrincipalPolicy on the real consumer role returned:

| Operation | Principal simulation |
| --- | --- |
| Glue UpdateTable on proxy_events | explicitDeny; AllowedByOrganizations=false |
| DynamoDB UpdateItem on control | explicitDeny; AllowedByOrganizations=false |
| Logs PutLogEvents on its exact stream | allowed; AllowedByOrganizations=true |

A separate custom simulation using copies of the **actual** consumer inline policies
and actual boundary returned allowed for all three operations, with no missing context.
This isolates the principal-mode discrepancy to its Organizations evaluation rather
than demonstrating a missing Glue/DDB/log allowance in those identity/boundary documents.
It does not simulate omitted resource/session policies or execute a request.

The first two results persisted with explicit us-east-1 context and then exact
principal ARN/account context; MissingContextValues was empty for these operations.
The account's attached SCP list is FullAWSAccess. Its direct parent root also has
an AdvancedModeRegionRestrictionSecurityControlPolicy whose us-east-1 Deny excludes
DynamoDB/Glue from its exceptions while logs is excepted. That is consistent with
the simulator's reported Organizations decision, not proof of an actual request's
failure. The separate managed-role protection SCP was not changed either.

**Critical qualification:** DescribeOrganization identifies this same account as
the organization's management account. AWS explicitly documents that
[SCPs do not affect users or roles in the management account](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_scps.html).
Therefore the simulator result must not be reported as a proven live SCP blockade.
It is a discrepancy between simulated Organizations evaluation and documented
management-account applicability. IAM also warns that
[simulation can differ from live behavior](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html).

Do not change SCPs, migrate regions, broaden IAM or claim the canary is unblocked
based on this diagnostic alone. Preserve evidence, compare exact identity/boundary
permissions, and verify the actual request only within a separately approved bounded
trial. The four existing inactive roles are not replacements for the proposed
namespace-pinned canary roles. Shared Iceberg metadata/workgroup rights remain shared.

## Alert findings and independent observation strategy

Actual existing Connectivity alarms:
- `connectivity-copilot-collector-errors`: OK, ActionsEnabled=true, **AlarmActions=[]**.
- `connectivity-copilot-failure-queue`: OK, ActionsEnabled=true, **AlarmActions=[]**.

These alarm states do **not** provide a notification path. Existing SNS topic
`oscar-assistant-Alerts-ra1EPRB4QEeo` has one confirmed email subscription; recipient
ownership/intended scope and delivery have not been verified. No test notification
was sent, no subscription was created, and no existing alarm action was changed.

A resource-free independent observer can be prepared before an authorized trial:
1. An external scheduled check, outside the worker/watchdog/ledger implementation,
   records exact run deadlines and approved function/namespace/job/query IDs.
2. At the deadline it reads actual Lambda concurrency, namespace enabled flag, job
   dispatchability, known Athena query states and failure-queue depth. It does not
   trust the ledger's RESTORED flag as proof and never changes controls itself.
3. Notify Oscar in the existing conversation if any control is active, query remains
   unresolved, queue has failures, an expected query ID is unknown, or readback fails.
   Missing telemetry is not success. Report success only from actual control readback.
4. Persist a final one-time check beyond the maximum invocation+delivery grace before
   starting the trial. The root must establish a verified read-only access path that
   survives the local Mac disconnecting, or keep the live trial blocked. A proposed
   automation/observer is not a verified failover system.

No new AWS resource is required for this observer, but no future check has been
scheduled here because there is no authorized live run/deadline. Native Lambda error
and SQS signals are independent of the ledger, but wiring them to the existing SNS
recipient is a separate, explicit configuration/send action, not performed here.
Log-based UNRESOLVED alone is inadequate for urgent notification: AWS documents
[possible5–10minute log delivery delay](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-cloudwatchlogs.html).

## Safe next steps, not activation approval

1. Present the verified local demo and inert cloud state distinctly at the interview.
2. Finalize candidate pin and exact new IAM bindings only after trial scope approval;
   repeat the70-case matrix against final ARNs, not synthetic review UUIDs.
3. Verify intended alert recipient and an approved benign delivery test; establish
   independent observer access/deadline checks before enabling anything.
4. Obtain approval for the21-resource inactive proposal, the single bounded trial,
   shared metadata effects, recurring monitoring costs and lifecycle. Existing
   inactive infrastructure authorization is not approval for this activation.
5. Keep OpenSearch, HitoB, paid models, real traffic, backfill and deletion excluded.

All cloud operations in this review were reads or policy simulations. No roles,
policies, SCPs, functions, schedules, namespaces, jobs or subscriptions were changed.
