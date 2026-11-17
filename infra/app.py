"""Adopt existing runtime/functions/roles; reference, never recreate, the existing lake and API."""

import json
import os
from pathlib import Path

import aws_cdk as cdk
from artifact_pins import agent_code
from aws_cdk import aws_kms as kms
from aws_cdk import aws_s3 as s3

ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "414135856271"
REGION = "us-east-1"
LAKE = f"connectivity-copilot-{ACCOUNT}-{REGION}"
IMPORTING = os.environ.get("COPILOT_IMPORT") == "1"
base = json.loads((ROOT / "infra/cdk/baseline.json").read_text())
auth_config_file = ROOT / "infra/auth-config.json"
auth_config = json.loads(auth_config_file.read_text()) if auth_config_file.exists() else {}
manifest = base["artifacts"] if IMPORTING else json.loads((ROOT / ".build/manifest.json").read_text())
app = cdk.App(outdir=str(ROOT / "cdk.out"))


def stack(name):
    return cdk.Stack(
        app,
        name,
        env=cdk.Environment(account=ACCOUNT, region=REGION),
        termination_protection=True,
        synthesizer=cdk.CliCredentialsStackSynthesizer(
            qualifier="ccopilot", file_assets_bucket_name=f"connectivity-copilot-cdk-{ACCOUNT}-{REGION}"
        ),
    )


runtime = stack("ConnectivityCopilotRuntime")
for name, props in base["resources"].items():
    props = json.loads(json.dumps(props))
    if not IMPORTING:
        if props["Type"] == "AWS::Lambda::Function":
            if name == "CollectorFunction" and auth_config.get("TenantActive"):
                props["Properties"]["ReservedConcurrentExecutions"] = 0
            kind = name.removesuffix("Function").lower()
            props["Properties"]["Code"] = auth_config.get("LegacyFunctionArtifacts", {}).get(
                name, {"S3Bucket": LAKE, "S3Key": manifest[kind]["key"]}
            )
        elif props["Type"] == "AWS::BedrockAgentCore::Runtime":
            code = props["Properties"]["AgentRuntimeArtifact"]["CodeConfiguration"]["Code"]
            code["S3"] = agent_code(code["S3"], manifest, auth_config)
            if auth_config.get("ServicesArtifact"):
                props["Properties"]["EnvironmentVariables"].update(
                    TENANT_TOOL_FUNCTION="connectivity-copilot-tenant-tool",
                    SERVICE_KEY_ARN=auth_config["ServiceKeyArn"],
                    REQUIRE_TENANT_SERVICE_CONTEXT="1" if auth_config.get("TenantActive") else "0",
                    LANGSMITH_TRACING="false",
                    LANGCHAIN_TRACING_V2="false",
                )
        elif props["Type"] == "AWS::IAM::Role":
            kind = name.removesuffix("Role").lower()
            policy_file = ROOT / f"infra/cdk/policy-{kind}.json"
            if policy_file.exists():
                props["Properties"]["Policies"] = json.loads(policy_file.read_text())
    resource = cdk.CfnResource(runtime, name, type=props["Type"], properties=props["Properties"])
    resource.override_logical_id(name)
    resource.apply_removal_policy(cdk.RemovalPolicy.RETAIN)

if not IMPORTING:
    ops = stack("ConnectivityCopilotOperations")
    key = kms.Key(ops, "BackupKey", enable_key_rotation=True, removal_policy=cdk.RemovalPolicy.RETAIN)
    backup = s3.Bucket(
        ops,
        "Backups",
        bucket_name=f"connectivity-copilot-backups-{ACCOUNT}-{REGION}",
        encryption=s3.BucketEncryption.KMS,
        encryption_key=key,
        bucket_key_enabled=True,
        versioned=True,
        block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
        enforce_ssl=True,
        removal_policy=cdk.RemovalPolicy.RETAIN,
        lifecycle_rules=[
            s3.LifecycleRule(
                id="SourceBackupRetention",
                prefix="source/",
                expiration=cdk.Duration.days(90),
                noncurrent_version_expiration=cdk.Duration.days(30),
                abort_incomplete_multipart_upload_after=cdk.Duration.days(1),
            )
        ],
    )
    cdk.CfnOutput(ops, "BackupBucket", value=backup.bucket_name)
    cdk.CfnOutput(ops, "BackupKeyArn", value=key.key_arn)
    cdk.CfnResource(
        ops,
        "OverviewRoute",
        type="AWS::ApiGatewayV2::Route",
        properties={
            "ApiId": "vlmj7ea8uh",
            "RouteKey": "GET /overview",
            "AuthorizationType": "JWT" if auth_config.get("TenantActive") else "NONE",
            "Target": "integrations/" + auth_config["TenantGateway"]["integration"]
            if auth_config.get("TenantActive")
            else "integrations/0yqaidc",
            **(
                {
                    "AuthorizerId": auth_config["TenantGateway"]["authorizer"],
                    "AuthorizationScopes": ["aws.cognito.signin.user.admin"],
                }
                if auth_config.get("TenantActive")
                else {}
            ),
        },
    )

if not IMPORTING:
    from authentication import foundation

    authentication = stack("ConnectivityCopilotIdentity")
    foundation(authentication, importing=os.environ.get("COPILOT_AUTH_IMPORT") == "1")
    auth_config_file = ROOT / "infra/auth-config.json"
    auth_config = json.loads(auth_config_file.read_text()) if auth_config_file.exists() else {}
    if auth_config.get("ServicesArtifact"):
        from tenant_services import services

        tenant = stack("ConnectivityCopilotTenants")
        services(tenant, auth_config)

app.synth()
