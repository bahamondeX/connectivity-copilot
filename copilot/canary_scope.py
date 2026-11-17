"""Candidate dedicated cost ledger and bounded in-invocation polling."""

from boto3.dynamodb.conditions import Attr

from .canary_control import BoundedAthena
from .proxy_events import canonical_uuid
from .tenant_store import TenantStore


class CanaryTenantStore(TenantStore):
    """Keep normal user/host authorization, never write shared daily cost rows."""

    def __init__(self, db, pin):
        super().__init__(db)
        pin.validate()
        self.pin = pin

    def budget_updates(self, principal, cost, now):
        if principal.user_id != self.pin.user_id or cost != 5000 or now >= self.pin.expires:
            raise PermissionError("canary_budget_scope")
        return [
            {
                "Update": {
                    "TableName": self.control.name,
                    "Key": {"pk": "CANARY_BUDGET#" + canonical_uuid(self.pin.run_id), "sk": "META"},
                    "UpdateExpression": "ADD used_microusd :cost",
                    "ExpressionAttributeValues": {":cost": 5000},
                    "ConditionExpression": Attr("used_microusd").not_exists()
                    | Attr("used_microusd").lte(10000),
                }
            }
        ]


class PollingAthena(BoundedAthena):
    """Up to three reads per query, still <=nine total and within durable deadline.

    Poll only existing query IDs, never reinvoke consumer, resume or resubmit SQL.
    Exhaustion returns pending for the independent watchdog to quiesce/cancel.
    """

    def __init__(self, client, ledger, sleep):
        super().__init__(client, ledger)
        self.sleep = sleep

    def status(self, query_id):
        for attempt in range(3):
            status = super().status(query_id)
            if status not in {"QUEUED", "RUNNING"}:
                return status
            if attempt < 2:
                # Never sleep into the admission deadline; reserve() checks again
                # after sleep and before the next actual SDK request.
                if self.ledger.clock() + 8 >= self.ledger.pin.expires:
                    return status
                self.sleep(8)
        return status
