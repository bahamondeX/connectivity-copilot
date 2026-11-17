"""Operator-only failed canary closeout; retain DLQ, alarms and all evidence."""

import json
import time
from dataclasses import asdict

from copilot.canary_control import PinnedControls, sha
from infra.canary_schedules import schedule_name
from scripts.canary_trial import ACCOUNT, REGION, check_fixture, check_function, check_schedule

ISSUES = ["failure_queue_not_empty_or_unknown"]
QUEUE_COUNTS = {
    "ApproximateNumberOfMessages": "1",
    "ApproximateNumberOfMessagesNotVisible": "0",
    "ApproximateNumberOfMessagesDelayed": "0",
}


def failed_closeout(value, store, lam, scheduler, athena, sqs, logs, persist, *, topic_arn, clock=time.time):
    """Never declares workload success; rejects every failure other than one retained DLQ message."""
    from canary_observer import inspect

    pin = check_fixture(value)
    if clock() < pin.expires + 360:
        raise PermissionError("observer_window_not_elapsed")
    observed = None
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
            if report.get("run_id") != pin.run_id:
                continue
            if report.get("checked_at", 0) >= pin.expires + 300:
                if report.get("status") != "INCIDENT" or report.get("issues") != ISSUES:
                    raise PermissionError("unexpected_observer_report")
                observed = report
    if observed is None:
        raise PermissionError("independent_failed_observer_not_visible")

    def verify_failed():
        report = inspect(pin, store.control, lam, athena, sqs, clock=clock)
        if report["status"] != "INCIDENT" or report["issues"] != ISSUES:
            raise PermissionError("unexpected_live_incident")
        journal = store.control.get_item(
            Key={"pk": "CANARY_RUN#" + pin.run_id, "sk": "META"}, ConsistentRead=True
        ).get("Item", {})
        state = json.loads(journal.get("payload", "{}"))
        if (
            state.get("pin") != asdict(pin)
            or state.get("pin_hash") != sha(asdict(pin))
            or state.get("counts", {}).get("start") != 0
            or state.get("intents") != {}
        ):
            raise PermissionError("exact_zero_query_ledger_required")
        counts = sqs.get_queue_attributes(
            QueueUrl=f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT}/{pin.function_name}-failures",
            AttributeNames=list(QUEUE_COUNTS),
        ).get("Attributes")
        if counts != QUEUE_COUNTS:
            raise PermissionError("exact_retained_failure_queue_required")
        if not PinnedControls(store.control, lam).verify(pin):
            raise PermissionError("actual_controls_not_restored")
        return report, counts

    report, counts = verify_failed()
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
    persist(
        {
            "step": "failed_closeout_intent",
            "run_id": pin.run_id,
            "pin_hash": sha(asdict(pin)),
            "observer": observed,
            "live_report": report,
            "queue_counts": counts,
        }
    )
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
    report, counts = verify_failed()
    result = {
        "status": "FAILED_CLOSED_RESTORED",
        "run_id": pin.run_id,
        "workload_succeeded": False,
        "query_starts": 0,
        "query_intents": {},
        "queue_counts": counts,
        "evidence_retained": True,
        "alarms_unchanged": True,
        "initial_cfn_pin_drift": True,
    }
    persist({"step": "failed_closeout_verified", "result": result})
    return result
