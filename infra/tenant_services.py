"""Isolated Phase 2 services. Scheduler remains disabled until verified cutover."""

import aws_cdk as cdk
from artifact_pins import services_code

ACCOUNT = "414135856271"
REGION = "us-east-1"
BASE = "arn:aws:"
LAKE = f"connectivity-copilot-{ACCOUNT}-{REGION}"
S3 = f"arn:aws:s3:::{LAKE}"
DDB = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/connectivity-copilot-"
AGENT = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/connectivity_copilot-335t2IFSMl"


def allow(actions, resources, condition=None):
    result = {"Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        result["Condition"] = condition
    return result


def services(stack, config):
    def resource(name, kind, properties):
        if name == "TenantWorkerRole" and reviewed_worker is not None:
            from worker_baseline import reconcile_worker_properties

            properties = reconcile_worker_properties(properties, reviewed_worker)
        value = cdk.CfnResource(stack, name, type=kind, properties=properties)
        value.override_logical_id(name)
        value.apply_removal_policy(cdk.RemovalPolicy.RETAIN)
        return value

    reviewed_worker = None
    if config.get("WorkerBaselineEnabled"):
        if config.get("ProxyManagementEnabled"):
            raise ValueError("worker_baseline_does_not_approve_proxy_management")
        from worker_baseline import reviewed_worker_resources
        from worker_iam_guard import BOUNDARY

        reviewed_worker = reviewed_worker_resources()
        # Match the exact approved IAM change set. Its boundary intentionally
        # has no Retain policy; adding one would be a separate lifecycle delta.
        boundary = reviewed_worker[BOUNDARY]
        value = cdk.CfnResource(stack, BOUNDARY, type=boundary["Type"], properties=boundary["Properties"])
        value.override_logical_id(BOUNDARY)

    users, hosts, control = [DDB + name for name in ["users", "hosts", "control"]]
    queue = config["JobsQueueArn"]
    key = config["ServiceKeyArn"]
    pool = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/{config['UserPoolId']}"
    state_read = [
        allow(["dynamodb:GetItem"], [users, control]),
        allow(["dynamodb:GetItem", "dynamodb:Query"], hosts),
    ]
    tenant_objects = [
        S3 + "/" + prefix + "/*" for prefix in ["tenant-raw", "tenant-cache", "tenant-evidence"]
    ]
    prefix_condition = {
        "StringLike": {
            "s3:prefix": [
                "tenant-raw/*",
                "tenant-cache/*",
                "tenant-evidence/*",
                "warehouse/tenant_measurements/*",
                "warehouse/tenant_measurements/",
                "warehouse/tenant_measurements",
                "athena-results/*",
                "athena-results/",
                "athena-results",
            ]
        }
    }
    analytics = [
        allow(
            [
                "athena:StartQueryExecution",
                "athena:GetQueryExecution",
                "athena:GetQueryResults",
                "athena:StopQueryExecution",
            ],
            f"arn:aws:athena:{REGION}:{ACCOUNT}:workgroup/connectivity-copilot",
        ),
        allow(
            ["glue:GetDatabase", "glue:GetTable", "glue:GetPartitions", "glue:UpdateTable"],
            [
                f"arn:aws:glue:{REGION}:{ACCOUNT}:catalog",
                f"arn:aws:glue:{REGION}:{ACCOUNT}:database/connectivity_copilot",
                f"arn:aws:glue:{REGION}:{ACCOUNT}:table/connectivity_copilot/tenant_measurements",
            ],
        ),
        allow(["s3:GetBucketLocation"], S3),
        allow(["s3:ListBucket", "s3:ListBucketVersions"], S3, prefix_condition),
        allow(
            ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
            [S3 + "/warehouse/tenant_measurements/*", S3 + "/athena-results/*"],
        ),
    ]
    api_policy = state_read + [
        allow(["dynamodb:PutItem", "dynamodb:UpdateItem"], [users, hosts, control]),
        allow(["s3:GetObject", "s3:DeleteObject"], [S3 + "/tenant-cache/*", S3 + "/tenant-evidence/*"]),
        allow(["sqs:SendMessage"], queue),
        allow(["cognito-idp:AdminDeleteUser"], pool),
    ]
    dispatch_policy = state_read + [
        allow(["dynamodb:Scan"], hosts),
        allow(["dynamodb:Query"], control + "/index/PendingJobs"),
        allow(["dynamodb:UpdateItem", "dynamodb:PutItem"], [hosts, control]),
        allow(["sqs:SendMessage"], queue),
    ]
    worker_policy = (
        state_read
        + analytics
        + [
            allow(["dynamodb:PutItem", "dynamodb:UpdateItem"], [hosts, control, users]),
            allow(["dynamodb:DeleteItem"], hosts),
            allow(
                ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"], tenant_objects
            ),
            allow(["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], queue),
            allow(["kms:Sign"], key),
            allow(["cognito-idp:AdminDeleteUser"], pool),
            allow(["bedrock-agentcore:InvokeAgentRuntime"], [AGENT, AGENT + "/runtime-endpoint/DEFAULT"]),
        ]
    )
    if config.get("ProxyManagementEnabled"):
        management = [
            allow(["dynamodb:Query"], control),
            allow(["dynamodb:ConditionCheckItem"], [users, hosts, control]),
        ]
        api_policy += management + [
            allow(["s3:GetObject", "s3:GetObjectVersion"], S3 + "/proxy-evidence/*"),
        ]
        worker_policy += management
    tool_policy = state_read + [
        allow(["s3:GetObject"], S3 + "/tenant-evidence/*"),
        allow(["kms:GetPublicKey"], key),
    ]
    env = {
        "LAKE_BUCKET": LAKE,
        "USER_POOL_ID": config["UserPoolId"],
        "COGNITO_ISSUER": config["Issuer"],
        "COGNITO_CLIENT_ID": config["ClientId"],
        "JOBS_QUEUE_URL": config["JobsQueueUrl"],
        "SERVICE_KEY_ARN": key,
        "AGENT_RUNTIME_ARN": AGENT,
        "GLOBAL_DAILY_BUDGET_MICROUSD": "750000",
        "ANALYSIS_ENABLED": "1" if config.get("AgentTenantReady") else "0",
    }

    def function(logical, suffix, handler, statements, timeout, memory, concurrency):
        name = "connectivity-copilot-" + suffix
        logs = resource(
            logical + "Logs",
            "AWS::Logs::LogGroup",
            {"LogGroupName": "/aws/lambda/" + name, "RetentionInDays": 7},
        )
        role = resource(
            logical + "Role",
            "AWS::IAM::Role",
            {
                "RoleName": name,
                "AssumeRolePolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "lambda.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                        }
                    ],
                },
                "Policies": [
                    {
                        "PolicyName": "TenantResources",
                        "PolicyDocument": {
                            "Version": "2012-10-17",
                            "Statement": [
                                allow(
                                    ["logs:CreateLogStream", "logs:PutLogEvents"],
                                    f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/{name}:*",
                                )
                            ]
                            + statements,
                        },
                    }
                ],
            },
        )
        fn = resource(
            logical,
            "AWS::Lambda::Function",
            {
                "FunctionName": name,
                "Runtime": "python3.12",
                "Architectures": ["x86_64"],
                "Handler": handler,
                "Role": role.get_att("Arn").to_string(),
                "Timeout": timeout,
                "MemorySize": memory,
                "ReservedConcurrentExecutions": concurrency,
                "Code": services_code(config, LAKE, logical),
                "Environment": {"Variables": env},
            },
        )
        if config.get("ProxyManagementEnabled") and logical in {"TenantApi", "TenantWorker"}:
            fn.add_property_override("Environment.Variables.PROXY_MANAGEMENT_ENABLED", "1")
        if config.get("McpEnabled") and logical == "TenantApi":
            fn.add_property_override("Environment.Variables.MCP_ENABLED", "1")
        fn.add_dependency(logs)
        return fn

    api = function("TenantApi", "tenant-api", "tenant_api.handler", api_policy, 29, 256, 3)
    dispatcher = function(
        "TenantDispatcher", "tenant-dispatcher", "tenant_workers.dispatch", dispatch_policy, 60, 256, 1
    )
    worker = function("TenantWorker", "tenant-worker", "tenant_workers.handler", worker_policy, 300, 512, 1)
    maintenance_policy = analytics + [
        allow(
            ["dynamodb:GetItem"], control, {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["SYSTEM"]}}
        ),
        allow(
            ["glue:GetTable", "glue:GetPartitions", "glue:UpdateTable"],
            f"arn:aws:glue:{REGION}:{ACCOUNT}:table/connectivity_copilot/measurements",
        ),
        allow(
            ["s3:ListBucket", "s3:ListBucketVersions"],
            S3,
            {
                "StringLike": {
                    "s3:prefix": [
                        "warehouse/measurements",
                        "warehouse/measurements/",
                        "warehouse/measurements/*",
                        "raw/measurements/*",
                        "evidence/*",
                        "public/*",
                    ]
                }
            },
        ),
        allow(["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], S3 + "/warehouse/measurements/*"),
        allow(
            ["s3:DeleteObject", "s3:DeleteObjectVersion"],
            [S3 + "/raw/measurements/*", S3 + "/evidence/*", S3 + "/public/*"],
        ),
    ]
    if config.get("AdminSub"):
        maintenance_policy.append(
            allow(
                ["dynamodb:GetItem"],
                users,
                {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": [config["AdminSub"]]}},
            )
        )
    maintenance = function(
        "TenantMaintenance",
        "tenant-maintenance",
        "tenant_workers.maintenance",
        maintenance_policy,
        300,
        256,
        1,
    )
    function("TenantTool", "tenant-tool", "tenant_workers.tool", tool_policy, 30, 256, 2)
    resource(
        "TenantJobsMapping",
        "AWS::Lambda::EventSourceMapping",
        {
            "EventSourceArn": queue,
            "FunctionName": worker.ref,
            "Enabled": True,
            "BatchSize": 1,
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
        },
    )
    authorizer = resource(
        "TenantAuthorizer",
        "AWS::ApiGatewayV2::Authorizer",
        {
            "ApiId": "vlmj7ea8uh",
            "Name": "ConnectivityCognito",
            "AuthorizerType": "JWT",
            "IdentitySource": ["$request.header.Authorization"],
            "JwtConfiguration": {"Audience": [config["ClientId"]], "Issuer": config["Issuer"]},
        },
    )
    integration = resource(
        "TenantApiIntegration",
        "AWS::ApiGatewayV2::Integration",
        {
            "ApiId": "vlmj7ea8uh",
            "IntegrationType": "AWS_PROXY",
            "IntegrationUri": api.get_att("Arn").to_string(),
            "PayloadFormatVersion": "2.0",
            "TimeoutInMillis": 29000,
        },
    )
    resource(
        "TenantApiRoute",
        "AWS::ApiGatewayV2::Route",
        {
            "ApiId": "vlmj7ea8uh",
            "RouteKey": "ANY /v1/{proxy+}",
            "AuthorizationType": "JWT",
            "AuthorizerId": authorizer.ref,
            "AuthorizationScopes": ["aws.cognito.signin.user.admin"],
            "Target": cdk.Fn.join("", ["integrations/", integration.ref]),
        },
    )
    for logical, original in config.get("LegacyImportedRoutes", {}).items():
        properties = dict(original["properties"])
        if config.get("TenantActive"):
            properties.update(
                AuthorizationType="JWT",
                AuthorizerId=authorizer.ref,
                AuthorizationScopes=["aws.cognito.signin.user.admin"],
                Target=cdk.Fn.join("", ["integrations/", integration.ref]),
            )
        resource(logical, "AWS::ApiGatewayV2::Route", properties)
    for path in ["overview", "diagnosis", "agent", "measurements"]:
        resource(
            "LegacyReadPermission" + path.title(),
            "AWS::Lambda::Permission",
            {
                "FunctionName": api.ref,
                "Principal": "apigateway.amazonaws.com",
                "Action": "lambda:InvokeFunction",
                "SourceAccount": ACCOUNT,
                "SourceArn": f"arn:aws:execute-api:{REGION}:{ACCOUNT}:vlmj7ea8uh/*/GET/{path}",
            },
        )
    resource(
        "TenantApiPermission",
        "AWS::Lambda::Permission",
        {
            "FunctionName": api.ref,
            "Principal": "apigateway.amazonaws.com",
            "Action": "lambda:InvokeFunction",
            "SourceAccount": ACCOUNT,
            "SourceArn": f"arn:aws:execute-api:{REGION}:{ACCOUNT}:vlmj7ea8uh/*/*/v1/*",
        },
    )
    schedule_role = resource(
        "TenantScheduleRole",
        "AWS::IAM::Role",
        {
            "RoleName": "connectivity-copilot-tenant-scheduler",
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "scheduler.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": ACCOUNT},
                            "ArnEquals": {
                                "aws:SourceArn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule-group/connectivity-copilot"
                            },
                        },
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "DispatchOnly",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            allow(["lambda:InvokeFunction"], dispatcher.get_att("Arn").to_string()),
                            allow(
                                ["sqs:SendMessage"],
                                f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-tenant-failures",
                            ),
                        ],
                    },
                }
            ],
        },
    )
    resource(
        "TenantSchedule",
        "AWS::Scheduler::Schedule",
        {
            "Name": "connectivity-tenant-dispatch",
            "GroupName": "connectivity-copilot",
            "ScheduleExpression": "rate(5 minutes)",
            "State": "ENABLED" if config.get("TenantActive") else "DISABLED",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "Arn": dispatcher.get_att("Arn").to_string(),
                "RoleArn": schedule_role.get_att("Arn").to_string(),
                "Input": "{}",
                "RetryPolicy": {"MaximumRetryAttempts": 2, "MaximumEventAgeInSeconds": 300},
                "DeadLetterConfig": {
                    "Arn": f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-tenant-failures"
                },
            },
        },
    )

    maintenance_role = resource(
        "TenantMaintenanceScheduleRole",
        "AWS::IAM::Role",
        {
            "RoleName": "connectivity-copilot-tenant-maintenance-scheduler",
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "scheduler.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": ACCOUNT},
                            "ArnEquals": {
                                "aws:SourceArn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule-group/connectivity-copilot"
                            },
                        },
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "RetentionOnly",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            allow(["lambda:InvokeFunction"], maintenance.get_att("Arn").to_string()),
                            allow(
                                ["sqs:SendMessage"],
                                f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-tenant-failures",
                            ),
                        ],
                    },
                }
            ],
        },
    )
    resource(
        "TenantRetentionSchedule",
        "AWS::Scheduler::Schedule",
        {
            "Name": "connectivity-tenant-retention",
            "GroupName": "connectivity-copilot",
            "ScheduleExpression": "cron(0 4 * * ? *)",
            "State": "ENABLED"
            if config.get("TenantActive") and config.get("RetentionEnabled")
            else "DISABLED",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "Target": {
                "Arn": maintenance.get_att("Arn").to_string(),
                "RoleArn": maintenance_role.get_att("Arn").to_string(),
                "Input": "{}",
                "RetryPolicy": {"MaximumRetryAttempts": 1, "MaximumEventAgeInSeconds": 3600},
                "DeadLetterConfig": {
                    "Arn": f"arn:aws:sqs:{REGION}:{ACCOUNT}:connectivity-copilot-tenant-failures"
                },
            },
        },
    )
