"""Independent read-only deadline observer; never trusts ledger restoration status.

The journal is only a discovery index for query IDs. Missing/unknown IDs, mismatched
scope and failed reads are incidents. SNS publishes only an incident, not a test or
success message. Queue metrics are eventually consistent, not proof of no delivery.
"""

import json
import os
import re
import time
from dataclasses import asdict

from canary_runtime import ACCOUNT, REGION, checked_client, checked_db

from copilot.canary_control import Pin, sha


def inspect(pin, table, lam, athena, sqs, *, clock=time.time):
    pin.validate()
    if clock() < pin.expires + 300:
        raise ValueError("observer_before_final_deadline")
    issues = []
    observations = {}

    def read(label, call):
        try:
            return call()
        except Exception:
            issues.append(label + "_unreadable")
            return None

    def item(prefix, value):
        return table.get_item(Key={"pk": prefix + value, "sk": "META"}, ConsistentRead=True).get("Item")

    concurrency = read("concurrency", lambda: lam.get_function_concurrency(FunctionName=pin.function_name))
    if concurrency is not None:
        observations["concurrency"] = concurrency.get("ReservedConcurrentExecutions")
        if observations["concurrency"] != 0:
            issues.append("consumer_still_admitted")
    ns = read("namespace", lambda: item("INGEST_NS#", pin.namespace_id))
    if (
        ns is None
        or ns.get("enabled") is not False
        or ns.get("canary_run_id") != pin.run_id
        or ns.get("synthetic_canary") is not True
        or ns.get("mapping") != pin.mapping
    ):
        issues.append("namespace_not_verified_inactive")
    job = read("job", lambda: item("INGEST_JOB#", pin.job_id))
    if (
        job is None
        or job.get("namespace_id") != pin.namespace_id
        or job.get("user_id") != pin.user_id
        or "dispatch_state" in job
        or "next_poll_epoch" in job
    ):
        issues.append("job_not_verified_quiescent")
    journal = read("journal", lambda: item("CANARY_RUN#", pin.run_id))
    query_states = {}
    try:
        if not journal or len(journal["payload"]) > 200000:
            raise ValueError("invalid_journal")
        state = json.loads(journal["payload"])
        if state.get("pin") != asdict(pin) or state.get("pin_hash") != sha(asdict(pin)):
            raise ValueError("pin_changed")
        intents = state["intents"]
        if not isinstance(intents, dict) or not set(intents) <= {"conflicts", "merge", "evidence"}:
            raise ValueError("invalid_intents")
        if state.get("counts", {}).get("start") != len(intents):
            raise ValueError("unaccounted_query_intent")
        if clock() < max(pin.expires, state.get("started_at", pin.expires) + 120) + 150:
            raise ValueError("execution_window_not_closed")
        for phase, intent in intents.items():
            query_id = intent.get("query_id")
            if not isinstance(query_id, str) or not re.fullmatch(r"[a-f0-9-]{36}", query_id):
                issues.append("unknown_query_id")
                continue
            actual = read("query_" + phase, lambda q=query_id: athena.get_query_execution(QueryExecutionId=q))
            if actual is None:
                continue
            execution = actual["QueryExecution"]
            status = execution["Status"]["State"]
            query_states[phase] = status
            if execution.get("WorkGroup") != "connectivity-copilot" or status not in {
                "SUCCEEDED",
                "FAILED",
                "CANCELLED",
            }:
                issues.append("query_not_verified_terminal")
    except (ValueError, KeyError, TypeError):
        issues.append("journal_discovery_incomplete")
    queue_url = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/{pin.function_name}-failures"
    queue = read(
        "failure_queue",
        lambda: sqs.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
                "ApproximateNumberOfMessagesDelayed",
            ],
        ),
    )
    if queue is not None:
        attributes = queue.get("Attributes", {})
        expected = {
            "ApproximateNumberOfMessages",
            "ApproximateNumberOfMessagesNotVisible",
            "ApproximateNumberOfMessagesDelayed",
        }
        if set(attributes) != expected or any(attributes[k] != "0" for k in expected):
            issues.append("failure_queue_not_empty_or_unknown")
    observations["query_states"] = query_states
    return {
        "status": "INCIDENT" if issues else "QUIESCENT",
        "issues": sorted(set(issues)),
        "observations": observations,
        "run_id": pin.run_id,
        "checked_at": int(clock()),
    }


def observer_handler(event, context):
    import boto3

    pin = Pin(**json.loads(os.environ["CANARY_PIN_JSON"]))
    pin.validate()
    name = pin.function_name + "-obs"
    topic = os.environ["CANARY_ALERT_TOPIC_ARN"]
    if (
        os.environ.get("CANARY_PIN_SHA256") != sha(asdict(pin))
        or os.environ.get("AWS_REGION") != REGION
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME") != name
        or context.invoked_function_arn != f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}"
        or event != {"run_id": pin.run_id}
        or not re.fullmatch(f"arn:aws:sns:{REGION}:{ACCOUNT}:[A-Za-z0-9_-]{{1,256}}", topic)
    ):
        raise PermissionError("observer_identity_mismatch")
    session = boto3.Session(region_name=REGION)
    identity = checked_client(session, "sts").get_caller_identity()
    if identity.get("Account") != ACCOUNT or not identity.get("Arn", "").startswith(
        f"arn:aws:sts::{ACCOUNT}:assumed-role/{name}/"
    ):
        raise PermissionError("observer_role_mismatch")
    report = inspect(
        pin,
        checked_db(session).Table("connectivity-copilot-control"),
        checked_client(session, "lambda"),
        checked_client(session, "athena"),
        checked_client(session, "sqs"),
    )
    print(json.dumps({"canary_observer": report}))
    if report["status"] == "INCIDENT":
        # Fixed operational metadata only. No SQL, identifiers of users, or payloads.
        checked_client(session, "sns").publish(
            TopicArn=topic,
            Subject="Connectivity canary requires review",
            Message=json.dumps({"run_id": pin.run_id, "issues": report["issues"]}),
        )
    return report
