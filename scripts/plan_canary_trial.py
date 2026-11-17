"""Offline review inventory, deliberately NOT a deployable CloudFormation template."""

from dataclasses import asdict
from datetime import datetime, timezone

from copilot.canary_control import sha


def plan(pin):
    pin.validate()
    fn = pin.function_name

    def when(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    def schedule(offset):
        return {
            "State": "DISABLED",
            "ScheduleExpression": "at(" + when(pin.expires + offset) + ")",
            "ScheduleExpressionTimezone": "UTC",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "function_name": fn + "-wd",
                "Input": {"run_id": pin.run_id},
                "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60},
            },
            "ActionAfterCompletion": "NONE",
        }

    resources = {
        "Consumer": {"type": "Lambda", "name": fn, "concurrency": 0, "timeout": 120, "memory": 512},
        "Watchdog": {"type": "Lambda", "name": fn + "-wd", "concurrency": 0, "timeout": 30, "memory": 512},
        "ConsumerBoundary": {"type": "ManagedPolicy", "role": "ConsumerRole"},
        "WatchdogBoundary": {"type": "ManagedPolicy", "role": "WatchdogRole"},
        "SchedulerBoundary": {"type": "ManagedPolicy", "role": "SchedulerRole"},
        "ScheduleGroup": {"type": "ScheduleGroup", "name": fn},
        "DeliveryFailureQueuePolicy": {"type": "QueuePolicy", "exact_account_and_sources_only": True},
        "ConsumerRole": {"type": "IAMRole", "name": fn},
        "WatchdogRole": {"type": "IAMRole", "name": fn + "-wd"},
        "SchedulerRole": {"type": "IAMRole", "name": fn + "-sched"},
        "ConsumerLogs": {"type": "LogGroup", "retention_days": 14},
        "WatchdogLogs": {"type": "LogGroup", "retention_days": 14},
        "DeliveryFailures": {"type": "SQS", "encrypted": True, "private": True, "retention_days": 14},
        "ConsumerAsyncConfig": {
            "type": "EventInvokeConfig",
            "MaximumRetryAttempts": 0,
            "MaximumEventAgeInSeconds": 60,
        },
        "WatchdogAsyncConfig": {
            "type": "EventInvokeConfig",
            "MaximumRetryAttempts": 0,
            "MaximumEventAgeInSeconds": 60,
        },
        "FirstWatchdog": {"type": "Schedule", **schedule(30)},
        "FinalWatchdog": {"type": "Schedule", **schedule(150)},
        "UnresolvedMetric": {
            "type": "MetricFilter",
            "pattern": '{ $.canary_watchdog_status = "UNRESOLVED" }',
        },
        "UnresolvedAlarm": {"type": "Alarm"},
        "WatchdogErrorAlarm": {"type": "Alarm"},
        "DeliveryFailureAlarm": {"type": "Alarm"},
    }
    return {
        "format": "REVIEW_ONLY_NOT_CLOUDFORMATION",
        "deployable": False,
        "pin_hash": sha(asdict(pin)),
        "resources": resources,
        "resource_count": len(resources),
        "external_dependencies": [
            "existing versioned artifact bucket",
            "control/users/hosts DynamoDB tables",
            "shared connectivity-copilot Athena workgroup",
            "shared proxy_events Glue/Iceberg table",
            "verified existing SNS alert topic and confirmed intended recipient (not yet selected)",
        ],
        "blocking_gates": [
            "autopilot identity policies and exact independent boundary review",
            "shared Iceberg metadata authority approval; no shared cost writes",
            "artifact provenance and hash independent of environment pin",
            "verified alarm destination and delivery before arming",
            "real IAM negative tests and safe live authorization",
        ],
    }
