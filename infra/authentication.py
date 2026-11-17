"""Phase 2 isolated identity and tenant state. No existing demo routes are changed here."""

import json
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_kms as kms

ADMIN_EMAIL = "oscar.bahamonde.dev@gmail.com"
DOMAIN_PREFIX = "connectivity-copilot-414135856271"


def foundation(stack, importing=False):
    def resource(name, kind, properties):
        item = cdk.CfnResource(stack, name, type=kind, properties=properties)
        item.override_logical_id(name)
        item.apply_removal_policy(cdk.RemovalPolicy.RETAIN)
        return item

    pool = resource(
        "UserPool",
        "AWS::Cognito::UserPool",
        {
            "UserPoolName": "connectivity-copilot",
            "UserPoolTier": "LITE",
            "DeletionProtection": "ACTIVE",
            "UsernameAttributes": ["email"],
            "UsernameConfiguration": {"CaseSensitive": False},
            "AutoVerifiedAttributes": ["email"],
            "UserAttributeUpdateSettings": {"AttributesRequireVerificationBeforeUpdate": ["email"]},
            "Schema": [{"Name": "email", "AttributeDataType": "String", "Required": True, "Mutable": True}],
            "Policies": {
                "PasswordPolicy": {
                    "MinimumLength": 12,
                    "RequireLowercase": True,
                    "RequireUppercase": True,
                    "RequireNumbers": True,
                    "RequireSymbols": True,
                    "TemporaryPasswordValidityDays": 1,
                }
            },
            "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": False},
            "AccountRecoverySetting": {"RecoveryMechanisms": [{"Name": "verified_email", "Priority": 1}]},
            "EmailConfiguration": {"EmailSendingAccount": "COGNITO_DEFAULT"},
            "VerificationMessageTemplate": {"DefaultEmailOption": "CONFIRM_WITH_CODE"},
            "MfaConfiguration": "OPTIONAL",
            "EnabledMfas": ["SOFTWARE_TOKEN_MFA"],
            "UserPoolTags": {"Project": "ConnectivityCopilot"},
        },
    )
    config_file = Path(__file__).with_name("auth-config.json")
    config = json.loads(config_file.read_text()) if config_file.exists() else {}
    if not importing and config.get("HooksArtifact"):
        hook(stack, resource, pool, config)
    google = None
    if not importing and config.get("GoogleConfigured"):
        secret_name = "connectivity-copilot/google-oauth"
        google = resource(
            "GoogleProvider",
            "AWS::Cognito::UserPoolIdentityProvider",
            {
                "UserPoolId": pool.ref,
                "ProviderName": "Google",
                "ProviderType": "Google",
                "ProviderDetails": {
                    "client_id": "{{resolve:secretsmanager:" + secret_name + ":SecretString:client_id}}",
                    "client_secret": "{{resolve:secretsmanager:"
                    + secret_name
                    + ":SecretString:client_secret}}",
                    "authorize_scopes": "openid email profile",
                },
                "AttributeMapping": {"email": "email", "email_verified": "email_verified"},
            },
        )
    client = None
    if not importing:
        client = resource(
            "WebClient",
            "AWS::Cognito::UserPoolClient",
            {
                "ClientName": "connectivity-browser-pkce",
                "UserPoolId": pool.ref,
                "GenerateSecret": False,
                "ReadAttributes": ["sub", "email", "email_verified"],
                "WriteAttributes": ["email"],
                "AllowedOAuthFlowsUserPoolClient": True,
                "AllowedOAuthFlows": ["code"],
                "AllowedOAuthScopes": ["openid", "email", "profile", "aws.cognito.signin.user.admin"],
                "SupportedIdentityProviders": ["COGNITO"]
                + (["Google"] if config.get("GoogleEnabled") else []),
                "CallbackURLs": ["https://connectivity.oscarbahamonde.com/auth/callback"],
                "LogoutURLs": ["https://connectivity.oscarbahamonde.com/"],
                "PreventUserExistenceErrors": "ENABLED",
                "EnableTokenRevocation": True,
                "AccessTokenValidity": 5,
                "IdTokenValidity": 5,
                "RefreshTokenValidity": 1,
                "TokenValidityUnits": {
                    "AccessToken": "minutes",
                    "IdToken": "minutes",
                    "RefreshToken": "days",
                },
                "ExplicitAuthFlows": [
                    "ALLOW_USER_SRP_AUTH",
                    "ALLOW_USER_PASSWORD_AUTH",
                    "ALLOW_REFRESH_TOKEN_AUTH",
                ],
                "AuthSessionValidity": 3,
            },
        )
    if client is not None and google is not None:
        client.add_dependency(google)
    if not importing:
        resource(
            "LoginDomain",
            "AWS::Cognito::UserPoolDomain",
            {"Domain": DOMAIN_PREFIX, "UserPoolId": pool.ref, "ManagedLoginVersion": 1},
        )
        resource(
            "AdminGroup",
            "AWS::Cognito::UserPoolGroup",
            {"GroupName": "admin", "Description": "Verified project owner only", "UserPoolId": pool.ref},
        )
    if not importing:
        resource(
            "UserGroup",
            "AWS::Cognito::UserPoolGroup",
            {
                "GroupName": "user",
                "Description": "Verified application user",
                "UserPoolId": pool.ref,
            },
        )
    tables = {}
    for name, physical, partition, sort in [
        ("Users", "connectivity-copilot-users", "user_id", None),
        ("Hosts", "connectivity-copilot-hosts", "user_id", "host_id"),
        ("Control", "connectivity-copilot-control", "pk", "sk"),
    ]:
        keys = [{"AttributeName": partition, "KeyType": "HASH"}]
        definitions = [{"AttributeName": partition, "AttributeType": "S"}]
        if sort:
            keys.append({"AttributeName": sort, "KeyType": "RANGE"})
            definitions.append({"AttributeName": sort, "AttributeType": "S"})
        props = {
            "TableName": physical,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": definitions,
            "KeySchema": keys,
            "SSESpecification": {"SSEEnabled": True},
            "PointInTimeRecoverySpecification": {
                "PointInTimeRecoveryEnabled": True,
                "RecoveryPeriodInDays": 7,
            },
            "Tags": [{"Key": "Project", "Value": "ConnectivityCopilot"}],
        }
        if name == "Control":
            definitions.extend(
                [
                    {"AttributeName": "dispatch_state", "AttributeType": "S"},
                    {"AttributeName": "created_epoch", "AttributeType": "N"},
                ]
            )
            props["GlobalSecondaryIndexes"] = [
                {
                    "IndexName": "PendingJobs",
                    "KeySchema": [
                        {"AttributeName": "dispatch_state", "KeyType": "HASH"},
                        {"AttributeName": "created_epoch", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ]
            props["TimeToLiveSpecification"] = {"AttributeName": "ttl", "Enabled": True}
        tables[name] = resource(name, "AWS::DynamoDB::Table", props)
    dlq = resource(
        "TenantFailures",
        "AWS::SQS::Queue",
        {
            "QueueName": "connectivity-copilot-tenant-failures",
            "SqsManagedSseEnabled": True,
            "MessageRetentionPeriod": 1209600,
        },
    )
    jobs = resource(
        "Jobs",
        "AWS::SQS::Queue",
        {
            "QueueName": "connectivity-copilot-jobs",
            "SqsManagedSseEnabled": True,
            "VisibilityTimeout": 1800,
            "MessageRetentionPeriod": 345600,
            "RedrivePolicy": {"deadLetterTargetArn": dlq.get_att("Arn"), "maxReceiveCount": 3},
        },
    )
    signing_key = kms.Key(
        stack,
        "ServiceContextKey",
        key_spec=kms.KeySpec.RSA_2048,
        key_usage=kms.KeyUsage.SIGN_VERIFY,
        removal_policy=cdk.RemovalPolicy.RETAIN,
        description="Connectivity short-lived signed tenant job context; private key never exported",
    )
    secret = resource(
        "GoogleOAuth",
        "AWS::SecretsManager::Secret",
        {
            "Name": "connectivity-copilot/google-oauth",
            "Description": "New Google OAuth configuration uploaded opaquely; no secret values in source",
            "Tags": [{"Key": "Project", "Value": "ConnectivityCopilot"}],
        },
    )
    values = {
        "UserPoolId": pool.ref,
        "Issuer": cdk.Fn.join("", ["https://cognito-idp.us-east-1.amazonaws.com/", pool.ref]),
        "Domain": f"https://{DOMAIN_PREFIX}.auth.us-east-1.amazoncognito.com",
        "UsersTable": tables["Users"].ref,
        "HostsTable": tables["Hosts"].ref,
        "ControlTable": tables["Control"].ref,
        "JobsQueueUrl": jobs.ref,
        "JobsQueueArn": jobs.get_att("Arn").to_string(),
        "ServiceKeyArn": signing_key.key_arn,
        "GoogleSecretArn": secret.ref,
    }
    if client is not None:
        values["ClientId"] = client.ref
    if not importing:
        for name, value in values.items():
            cdk.CfnOutput(stack, name, value=value)
    return pool, client, values


def hook(stack, resource, pool, config):
    """Literal existing pool ARN avoids a pool/function/role dependency cycle."""
    pool_id = config["UserPoolId"]
    pool_arn = "arn:aws:cognito-idp:us-east-1:414135856271:userpool/" + pool_id
    control = "arn:aws:dynamodb:us-east-1:414135856271:table/connectivity-copilot-control"
    logs = "arn:aws:logs:us-east-1:414135856271:log-group:/aws/lambda/connectivity-copilot-identity-hooks:*"
    resource(
        "IdentityHookLogs",
        "AWS::Logs::LogGroup",
        {
            "LogGroupName": "/aws/lambda/connectivity-copilot-identity-hooks",
            "RetentionInDays": 7,
        },
    )
    role = resource(
        "IdentityHookRole",
        "AWS::IAM::Role",
        {
            "RoleName": "connectivity-copilot-identity-hooks",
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
                    "PolicyName": "BoundedIdentityHooks",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Effect": "Allow",
                                "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                                "Resource": logs,
                            },
                            {
                                "Effect": "Allow",
                                "Action": [
                                    "dynamodb:GetItem",
                                    "dynamodb:Query",
                                    "dynamodb:PutItem",
                                    "dynamodb:UpdateItem",
                                ],
                                "Resource": control,
                                "Condition": {
                                    "ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["REGISTRATION"]}
                                },
                            },
                            {
                                "Effect": "Allow",
                                "Action": ["cognito-idp:ListUsers", "cognito-idp:AdminLinkProviderForUser"],
                                "Resource": pool_arn,
                            },
                        ],
                    },
                }
            ],
        },
    )
    fn = resource(
        "IdentityHook",
        "AWS::Lambda::Function",
        {
            "FunctionName": "connectivity-copilot-identity-hooks",
            "Runtime": "python3.12",
            "Architectures": ["x86_64"],
            "Handler": "auth_triggers.handler",
            "Role": role.get_att("Arn").to_string(),
            "Timeout": 5,
            "MemorySize": 256,
            "ReservedConcurrentExecutions": 3,
            "Code": {
                "S3Bucket": "connectivity-copilot-414135856271-us-east-1",
                "S3Key": config["HooksArtifact"],
            },
            "Environment": {"Variables": {"USER_POOL_ID": pool_id}},
        },
    )
    permission = resource(
        "IdentityHookPermission",
        "AWS::Lambda::Permission",
        {
            "FunctionName": fn.ref,
            "Action": "lambda:InvokeFunction",
            "Principal": "cognito-idp.amazonaws.com",
            "SourceArn": pool_arn,
            "SourceAccount": "414135856271",
        },
    )
    pool.add_property_override(
        "LambdaConfig",
        {
            "PreSignUp": fn.get_att("Arn").to_string(),
            "PostConfirmation": fn.get_att("Arn").to_string(),
            "PreTokenGeneration": fn.get_att("Arn").to_string(),
        },
    )
    pool.add_dependency(permission)
