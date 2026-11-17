"""Bounded synthetic setup and single admission; injected SDKs, no import side effects.

This is an operator library, not a general production activator. Cloud deployment,
IAM/notification/independent-observer review must finish before calling arm_once.
An exception after admission is uncertain: never retry arm_once; use the watchdog.
"""

import base64
import hashlib
import json
import time
import uuid
from dataclasses import asdict, replace
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Attr

from copilot.canary_control import DynamoJournal, Ledger, Pin, check_workgroup, sha
from copilot.proxy_events import NamespaceMapping, normalized_event
from copilot.proxy_store import encoded, mapping_hash
from infra.canary_schedules import OFFSETS, schedule_alias, schedule_name

ACCOUNT = "414135856271"
REGION = "us-east-1"
BUCKET = f"connectivity-copilot-{ACCOUNT}-{REGION}"


def fixture(user_id, host_id, event, code_hash, now):
    """Generate fresh IDs, one explicitly synthetic normalized row and inert pin."""
    run, namespace, batch = (str(uuid.uuid4()) for _ in range(3))
    mapping = NamespaceMapping(user_id, namespace, host_id, "synthetic-canary", "synthetic", "tcp")
    event = dict(event)
    event.update(
        event_id=str(uuid.uuid4()),
        request_id=str(uuid.uuid4()),
        instance_id=str(uuid.uuid4()),
        timestamp=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        route_id=mapping.route_id,
        upstream_id=mapping.upstream_id,
        path=None,
    )
    # The input is a Cauce schema fixture, never a captured user request.
    row = normalized_event(event, mapping, datetime.fromtimestamp(now, timezone.utc))
    prefix = f"proxy-raw/{user_id}/{namespace}/"
    job = str(uuid.uuid5(uuid.NAMESPACE_URL, prefix + batch))
    pin = Pin(
        run,
        user_id,
        namespace,
        host_id,
        job,
        "connectivity-canary-" + run,
        asdict(mapping),
        sha([row]),
        int(now) + 3600,
        code_hash,
    )
    pin.validate()
    return {"pin": asdict(pin), "rows": [row], "batch_id": batch, "synthetic": True}


def check_fixture(value):
    pin = Pin(**value["pin"])
    pin.validate()
    rows = value["rows"]
    if value.get("synthetic") is not True or len(rows) != 1 or sha(rows) != pin.row_hash:
        raise PermissionError("invalid_synthetic_fixture")
    if len(encoded(rows)) > 4096:
        raise ValueError("synthetic_row_too_large")
    mapping = NamespaceMapping(**pin.mapping)
    if mapping.route_id != "synthetic-canary" or mapping.upstream_id != "synthetic":
        raise PermissionError("synthetic_mapping_required")
    for name in ["user_id", "namespace_id", "host_id"]:
        if rows[0][name] != getattr(pin, name):
            raise PermissionError("fixture_identity_changed")
    expected = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"proxy-raw/{pin.user_id}/{pin.namespace_id}/" + value["batch_id"])
    )
    if expected != pin.job_id:
        raise PermissionError("fixture_job_changed")
    return pin


def owner_guards(store, pin, now, host_version):
    active = Attr("enabled").eq(True) & Attr("deleted").eq(False)
    return [
        {
            "ConditionCheck": {
                "TableName": store.users.name,
                "Key": {"user_id": pin.user_id},
                "ConditionExpression": active,
            }
        },
        {
            "ConditionCheck": {
                "TableName": store.hosts.name,
                "Key": {"user_id": pin.user_id, "host_id": pin.host_id},
                "ConditionExpression": active
                & Attr("verification.status").eq("verified")
                & Attr("verification.expires_at").gt(now + 600)
                & Attr("config_version").eq(host_version),
            }
        },
        {
            "ConditionCheck": {
                "TableName": store.control.name,
                "Key": {"pk": "SYSTEM", "sk": "SETTINGS"},
                "ConditionExpression": Attr("paused").not_exists() | Attr("paused").eq(False),
            }
        },
    ]


