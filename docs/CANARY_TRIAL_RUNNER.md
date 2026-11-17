# Dedicated trial runner

No cloud changes were made while developing this runner. It never activates the
four ordinary proxy functions, public routes, global schedulers, models or deletion.

## Sequence

1. Generate one fresh synthetic fixture using `scripts.canary_trial.fixture` with
   verified owner/host IDs, a Cauce schema fixture, current epoch and the reviewed
   package SHA256. The timestamp, route/upstream, event/request/instance IDs are
   synthetic. Keep this JSON private; it is not a measured user request.
2. Build/upload the hash-addressed package and deploy the reviewed inactive CFN
   template (separate guarded procedure). Keep its exact original JSON.
3. With `PYTHONPATH=.:deploy`, run `python scripts/canary_trial.py bootstrap
   fixture.json bootstrap.jsonl`. It checks actual user/host/verification/pause,
   writes two immutable versioned synthetic objects and atomically creates the
   disabled namespace and non-dispatchable job/receipt. It does not create a token.
4. `python scripts/canary_trial.py arm fixture.json arm.jsonl --stack EXACT_STACK
   --template reviewed.template.json --topic EXACT_SNS_ARN --owner-email OWNER`.
   It reads stack/inventory, role trust+inline policies+boundaries, queue policy,
   alarm configuration and the confirmed owner subscription. Only exact existing
   alarm actions are enabled (no destination/configuration mutation or email test).
   It refreshes the deadline while all three functions and schedules are inactive,
   persists the fresh fixture in the receipt, then verifies all pins. A durable
   ARMED claim precedes enabling watchdog and independent observer; all three
   schedules must read back enabled before namespace+consumer admission. One async
   consumer invocation only, no automatic retries. The result WATCHDOG_PENDING is
   not completion or restoration proof.
5. Extract the last `refresh_verified.fixture` from the private fsynced JSONL
   receipt as a new fresh fixture file. Never rerun arm on the original pin after
   partial failure. The initial CloudFormation environment/schedule pin is now
   intentionally drifted; the receipt records the exact updated pin.
6. After the independent observer deadline and its QUIESCENT log are visible,
   run `python scripts/canary_trial.py finalize fresh-fixture.json final.jsonl
   --topic EXACT_SNS_ARN`. It verifies actual namespace/job/query/concurrency state,
   disables all three dedicated functions and one-shot schedules, reads them back,
   and retains synthetic evidence and alarms. Delayed or missing logs block final
   success; no inference from a ledger RESTORED value alone is made.

The runner must use the current temporary AWS session; credentials are neither
read nor printed. CLI clients have no automatic SDK retries and bounded timeouts.
Every receipt path must be new, mode0600, and writes are flushed/fsynced. A lost
acknowledgment fails closed and requires explicit readback, not automatic replay.
Partial bootstrap may leave private immutable objects, intentionally retained.
No destructive cleanup is included. The trial is a finite synthetic diagnostic,
not permission to collect ongoing real traffic.

Notification wiring is verified read-only. `delivery_tested=false` is explicit:
confirmed subscription and SourceOwner policy do not prove actual mailbox delivery.

## Verification

Focused Moto/fake tests cover inert records and object readback, fresh scope,
verified-host refusal, no global budget mutations, single admission, schedule or
receipt failure before admission, and pin-refresh failure preserving inactivity.
These are not live AWS/RLS proof. Full release CI and actual role simulations must
still run against the final integrated commit and exact final pin.

## Failed zero-query trial closeout

`PYTHONPATH=.:deploy .venv/bin/python scripts/canary_trial.py failed-closeout FRESH_FIXTURE.json NEW_RECEIPT.jsonl --topic EXISTING_TOPIC_ARN`

This operator-only path is for a failed trial, not successful finalization. It requires the independent observer deadline and logged INCIDENT with exactly `failure_queue_not_empty_or_unknown`, fresh live inspection with the same sole issue, separate queue counts exactly visible=1/in-flight=0/delayed=0, exact ledger pin/hash with zero query starts and empty intents, and actual restored namespace/job/consumer controls. It validates all three code/environment pins and exact schedules before an fsynced intent. It then sets only dedicated concurrency to zero and schedules to DISABLED and repeats readbacks. The receipt says `FAILED_CLOSED_RESTORED`, never workload success. DLQ content is not received, deleted, or purged; alarms, resources, and evidence are retained. Queue counts remain approximate SQS observations, not a guarantee of future emptiness. Any interrupted closeout is unverified until actual readback, not a successful result.
