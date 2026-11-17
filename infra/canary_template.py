"""Pure inactive CloudFormation assembly. Never uploads, arms or invokes a trial."""

import copy
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from copilot.canary_control import sha
from infra.canary_alerts import specification
from infra.canary_boundary import keys
from infra.canary_schedules import schedule_name
from infra.proxy_release import ACCOUNT, BUCKET, DDB, REGION, WG, allow, document
from scripts.plan_canary_trial import plan
from scripts.simulate_canary_permissions import policies


def arn(service, suffix):
    return f"arn:aws:{service}:{REGION}:{ACCOUNT}:{suffix}"


def resource(kind, properties, *, retain=False, depends=None):
    result = {"Type": "AWS::" + kind, "Properties": properties}
    if retain:
        result.update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    if depends:
        result["DependsOn"] = depends
    return result


def template(pin, artifact_key, artifact_version, topic_arn, *, architecture="x86_64"):
    """Return only inert resources; activation requires separately reviewed orchestration.

    A versioned object and hash-addressed key bind the candidate package. Caller must
    independently verify S3 bytes match pin.code_sha256; CFN does not hash ZIP data.
    """
    pin.validate()
    if not re.fullmatch(r"canary-artifacts/" + pin.code_sha256 + r"\.zip", artifact_key):
        raise ValueError("hash_addressed_artifact_key_required")
    if not artifact_version or artifact_version == "null":
        raise ValueError("immutable_artifact_version_required")
    if architecture not in {"x86_64", "arm64"}:
        raise ValueError("unsupported_architecture")
    inventory = plan(pin)
    alerts = specification(pin, topic_arn)
    fn = pin.function_name
    queue_arn = arn("sqs", fn + "-failures")
    group_arn = arn("scheduler", "schedule-group/" + fn)
    resources = {}
    for logical, kind in [("Consumer", "consumer"), ("Watchdog", "watchdog")]:
        name = fn + ("-wd" if kind == "watchdog" else "")
        identity, cap = policies(pin, kind)
        # Lambda async destinations are infrastructure behavior, not runtime SDK calls.
        delivery = allow(["sqs:SendMessage"], queue_arn)
        cap = copy.deepcopy(cap)
        cap["Statement"].append(delivery)
        resources[logical + "Boundary"] = resource("IAM::ManagedPolicy", {"PolicyDocument": cap})
        resources[logical + "Role"] = resource(
            "IAM::Role",
            {
                "RoleName": name,
                "AssumeRolePolicyDocument": document(
                    [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "lambda.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                        }
                    ]
                ),
                "PermissionsBoundary": {"Ref": logical + "Boundary"},
                "Policies": [
                    {"PolicyName": "GeneratedRuntime", "PolicyDocument": identity[0]},
                    {"PolicyName": "ReviewedSqlAndLogs", "PolicyDocument": identity[1]},
                    {"PolicyName": "ExactFailureDestination", "PolicyDocument": document([delivery])},
                ],
            },
        )
        resources[logical + "Logs"] = resource(
            "Logs::LogGroup",
            {
                "LogGroupName": "/aws/lambda/" + name,
                "RetentionInDays": 14,
            },
            retain=True,
        )
        resources[logical] = resource(
            "Lambda::Function",
            {
                "FunctionName": name,
                "Role": {"Fn::GetAtt": [logical + "Role", "Arn"]},
                "Runtime": "python3.12",
                "Architectures": [architecture],
                "Handler": "canary_runtime." + kind + "_handler",
                "MemorySize": 512,
                "Timeout": 120 if kind == "consumer" else 30,
                "ReservedConcurrentExecutions": 0,
                "Code": {"S3Bucket": BUCKET, "S3Key": artifact_key, "S3ObjectVersion": artifact_version},
                "Environment": {
                    "Variables": {
                        "CANARY_PIN_JSON": json.dumps(asdict(pin), sort_keys=True, separators=(",", ":")),
                        "CANARY_PIN_SHA256": sha(asdict(pin)),
                    }
                },
            },
            depends=[logical + "Logs"],
        )
        resources[logical + "AsyncConfig"] = resource(
            "Lambda::EventInvokeConfig",
            {
                "FunctionName": {"Ref": logical},
                "Qualifier": "$LATEST",
                "MaximumRetryAttempts": 0,
                "MaximumEventAgeInSeconds": 60,
                "DestinationConfig": {"OnFailure": {"Destination": queue_arn}},
            },
            depends=["DeliveryFailureQueuePolicy"],
        )
    scheduler_policy = document(
        [
            allow(
                ["lambda:InvokeFunction"],
                [arn("lambda", "function:" + fn + "-wd"), arn("lambda", "function:" + fn + "-obs")],
            ),
            allow(["sqs:SendMessage"], queue_arn),
        ]
    )
    resources["SchedulerBoundary"] = resource("IAM::ManagedPolicy", {"PolicyDocument": scheduler_policy})
    resources["SchedulerRole"] = resource(
        "IAM::Role",
        {
            "RoleName": fn + "-sched",
            "PermissionsBoundary": {"Ref": "SchedulerBoundary"},
            "AssumeRolePolicyDocument": document(
                [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "scheduler.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": ACCOUNT},
                            "ArnEquals": {"aws:SourceArn": group_arn},
                        },
                    }
                ]
            ),
            "Policies": [{"PolicyName": "ExactWatchdogAndFailureQueue", "PolicyDocument": scheduler_policy}],
        },
    )
    resources["ScheduleGroup"] = resource("Scheduler::ScheduleGroup", {"Name": fn})
    resources["DeliveryFailures"] = resource(
        "SQS::Queue",
        {
            "QueueName": fn + "-failures",
            "SqsManagedSseEnabled": True,
            "MessageRetentionPeriod": 1209600,
        },
        retain=True,
    )
    resources["DeliveryFailureQueuePolicy"] = resource(
        "SQS::QueuePolicy",
        {
            "Queues": [{"Ref": "DeliveryFailures"}],
            "PolicyDocument": document(
                [
                    {
                        "Effect": "Deny",
                        "Principal": "*",
                        "Action": "sqs:*",
                        "Resource": queue_arn,
                        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                    },
                    {
                        "Effect": "Deny",
                        "Principal": "*",
                        "Action": "sqs:SendMessage",
                        "Resource": queue_arn,
                        "Condition": {
                            "ArnNotEquals": {
                                "aws:PrincipalArn": [
                                    {"Fn::GetAtt": [name + "Role", "Arn"]}
                                    for name in ["Consumer", "Watchdog", "Scheduler", "Observer"]
                                ]
                            }
                        },
                    },
                ]
            ),
        },
    )
    for logical in ["FirstWatchdog", "FinalWatchdog"]:
        props = copy.deepcopy(inventory["resources"][logical])
        props.pop("type")
        # CFN does not expose the Scheduler API ActionAfterCompletion property.
        # Default service behavior retains a completed one-shot schedule.
        props.pop("ActionAfterCompletion")
        props["Name"] = schedule_name(pin, "first" if logical == "FirstWatchdog" else "final")
        props["GroupName"] = {"Ref": "ScheduleGroup"}
        props["Target"] = {
            "Arn": {"Fn::GetAtt": ["Watchdog", "Arn"]},
            "RoleArn": {"Fn::GetAtt": ["SchedulerRole", "Arn"]},
            "Input": json.dumps({"run_id": pin.run_id}),
            "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60},
            "DeadLetterConfig": {"Arn": queue_arn},
        }
        resources[logical] = resource("Scheduler::Schedule", props, depends=["DeliveryFailureQueuePolicy"])
    resources["UnresolvedMetric"] = resource(
        "Logs::MetricFilter", alerts["MetricFilter"], depends=["WatchdogLogs"]
    )
    for name, props in alerts["Alarms"].items():
        resources[name + "Alarm"] = resource(
            "CloudWatch::Alarm", {"AlarmName": fn + "-" + name.lower(), **props}
        )
    observer_name = fn + "-obs"
    observer_boundary = document(
        [
            allow(["sts:GetCallerIdentity"], "*"),
            allow(
                ["dynamodb:GetItem"],
                DDB + "control",
                keys(
                    ["CANARY_RUN#" + pin.run_id, "INGEST_NS#" + pin.namespace_id, "INGEST_JOB#" + pin.job_id]
                ),
            ),
            allow(["lambda:GetFunctionConcurrency"], arn("lambda", "function:" + fn)),
            allow(["athena:GetQueryExecution"], WG),
            allow(["sqs:GetQueueAttributes", "sqs:SendMessage"], queue_arn),
            allow(["sns:Publish"], topic_arn),
            allow(
                ["logs:CreateLogStream", "logs:PutLogEvents"],
                arn("logs", "log-group:/aws/lambda/" + observer_name + ":log-stream:*"),
            ),
        ]
    )
    observer_generated = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/CANARY_OBSERVER_AUTOPILOT.json").read_text()
    )["Policies"][0]["Policy"]
    generated_ddb = policies(pin, "consumer")[0][0]
    resources["ObserverBoundary"] = resource("IAM::ManagedPolicy", {"PolicyDocument": observer_boundary})
    resources["ObserverRole"] = resource(
        "IAM::Role",
        {
            "RoleName": observer_name,
            "AssumeRolePolicyDocument": document(
                [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "lambda.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ]
            ),
            "PermissionsBoundary": {"Ref": "ObserverBoundary"},
            "Policies": [
                {"PolicyName": "GeneratedObserver", "PolicyDocument": observer_generated},
                {"PolicyName": "GeneratedInjectedStore", "PolicyDocument": generated_ddb},
                {
                    "PolicyName": "ImplicitLogsAndDelivery",
                    "PolicyDocument": document(
                        [
                            allow(
                                ["logs:CreateLogStream", "logs:PutLogEvents"],
                                arn("logs", "log-group:/aws/lambda/" + observer_name + ":log-stream:*"),
                            ),
                            allow(["sqs:SendMessage"], queue_arn),
                        ]
                    ),
                },
            ],
        },
    )
    resources["ObserverLogs"] = resource(
        "Logs::LogGroup", {"LogGroupName": "/aws/lambda/" + observer_name, "RetentionInDays": 14}, retain=True
    )
    resources["Observer"] = resource(
        "Lambda::Function",
        {
            "FunctionName": observer_name,
            "Role": {"Fn::GetAtt": ["ObserverRole", "Arn"]},
            "Runtime": "python3.12",
            "Architectures": [architecture],
            "Handler": "canary_observer.observer_handler",
            "MemorySize": 512,
            "Timeout": 30,
            "ReservedConcurrentExecutions": 0,
            "Code": {"S3Bucket": BUCKET, "S3Key": artifact_key, "S3ObjectVersion": artifact_version},
            "Environment": {
                "Variables": {
                    "CANARY_PIN_JSON": json.dumps(asdict(pin), sort_keys=True, separators=(",", ":")),
                    "CANARY_PIN_SHA256": sha(asdict(pin)),
                    "CANARY_ALERT_TOPIC_ARN": topic_arn,
                }
            },
        },
        depends=["ObserverLogs"],
    )
    resources["ObserverAsyncConfig"] = resource(
        "Lambda::EventInvokeConfig",
        {
            "FunctionName": {"Ref": "Observer"},
            "Qualifier": "$LATEST",
            "MaximumRetryAttempts": 0,
            "MaximumEventAgeInSeconds": 60,
            "DestinationConfig": {"OnFailure": {"Destination": queue_arn}},
        },
        depends=["DeliveryFailureQueuePolicy"],
    )
    resources["ObserverSchedule"] = resource(
        "Scheduler::Schedule",
        {
            "Name": schedule_name(pin, "observe"),
            "GroupName": {"Ref": "ScheduleGroup"},
            "State": "DISABLED",
            "ScheduleExpression": "at("
            + datetime.fromtimestamp(pin.expires + 360, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            + ")",
            "ScheduleExpressionTimezone": "UTC",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "Arn": {"Fn::GetAtt": ["Observer", "Arn"]},
                "RoleArn": {"Fn::GetAtt": ["SchedulerRole", "Arn"]},
                "Input": json.dumps({"run_id": pin.run_id}),
                "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60},
                "DeadLetterConfig": {"Arn": queue_arn},
            },
        },
        depends=["DeliveryFailureQueuePolicy"],
    )
    resources["ObserverErrorAlarm"] = resource(
        "CloudWatch::Alarm",
        {
            **alerts["Alarms"]["WatchdogError"],
            "AlarmName": fn + "-observererror",
            "Dimensions": [{"Name": "FunctionName", "Value": observer_name}],
        },
    )
    if len(resources) != 28:
        raise AssertionError("inventory_drift")
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Inactive namespace-pinned Connectivity canary; no traffic or activation",
        "Metadata": {
            "CanaryPinSha256": sha(asdict(pin)),
            "ArtifactSha256": pin.code_sha256,
            "ActivationSupported": False,
            "AlertDeliveryVerified": False,
        },
        "Resources": resources,
    }