def put_object(s3, key, value):
    body = encoded(value)
    digest = hashlib.sha256(body).hexdigest()
    result = s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=body,
        IfNoneMatch="*",
        ServerSideEncryption="AES256",
        ContentType="application/json",
        ChecksumSHA256=base64.b64encode(bytes.fromhex(digest)).decode(),
    )
    version = result.get("VersionId")
    if not version or version == "null":
        raise PermissionError("versioned_object_required")
    response = s3.get_object(Bucket=BUCKET, Key=key, VersionId=version)
    with response["Body"] as stream:
        actual = stream.read(65537)
    if actual != body:
        raise PermissionError("immutable_object_readback_failed")
    return {"key": key, "sha256": digest, "version_id": version}


def bootstrap(value, store, s3, *, clock=time.time):
    """Persist private inert synthetic fixture; no token, ingress, global budget or GSI job."""
    pin = check_fixture(value)
    now = int(clock())
    host = store.hosts.get_item(
        Key={"user_id": pin.user_id, "host_id": pin.host_id}, ConsistentRead=True
    ).get("Item", {})
    version = host.get("config_version")
    if version is None:
        raise PermissionError("existing_owned_host_required")
    guards = owner_guards(store, pin, now, version)
    store.transact(TransactItems=guards)
    keys = [
        {"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"},
        {"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"},
        {"pk": f"INGEST#{pin.user_id}#{pin.namespace_id}", "sk": "BATCH#" + value["batch_id"]},
    ]
    for key in keys:
        if store.control.get_item(Key=key, ConsistentRead=True).get("Item"):
            raise PermissionError("fresh_namespace_job_receipt_required")
    if s3.get_bucket_versioning(Bucket=BUCKET).get("Status") != "Enabled":
        raise PermissionError("versioned_bucket_required")
    prefix = f"proxy-raw/{pin.user_id}/{pin.namespace_id}/"
    row = value["rows"][0]
    row_ref = put_object(s3, prefix + "events/" + row["id"] + ".json", row)
    digest = sha({"batch_id": value["batch_id"], "rows": value["rows"]})
    manifest = {
        "user_id": pin.user_id,
        "namespace_id": pin.namespace_id,
        "host_id": pin.host_id,
        "batch_id": value["batch_id"],
        "digest": digest,
        "objects": [row_ref],
        "accepted_count": 1,
        "errors": [],
    }
    manifest_ref = put_object(s3, prefix + "batches/" + value["batch_id"] + ".json", manifest)
    records = [
        {
            **keys[0],
            "mapping": pin.mapping,
            "mapping_hash": mapping_hash(NamespaceMapping(**pin.mapping)),
            "host_config_version": version,
            "enabled": False,
            "deleted": False,
            "synthetic_canary": True,
            "canary_run_id": pin.run_id,
        },
        {
            **keys[1],
            "user_id": pin.user_id,
            "namespace_id": pin.namespace_id,
            "batch_id": value["batch_id"],
            "manifest": manifest_ref,
            "status": "queued",
            "created_epoch": now,
            "synthetic_canary": True,
            "canary_run_id": pin.run_id,
        },
        {
            **keys[2],
            "digest": digest,
            "manifest": manifest_ref,
            "job_id": pin.job_id,
            "created_epoch": now,
            "synthetic_canary": True,
            "canary_run_id": pin.run_id,
        },
    ]
    store.transact(
        TransactItems=[
            *owner_guards(store, pin, int(clock()), version),
            *[
                {
                    "Put": {
                        "TableName": store.control.name,
                        "Item": item,
                        "ConditionExpression": Attr("pk").not_exists(),
                    }
                }
                for item in records
            ],
        ]
    )
    return {
        "run_id": pin.run_id,
        "namespace_enabled": False,
        "dispatchable": False,
        "host_version": int(version),
        "objects": [row_ref, manifest_ref],
    }


def check_function(lam, pin, suffix, concurrency, topic_arn=None):
    name = pin.function_name + suffix
    fn = lam.get_function_configuration(FunctionName=name)
    if suffix not in {"", "-wd", "-obs"}:
        raise ValueError("invalid_function_kind")
    variables = {
        "CANARY_PIN_JSON": json.dumps(asdict(pin), sort_keys=True, separators=(",", ":")),
        "CANARY_PIN_SHA256": sha(asdict(pin)),
    }
    if suffix == "-obs":
        variables["CANARY_ALERT_TOPIC_ARN"] = topic_arn
    expected_hash = base64.b64encode(bytes.fromhex(pin.code_sha256)).decode()
    if (
        fn.get("FunctionName") != name
        or fn.get("Role") != f"arn:aws:iam::{ACCOUNT}:role/{name}"
        or fn.get("CodeSha256") != expected_hash
        or fn.get("MemorySize") != 512
        or fn.get("Timeout") != (120 if not suffix else 30)
        or fn.get("State") != "Active"
        or fn.get("LastUpdateStatus") != "Successful"
        or fn.get("Environment", {}).get("Variables") != variables
        or lam.get_function_concurrency(FunctionName=name).get("ReservedConcurrentExecutions") != concurrency
    ):
        raise PermissionError("function_pin_or_state_changed")


