"""Pure, additive Cauce template. Never imports AWS clients or deploys resources.

Identity policies are supplied by Autopilot; independent permission boundaries
cap them. Athena's SQL-dependent catalog/storage grants are explicit exceptions.
"""

import copy
import json
import re

from copilot.proxy_queries import COLUMNS, LOCATION

ACCOUNT = "414135856271"
REGION = "us-east-1"
BUCKET = f"connectivity-copilot-{ACCOUNT}-{REGION}"
S3 = f"arn:aws:s3:::{BUCKET}"
DDB = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/connectivity-copilot-"
WG = f"arn:aws:athena:{REGION}:{ACCOUNT}:workgroup/connectivity-copilot"
QUEUE = f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-proxy-jobs"
ROLES = ("ingest", "dispatcher", "consumer", "purge")


def allow(actions, resources, condition=None):
    value = {"Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        value["Condition"] = condition
    return value


def document(statements):
    return {"Version": "2012-10-17", "Statement": statements}


def sql_permissions():
    """Transitive SQL grants, not inferable from an SDK StartQueryExecution call."""
    glue = f"arn:aws:glue:{REGION}:{ACCOUNT}:"
    return [
        allow(
            ["glue:GetDatabase", "glue:GetTable", "glue:GetPartitions", "glue:UpdateTable"],
            [
                glue + "catalog",
                glue + "database/connectivity_copilot",
                glue + "table/connectivity_copilot/proxy_events",
            ],
        ),
        allow(["s3:GetBucketLocation"], S3),
        allow(
            ["s3:ListBucket"],
            S3,
            {
                "StringLike": {
                    "s3:prefix": [
                        "warehouse/proxy_events",
                        "warehouse/proxy_events/*",
                        "athena-results",
                        "athena-results/*",
                    ]
                }
            },
        ),
        allow(
            ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
            [S3 + "/warehouse/proxy_events/*", S3 + "/athena-results/*"],
        ),
    ]


def boundary(kind):
    if kind not in ROLES:
        raise ValueError("unknown_role")
    control = DDB + "control"
    statements = [
        allow(["dynamodb:GetItem", "dynamodb:ConditionCheckItem"], [DDB + "users", DDB + "hosts", control]),
        allow(["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query"], control),
        allow(
            ["logs:CreateLogStream", "logs:PutLogEvents"],
            f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/connectivity-copilot-proxy-{kind}:*",
        ),
    ]
    if kind in {"dispatcher", "purge"}:
        statements.append(allow(["dynamodb:Query"], control + "/index/PendingJobs"))
    if kind == "dispatcher":
        statements.append(allow(["sqs:SendMessage"], QUEUE))
    if kind in {"ingest", "consumer", "purge"}:
        statements.append(
            allow(
                ["s3:GetObject", "s3:GetObjectVersion"],
                [S3 + "/proxy-raw/*"] + ([S3 + "/proxy-evidence/*"] if kind != "ingest" else []),
            )
        )
    if kind == "ingest":
        statements.append(allow(["s3:PutObject"], S3 + "/proxy-raw/*"))
    elif kind == "consumer":
        statements.append(allow(["s3:PutObject"], S3 + "/proxy-evidence/*"))
    if kind in {"consumer", "purge"}:
        statements.extend(sql_permissions())
        statements.append(
            allow(
                [
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                ],
                WG,
            )
        )
    if kind == "consumer":
        statements.append(allow(["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], QUEUE))
    if kind == "purge":
        statements.extend(
            [
                allow(
                    ["s3:ListBucketVersions"],
                    S3,
                    {"StringLike": {"s3:prefix": ["proxy-raw/*", "proxy-evidence/*"]}},
                ),
                allow(
                    ["s3:DeleteObject", "s3:DeleteObjectVersion"],
                    [S3 + "/proxy-raw/*", S3 + "/proxy-evidence/*"],
                ),
            ]
        )
    return document(statements)


def resource(kind, properties, **extra):
    return {
        "Type": kind,
        "Properties": properties,
        "DeletionPolicy": "Retain",
        "UpdateReplacePolicy": "Retain",
        **extra,
    }


def template(baselines, artifact_key, artifact_version, api_id="vlmj7ea8uh"):
    """Create an inert plan: reserved concurrency zero, no routes or pollers active."""
    if set(baselines) != set(ROLES):
        raise ValueError("one_autopilot_policy_per_role_required")
    if not re.fullmatch(r"artifacts/[a-zA-Z0-9/_-]+[a-f0-9]{64}\.zip", artifact_key):
        raise ValueError("content_addressed_artifact_required")
    if not artifact_version or artifact_version == "null":
        raise ValueError("versioned_artifact_required")
    resources = {}
    resources["ProxyDeadLetterQueue"] = resource(
        "AWS::SQS::Queue",
        {
            "QueueName": "connectivity-copilot-proxy-dlq",
            "SqsManagedSseEnabled": True,
            "MessageRetentionPeriod": 1209600,
        },
    )
    resources["ProxyJobsQueue"] = resource(
        "AWS::SQS::Queue",
        {
            "QueueName": "connectivity-copilot-proxy-jobs",
            "SqsManagedSseEnabled": True,
            "VisibilityTimeout": 5400,
            "MessageRetentionPeriod": 345600,
            "RedrivePolicy": {
                "deadLetterTargetArn": {"Fn::GetAtt": ["ProxyDeadLetterQueue", "Arn"]},
                "maxReceiveCount": 5,
            },
        },
    )
    fields = [
        {
            "Id": index,
            "Name": name,
            "Required": False,
            "Type": {"bigint": "long", "int": "int"}.get(kind.lower(), kind.lower()),
        }
        for index, (name, kind) in enumerate(COLUMNS.items(), 1)
    ]
    ids = {field["Name"]: field["Id"] for field in fields}
    resources["ProxyEventsTable"] = resource(
        "AWS::Glue::Table",
        {
            "CatalogId": ACCOUNT,
            "DatabaseName": "connectivity_copilot",
            # Glue rejects metadata in both TableInput and IcebergTableInput.
            # Use the CFN top-level Name when Iceberg owns the full metadata.
            "Name": "proxy_events",
            "OpenTableFormatInput": {
                "IcebergInput": {
                    "MetadataOperation": "CREATE",
                    "Version": "2",
                    "IcebergTableInput": {
                        "Location": LOCATION,
                        "Schema": {"Type": "struct", "SchemaId": 0, "Fields": fields},
                        "PartitionSpec": {
                            "SpecId": 0,
                            "Fields": [
                                {
                                    "FieldId": 1000 + i,
                                    "SourceId": ids[name],
                                    "Name": partition,
                                    "Transform": transform,
                                }
                                for i, (name, partition, transform) in enumerate(
                                    [
                                        ("observed_at", "observed_at_day", "day"),
                                        ("user_id", "user_id", "identity"),
                                        ("namespace_id", "namespace_id", "identity"),
                                    ]
                                )
                            ],
                        },
                        "Properties": {
                            "write.format.default": "parquet",
                            "write.parquet.compression-codec": "zstd",
                        },
                    },
                }
            },
        },
    )
    for kind in ROLES:
        name = "Proxy" + kind.title()
        policy = baselines[kind]
        if policy.get("Version") != "2012-10-17" or not isinstance(policy.get("Statement"), list):
            raise ValueError("invalid_autopilot_policy")
        resources[name + "Boundary"] = resource(
            "AWS::IAM::ManagedPolicy",
            {
                "ManagedPolicyName": f"connectivity-copilot-proxy-{kind}-boundary",
                "PolicyDocument": boundary(kind),
            },
        )
        extras = sql_permissions() if kind in {"consumer", "purge"} else []
        if kind == "consumer":
            # Lambda's SQS event source polls on behalf of the execution role;
            # these operations do not appear as SDK calls in application code.
            extras.append(allow(["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], QUEUE))
        # Logging is an explicit Lambda platform permission, outside source analysis.
        extras.append(boundary(kind)["Statement"][2])
        resources[name + "Role"] = resource(
            "AWS::IAM::Role",
            {
                "RoleName": f"connectivity-copilot-proxy-{kind}",
                "PermissionsBoundary": {"Ref": name + "Boundary"},
                "AssumeRolePolicyDocument": document(
                    [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "lambda.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                        }
                    ]
                ),
                "Policies": [
                    {"PolicyName": "AutopilotGenerated", "PolicyDocument": copy.deepcopy(policy)},
                    {"PolicyName": "SqlAndPlatformDependencies", "PolicyDocument": document(extras)},
                ],
            },
        )
        resources[name + "Log"] = resource(
            "AWS::Logs::LogGroup",
            {
                "LogGroupName": f"/aws/lambda/connectivity-copilot-proxy-{kind}",
                "RetentionInDays": 14,
            },
        )
        env: dict[str, object] = {
            "LAKE_BUCKET": BUCKET,
            "PROXY_WORKER_TIMEOUT_SECONDS": "900",
            "PROXY_MANAGEMENT_ENABLED": "0",
        }
        if kind == "dispatcher":
            env["PROXY_JOBS_QUEUE_URL"] = {"Ref": "ProxyJobsQueue"}
        resources[name + "Function"] = resource(
            "AWS::Lambda::Function",
            {
                "FunctionName": f"connectivity-copilot-proxy-{kind}",
                "Runtime": "python3.12",
                "Handler": f"proxy_runtime.{kind}_handler",
                "Role": {"Fn::GetAtt": [name + "Role", "Arn"]},
                "Code": {"S3Bucket": BUCKET, "S3Key": artifact_key, "S3ObjectVersion": artifact_version},
                "Timeout": 900 if kind in {"consumer", "purge"} else 29,
                "MemorySize": 512,
                "ReservedConcurrentExecutions": 0,
                "Environment": {"Variables": env},
            },
            DependsOn=[name + "Log"],
        )
    resources["ProxyConsumerMapping"] = resource(
        "AWS::Lambda::EventSourceMapping",
        {
            "EventSourceArn": {"Fn::GetAtt": ["ProxyJobsQueue", "Arn"]},
            "FunctionName": {"Ref": "ProxyConsumerFunction"},
            "Enabled": False,
            "BatchSize": 1,
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
        },
    )
    # EventBridge rules require no extra execution role. They remain disabled.
    for kind in ("dispatcher", "purge"):
        name = "Proxy" + kind.title()
        resources[name + "Schedule"] = resource(
            "AWS::Events::Rule",
            {
                "Name": f"connectivity-copilot-proxy-{kind}",
                "ScheduleExpression": "rate(1 minute)",
                "State": "DISABLED",
                "Targets": [
                    {
                        "Id": kind,
                        "Arn": {"Fn::GetAtt": [name + "Function", "Arn"]},
                        "RetryPolicy": {"MaximumRetryAttempts": 2, "MaximumEventAgeInSeconds": 300},
                    }
                ],
            },
        )
        resources[name + "Permission"] = resource(
            "AWS::Lambda::Permission",
            {
                "Action": "lambda:InvokeFunction",
                "Principal": "events.amazonaws.com",
                "SourceAccount": ACCOUNT,
                "SourceArn": {"Fn::GetAtt": [name + "Schedule", "Arn"]},
                "FunctionName": {"Ref": name + "Function"},
            },
        )
    resources["ProxyIngressIntegration"] = resource(
        "AWS::ApiGatewayV2::Integration",
        {
            "ApiId": api_id,
            "IntegrationType": "AWS_PROXY",
            "PayloadFormatVersion": "2.0",
            "IntegrationUri": {"Fn::GetAtt": ["ProxyIngestFunction", "Arn"]},
            "TimeoutInMillis": 29000,
        },
    )
    # Routes intentionally absent: no new public traffic before negative IAM/auth tests.
    resources["ProxyIngressPermission"] = resource(
        "AWS::Lambda::Permission",
        {
            "Action": "lambda:InvokeFunction",
            "Principal": "apigateway.amazonaws.com",
            "SourceAccount": ACCOUNT,
            "SourceArn": f"arn:aws:execute-api:{REGION}:{ACCOUNT}:{api_id}/*/POST/v1/ingest/*",
            "FunctionName": {"Ref": "ProxyIngestFunction"},
        },
    )
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Additive inactive Cauce release; existing resources referenced only",
        "Resources": resources,
    }


def guard_changes(changes, *, additive=True):
    """Call with ALL pages of describe_change_set, never only its first page."""
    for item in changes:
        change = item.get("ResourceChange", {})
        if not change.get("LogicalResourceId", "").startswith("Proxy"):
            raise ValueError("foreign_resource_change")
        if change.get("Replacement") not in {None, "False"}:
            raise ValueError("replacement_forbidden")
        if change.get("Action") != ("Add" if additive else "Modify"):
            raise ValueError("unexpected_resource_action")


def write_plan(path, policies, artifact_key, version):
    path.write_text(json.dumps(template(policies, artifact_key, version), indent=2) + "\n")
