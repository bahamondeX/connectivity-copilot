"""Dedicated candidate handlers. No import-time clients or automatic arming."""

import json
import os
import time
from dataclasses import asdict

import boto3
from botocore.config import Config

from copilot.canary_control import DynamoJournal, Ledger, Pin, PinnedControls, run_pinned, sha, watchdog
from copilot.canary_scope import CanaryTenantStore, PollingAthena
from copilot.proxy_store import ProxyStore

ACCOUNT = "414135856271"
REGION = "us-east-1"
BUCKET = f"connectivity-copilot-{ACCOUNT}-{REGION}"
CONFIG = Config(
    retries={"mode": "standard", "total_max_attempts": 1},
    connect_timeout=2,
    read_timeout=3,
    ignore_configured_endpoint_urls=True,
    s3={"us_east_1_regional_endpoint": "regional"},
)


def pinned_environment(env, context, kind):
    pin = Pin(**json.loads(env["CANARY_PIN_JSON"]))
    pin.validate()
    name = pin.function_name + ("-wd" if kind == "watchdog" else "")
    arn = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}"
    if (
        env.get("CANARY_PIN_SHA256") != sha(asdict(pin))
        or env.get("AWS_REGION") != REGION
        or env.get("AWS_LAMBDA_FUNCTION_NAME") != name
        or context.invoked_function_arn != arn
        or context.get_remaining_time_in_millis() < 10000
    ):
        raise PermissionError("canary_runtime_identity_mismatch")
    return pin


def checked_client(session, service):
    client = session.client(service, region_name=REGION, config=CONFIG)
    endpoint = f"https://{service}.{REGION}.amazonaws.com"
    if client.meta.endpoint_url != endpoint or client.meta.region_name != REGION:
        raise PermissionError("unexpected_sdk_endpoint")
    return client


def checked_db(session):
    db = session.resource("dynamodb", region_name=REGION, config=CONFIG)
    if db.meta.client.meta.endpoint_url != f"https://dynamodb.{REGION}.amazonaws.com":
        raise PermissionError("unexpected_sdk_endpoint")
    return db


def runtime(event, context, kind, *, env=None, session=None, clock=time.time):
    """Validate before any side effect; no caller-supplied SQL/scope/client config."""
    env = os.environ if env is None else env
    pin = pinned_environment(env, context, kind)
    if event != {"run_id": pin.run_id}:
        raise PermissionError("exact_run_event_required")
    session = boto3.Session(region_name=REGION) if session is None else session
    identity = checked_client(session, "sts").get_caller_identity()
    role = pin.function_name + ("-wd" if kind == "watchdog" else "")
    if identity.get("Account") != ACCOUNT or not identity.get("Arn", "").startswith(
        f"arn:aws:sts::{ACCOUNT}:assumed-role/{role}/"
    ):
        raise PermissionError("unexpected_execution_role")
    journal = DynamoJournal(checked_db(session).Table("connectivity-copilot-control"))
    ledger = Ledger(journal, pin, clock)
    # Read the durable authorization before creating workload clients.
    _, state = ledger.load()
    if kind == "watchdog" and state["state"] == "RESTORED":
        return {"status": "RESTORED", "duplicate": True}
    athena = checked_client(session, "athena")
    if kind == "watchdog":
        controls = PinnedControls(
            checked_db(session).Table("connectivity-copilot-control"), checked_client(session, "lambda")
        )
        result = watchdog(ledger, athena, controls)
        # Static, non-sensitive alarm signal. An independent alarm/DLQ is still required
        # for timeout/crash before this code can execute.
        print(json.dumps({"canary_watchdog_status": result["status"]}))
        return result
    if kind != "consumer":
        raise ValueError("unknown_handler")
    source = ProxyStore(
        CanaryTenantStore(checked_db(session), pin), checked_client(session, "s3"), BUCKET, clock=clock
    )
    return run_pinned(event, ledger, source, athena, analytics=PollingAthena(athena, ledger, time.sleep))


def consumer_handler(event, context):
    return runtime(event, context, "consumer")


def watchdog_handler(event, context):
    return runtime(event, context, "watchdog")