def check_schedule(scheduler, pin, name, state):
    physical_name = schedule_name(pin, name)
    item = scheduler.get_schedule(Name=physical_name, GroupName=pin.function_name)
    offset = {"first": 30, "final": 150, "observe": 360}[name]
    suffix = "-obs" if name == "observe" else "-wd"
    when = datetime.fromtimestamp(pin.expires + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    target = item.get("Target", {})
    if (
        item.get("Name") != physical_name
        or item.get("GroupName") != pin.function_name
        or item.get("State") != state
        or item.get("ScheduleExpression") != f"at({when})"
        or item.get("ScheduleExpressionTimezone") != "UTC"
        or item.get("FlexibleTimeWindow") != {"Mode": "OFF"}
        or target.get("Arn") != f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{pin.function_name}{suffix}"
        or target.get("RoleArn") != f"arn:aws:iam::{ACCOUNT}:role/{pin.function_name}-sched"
        or json.loads(target.get("Input", "null")) != {"run_id": pin.run_id}
        or target.get("RetryPolicy") != {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60}
        or target.get("DeadLetterConfig", {}).get("Arn")
        != f"arn:aws:sqs:{REGION}:{ACCOUNT}:{pin.function_name}-failures"
    ):
        raise PermissionError("watchdog_schedule_changed")
    return item


def arm_once(value, store, lam, scheduler, athena, safety_check, persist, *, topic_arn, clock=time.time):
    """Arm only a predeployed fresh pin after real external safety checks.

    safety_check(pin) must verify deployed permissions/boundaries, independent cloud
    observer and live alarm wiring (not mailbox delivery). It is injected deliberately, never inferred
    from ledger state. persist must durably save each intent before the effect.
    SDK retries must be disabled. An attempted invocation is NEVER retried here.
    """
    pin = check_fixture(value)
    for client in [store.client, lam, scheduler, athena]:
        if client.meta.config.retries.get("total_max_attempts") != 1:
            raise ValueError("sdk_retries_must_be_disabled")
    if not 30 <= pin.expires - clock() <= 120:
        raise PermissionError("fresh_admission_window_required")
    check_workgroup(athena)
    for suffix in ["", "-wd", "-obs"]:
        check_function(lam, pin, suffix, 0, topic_arn)
    schedules = [check_schedule(scheduler, pin, name, "DISABLED") for name in ["first", "final", "observe"]]
    if safety_check(pin) is not True:
        raise PermissionError("independent_safety_checks_required")
    namespace = store.control.get_item(
        Key={"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"}, ConsistentRead=True
    ).get("Item", {})
    job = store.control.get_item(
        Key={"pk": "INGEST_JOB#" + pin.job_id, "sk": "META"}, ConsistentRead=True
    ).get("Item", {})
    if (
        namespace.get("enabled") is not False
        or namespace.get("synthetic_canary") is not True
        or namespace.get("canary_run_id") != pin.run_id
        or namespace.get("mapping") != pin.mapping
        or job.get("status") != "queued"
        or job.get("phase", 0) != 0
        or job.get("namespace_id") != pin.namespace_id
        or job.get("user_id") != pin.user_id
        or "dispatch_state" in job
        or "next_poll_epoch" in job
    ):
        raise PermissionError("fresh_inert_synthetic_records_required")
    ledger = Ledger(DynamoJournal(store.control), pin, clock)
    persist({"step": "arm_intent", "run_id": pin.run_id, "pin_hash": sha(asdict(pin))})
    ledger.arm(value["rows"])
    # Admission remains impossible until both server-side restoration schedules exist.
    for suffix in ["-wd", "-obs"]:
        lam.put_function_concurrency(FunctionName=pin.function_name + suffix, ReservedConcurrentExecutions=1)
    for item in schedules:
        kwargs = {
            k: item[k]
            for k in [
                "Name",
                "GroupName",
                "ScheduleExpression",
                "ScheduleExpressionTimezone",
                "FlexibleTimeWindow",
                "Target",
            ]
        }
        scheduler.update_schedule(**kwargs, State="ENABLED")
        check_schedule(scheduler, pin, schedule_alias(pin, item["Name"]), "ENABLED")
    if pin.expires - clock() < 15:
        raise PermissionError("admission_window_exhausted")
    store.transact(
        TransactItems=[
            *owner_guards(store, pin, int(clock()), namespace["host_config_version"]),
            {
                "Update": {
                    "TableName": store.control.name,
                    "Key": {"pk": "INGEST_NS#" + pin.namespace_id, "sk": "META"},
                    "UpdateExpression": "SET enabled=:yes",
                    "ExpressionAttributeValues": {":yes": True},
                    "ConditionExpression": Attr("enabled").eq(False)
                    & Attr("synthetic_canary").eq(True)
                    & Attr("canary_run_id").eq(pin.run_id)
                    & Attr("mapping").eq(pin.mapping),
                }
            },
        ]
    )
    persist({"step": "invoke_intent", "run_id": pin.run_id, "pin_hash": sha(asdict(pin))})
    lam.put_function_concurrency(FunctionName=pin.function_name, ReservedConcurrentExecutions=1)
    response = lam.invoke(
        FunctionName=pin.function_name,
        InvocationType="Event",
        Payload=json.dumps({"run_id": pin.run_id}).encode(),
    )
    if response.get("StatusCode") != 202:
        raise RuntimeError("invocation_acknowledgement_uncertain")
    persist({"step": "invoke_accepted", "run_id": pin.run_id, "status": "WATCHDOG_PENDING"})
    return {"status": "WATCHDOG_PENDING", "run_id": pin.run_id}


def refresh_inactive(value, store, lam, scheduler, persist, *, topic_arn, clock=time.time, sleep=time.sleep):
    """Re-pin the admission deadline while all three functions/schedules are inactive.

    A partial failure is an inert configuration mismatch; do not arm or replay
    automatically. Persist the new pin before updates so recovery never guesses it.
    """
    old = check_fixture(value)
    if store.control.get_item(Key={"pk": "CANARY_RUN#" + old.run_id, "sk": "META"}, ConsistentRead=True).get(
        "Item"
    ):
        raise PermissionError("run_already_armed")
    for suffix in ["", "-wd", "-obs"]:
        check_function(lam, old, suffix, 0, topic_arn)
    schedules = [check_schedule(scheduler, old, name, "DISABLED") for name in ["first", "final", "observe"]]
    ns = store.control.get_item(
        Key={"pk": "INGEST_NS#" + old.namespace_id, "sk": "META"}, ConsistentRead=True
    ).get("Item", {})
    if ns.get("enabled") is not False or ns.get("canary_run_id") != old.run_id:
        raise PermissionError("namespace_must_be_inert")
    pin = replace(old, expires=int(clock()) + 120)
    value = {**value, "pin": asdict(pin)}
    persist({"step": "refresh_intent", "fixture": value})
    for suffix in ["", "-wd", "-obs"]:
        name = pin.function_name + suffix
        variables = {
            "CANARY_PIN_JSON": json.dumps(asdict(pin), sort_keys=True, separators=(",", ":")),
            "CANARY_PIN_SHA256": sha(asdict(pin)),
        }
        if suffix == "-obs":
            variables["CANARY_ALERT_TOPIC_ARN"] = topic_arn
        current = lam.get_function_configuration(FunctionName=name)
        lam.update_function_configuration(
            FunctionName=name, RevisionId=current["RevisionId"], Environment={"Variables": variables}
        )
    for item in schedules:
        kwargs = {
            k: item[k]
            for k in ["Name", "GroupName", "ScheduleExpressionTimezone", "FlexibleTimeWindow", "Target"]
        }
        offset = OFFSETS[schedule_alias(pin, item["Name"])]
        when = datetime.fromtimestamp(pin.expires + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        scheduler.update_schedule(**kwargs, ScheduleExpression=f"at({when})", State="DISABLED")
    for suffix in ["", "-wd", "-obs"]:
        for _ in range(15):
            current = lam.get_function_configuration(FunctionName=pin.function_name + suffix)
            if current.get("LastUpdateStatus") == "Successful":
                break
            if current.get("LastUpdateStatus") == "Failed":
                raise RuntimeError("function_update_failed")
            sleep(1)
        check_function(lam, pin, suffix, 0, topic_arn)
    for name in ["first", "final", "observe"]:
        check_schedule(scheduler, pin, name, "DISABLED")
    if pin.expires - clock() < 30:
        raise PermissionError("refresh_window_exhausted")
    persist({"step": "refresh_verified", "fixture": value})
    return value


def finalize(value, store, lam, scheduler, athena, sqs, logs, persist, *, topic_arn, clock=time.time):
    """Retain evidence but stop all dedicated admission after independent observer proof."""
    from canary_observer import inspect

    from copilot.canary_control import PinnedControls

    pin = check_fixture(value)
    if clock() < pin.expires + 360:
        raise PermissionError("observer_window_not_elapsed")
    observed = False
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName="/aws/lambda/" + pin.function_name + "-obs",
        startTime=(pin.expires + 300) * 1000,
        filterPattern='{ $.canary_observer.run_id = "' + pin.run_id + '" }',
    )
    for count, page in enumerate(pages):
        if count >= 20:
            raise ValueError("observer_log_page_bound")
        for event in page.get("events", []):
            try:
                report = json.loads(event["message"]).get("canary_observer", {})
            except (ValueError, TypeError):
                continue
            if (
                report.get("run_id") == pin.run_id
                and report.get("status") == "QUIESCENT"
                and report.get("checked_at", 0) >= pin.expires + 300
            ):
                observed = True
    if not observed:
        raise PermissionError("independent_observer_success_not_yet_visible")
    report = inspect(pin, store.control, lam, athena, sqs, clock=clock)
    if report["status"] != "QUIESCENT" or not PinnedControls(store.control, lam).verify(pin):
        raise PermissionError("actual_controls_not_quiescent")
    for suffix in ["", "-wd", "-obs"]:
        concurrency = lam.get_function_concurrency(FunctionName=pin.function_name + suffix).get(
            "ReservedConcurrentExecutions"
        )
        if concurrency not in {0, 1}:
            raise PermissionError("unexpected_concurrency")
        check_function(lam, pin, suffix, concurrency, topic_arn)
    schedules = []
    for name in ["first", "final", "observe"]:
        state = scheduler.get_schedule(Name=schedule_name(pin, name), GroupName=pin.function_name)["State"]
        if state not in {"ENABLED", "DISABLED"}:
            raise PermissionError("unexpected_schedule_state")
        schedules.append(check_schedule(scheduler, pin, name, state))
    persist({"step": "finalization_intent", "run_id": pin.run_id, "observer": report})
    for suffix in ["", "-wd", "-obs"]:
        lam.put_function_concurrency(FunctionName=pin.function_name + suffix, ReservedConcurrentExecutions=0)
    for item in schedules:
        kwargs = {
            k: item[k]
            for k in [
                "Name",
                "GroupName",
                "ScheduleExpression",
                "ScheduleExpressionTimezone",
                "FlexibleTimeWindow",
                "Target",
            ]
        }
        scheduler.update_schedule(**kwargs, State="DISABLED")
    for suffix in ["", "-wd", "-obs"]:
        check_function(lam, pin, suffix, 0, topic_arn)
    for name in ["first", "final", "observe"]:
        check_schedule(scheduler, pin, name, "DISABLED")
    result = {
        "status": "FINALIZED_INACTIVE",
        "run_id": pin.run_id,
        "query_states": report["observations"]["query_states"],
        "evidence_retained": True,
        "initial_cfn_pin_drift": True,
    }
    persist({"step": "finalization_verified", "result": result})
    return result


def main():
    import argparse
    import os
    from pathlib import Path

    import boto3
    from botocore.config import Config

    from copilot.tenant_store import TenantStore
    from scripts.canary_live_safety import preflight

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["bootstrap", "arm", "finalize", "failed-closeout"])
    parser.add_argument("fixture", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--stack")
    parser.add_argument("--template", type=Path)
    parser.add_argument("--topic")
    parser.add_argument("--owner-email")
    args = parser.parse_args()
    value = json.loads(args.fixture.read_text())
    pin = check_fixture(value)
    config = Config(
        retries={"total_max_attempts": 1},
        connect_timeout=2,
        read_timeout=3,
        ignore_configured_endpoint_urls=True,
    )
    session = boto3.Session(region_name=REGION)

    def client(service):
        return session.client(service, region_name=REGION, config=config)

    if client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise PermissionError("unexpected_account")
    store = TenantStore(session.resource("dynamodb", region_name=REGION, config=config))
    descriptor = os.open(args.receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as receipt:
        enabled_alarms = []
        arm_started = False

        def persist(record):
            nonlocal arm_started
            if record.get("step") == "arm_intent":
                arm_started = True
            receipt.write(json.dumps(record, sort_keys=True) + "\n")
            receipt.flush()
            os.fsync(receipt.fileno())

        try:
            persist({"step": "operation_intent", "mode": args.mode, "run_id": pin.run_id})
            if args.mode == "bootstrap":
                result = bootstrap(value, store, client("s3"))
                persist({"step": "bootstrap_verified", "result": result})
            elif args.mode in {"finalize", "failed-closeout"}:
                if not args.topic:
                    raise ValueError("topic_required")
                from scripts.canary_failed_closeout import failed_closeout

                closeout = failed_closeout if args.mode == "failed-closeout" else finalize
                result = closeout(
                    value,
                    store,
                    client("lambda"),
                    client("scheduler"),
                    client("athena"),
                    client("sqs"),
                    client("logs"),
                    persist,
                    topic_arn=args.topic,
                )
            else:
                if not all([args.stack, args.template, args.topic, args.owner_email]):
                    raise ValueError("arm_requires_reviewed_stack_template_topic_owner")
                expected = json.loads(args.template.read_text())
                proof = preflight(
                    session,
                    pin,
                    expected,
                    args.stack,
                    args.topic,
                    args.owner_email,
                    config=config,
                    require_actions=False,
                )
                enabled_alarms = proof["previously_disabled_alarms"]
                if enabled_alarms:
                    persist({"step": "alarm_enable_intent", "alarms": enabled_alarms})
                    client("cloudwatch").enable_alarm_actions(AlarmNames=enabled_alarms)
                alarm_readback = client("cloudwatch").describe_alarms(AlarmNames=proof["alarm_names"])[
                    "MetricAlarms"
                ]
                if len(alarm_readback) != len(proof["alarm_names"]) or any(
                    a.get("ActionsEnabled") is not True or a.get("AlarmActions") != [args.topic]
                    for a in alarm_readback
                ):
                    raise PermissionError("alarm_enable_readback_failed")
                persist({"step": "alarm_actions_verified", "alarms": proof["alarm_names"]})
                proof_time = time.monotonic()
                persist({"step": "live_safety_verified", "proof": proof})
                lam, scheduler, athena = (client(s) for s in ["lambda", "scheduler", "athena"])
                value = refresh_inactive(value, store, lam, scheduler, persist, topic_arn=args.topic)

                def safety_check(current_pin):
                    # Full policy/wiring readback above, then exact fresh pin/readiness
                    # checks in arm_once. Do not reuse this proof for later attempts.
                    return (
                        proof["verified"] is True
                        and time.monotonic() - proof_time < 90
                        and current_pin.run_id == pin.run_id
                    )

                result = arm_once(
                    value, store, lam, scheduler, athena, safety_check, persist, topic_arn=args.topic
                )
            print(json.dumps(result))
        except BaseException as exc:
            if enabled_alarms and not arm_started:
                try:
                    client("cloudwatch").disable_alarm_actions(AlarmNames=enabled_alarms)
                    restored = client("cloudwatch").describe_alarms(AlarmNames=enabled_alarms)["MetricAlarms"]
                    if len(restored) != len(enabled_alarms) or any(
                        a.get("ActionsEnabled") is not False for a in restored
                    ):
                        raise RuntimeError("alarm_restore_unverified")
                    persist({"step": "pre_admission_alarm_actions_restored", "alarms": enabled_alarms})
                except Exception:
                    persist({"step": "pre_admission_alarm_restore_unverified", "alarms": enabled_alarms})
            persist({"step": "operation_failed", "type": type(exc).__name__, "requires_readback": True})
            raise


if __name__ == "__main__":
    main()
