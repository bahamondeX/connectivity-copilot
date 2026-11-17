"""Set up project-only schedules, scoped invocation rights and failure delivery."""

import json
import subprocess
import sys

from deploy_update import ACCOUNT, REGION, ROOT, RUNTIME, aws


def get_or_create(service, get_operation, create_operation, get_args, create_args, missing):
    try:
        return aws(service, get_operation, **get_args)
    except subprocess.CalledProcessError as exc:
        if missing not in exc.stderr:
            raise
        return aws(service, create_operation, **create_args)


def main():
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    group = "connectivity-copilot"
    get_or_create(
        "scheduler",
        "get-schedule-group",
        "create-schedule-group",
        {"name": group},
        {"name": group, "tags": [{"Key": "Project", "Value": group}]},
        "ResourceNotFoundException",
    )
    queue = aws(
        "sqs",
        "create-queue",
        queue_name="connectivity-copilot-failures",
        attributes={"MessageRetentionPeriod": "1209600", "SqsManagedSseEnabled": "true"},
        tags={"Project": group},
    )
    queue_arn = aws("sqs", "get-queue-attributes", queue_url=queue["QueueUrl"], attribute_names=["QueueArn"])[
        "Attributes"
    ]["QueueArn"]
    runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{RUNTIME}"
    function_arn = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:connectivity-copilot-collector"
    collector_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
                "Resource": [runtime_arn, runtime_arn + "/runtime-endpoint/DEFAULT"],
            },
            {"Effect": "Allow", "Action": ["sqs:SendMessage"], "Resource": queue_arn},
        ],
    }
    aws(
        "iam",
        "put-role-policy",
        role_name="connectivity-copilot-collector",
        policy_name="ScheduledAnalysis",
        policy_document=collector_policy,
    )
    role_name = "connectivity-copilot-scheduler"
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "scheduler.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {
                        "aws:SourceAccount": ACCOUNT,
                        "aws:SourceArn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule-group/{group}",
                    }
                },
            }
        ],
    }
    role = get_or_create(
        "iam",
        "get-role",
        "create-role",
        {"role_name": role_name},
        {
            "role_name": role_name,
            "assume_role_policy_document": trust,
            "tags": [{"Key": "Project", "Value": group}],
        },
        "NoSuchEntity",
    )["Role"]
    aws(
        "iam",
        "put-role-policy",
        role_name=role_name,
        policy_name="InvokeProjectCollector",
        policy_document={
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": function_arn},
                {"Effect": "Allow", "Action": "sqs:SendMessage", "Resource": queue_arn},
            ],
        },
    )
    aws(
        "lambda",
        "put-function-event-invoke-config",
        function_name="connectivity-copilot-collector",
        maximum_retry_attempts=2,
        maximum_event_age_in_seconds=300,
        destination_config={"OnFailure": {"Destination": queue_arn}},
    )
    schedules = []
    for name, minutes, action in [
        ("connectivity-probes", 5, "collect"),
        ("connectivity-analysis", 15, "analyze"),
    ]:
        payload = {
            "action": action,
            "id": name + ":<aws.scheduler.scheduled-time>",
            "time": "<aws.scheduler.scheduled-time>",
        }
        config = {
            "name": name,
            "group_name": group,
            "schedule_expression": f"rate({minutes} minutes)",
            "flexible_time_window": {"Mode": "OFF"},
            "state": "DISABLED",
            "target": {
                "Arn": function_arn,
                "RoleArn": role["Arn"],
                "Input": json.dumps(payload),
                "RetryPolicy": {"MaximumEventAgeInSeconds": 300, "MaximumRetryAttempts": 2},
                "DeadLetterConfig": {"Arn": queue_arn},
            },
        }
        get_or_create(
            "scheduler",
            "get-schedule",
            "create-schedule",
            {"name": name, "group_name": group},
            config,
            "ResourceNotFoundException",
        )
        schedules.append(name)
    aws(
        "logs",
        "put-retention-policy",
        log_group_name=f"/aws/bedrock-agentcore/runtimes/{RUNTIME}-DEFAULT",
        retention_in_days=14,
    )
    aws(
        "cloudwatch",
        "put-metric-alarm",
        alarm_name="connectivity-copilot-collector-errors",
        namespace="AWS/Lambda",
        metric_name="Errors",
        dimensions=[{"Name": "FunctionName", "Value": "connectivity-copilot-collector"}],
        statistic="Sum",
        period=300,
        evaluation_periods=1,
        threshold=0,
        comparison_operator="GreaterThanThreshold",
        treat_missing_data="notBreaching",
    )
    aws(
        "cloudwatch",
        "put-metric-alarm",
        alarm_name="connectivity-copilot-failure-queue",
        namespace="AWS/SQS",
        metric_name="ApproximateNumberOfMessagesVisible",
        dimensions=[{"Name": "QueueName", "Value": "connectivity-copilot-failures"}],
        statistic="Maximum",
        period=300,
        evaluation_periods=1,
        threshold=0,
        comparison_operator="GreaterThanThreshold",
        treat_missing_data="notBreaching",
    )
    result = {
        "schedules": schedules,
        "state": "DISABLED pending verification",
        "queue_url": queue["QueueUrl"],
        "queue_arn": queue_arn,
    }
    (ROOT / "schedule-resources.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
