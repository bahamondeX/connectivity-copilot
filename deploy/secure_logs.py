"""Encrypt only the project's AgentCore log group with a dedicated KMS key."""

import json

from deploy_update import ACCOUNT, REGION, ROOT, RUNTIME, aws


def main():
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    alias = "alias/connectivity-copilot-logs"
    aliases = aws("kms", "list-aliases")["Aliases"]
    key = next((x["TargetKeyId"] for x in aliases if x["AliasName"] == alias), None)
    name = f"/aws/bedrock-agentcore/runtimes/{RUNTIME}-DEFAULT"
    log_arn = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{name}"
    if not key:
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "AccountAdministration",
                    "Effect": "Allow",
                    "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:root"},
                    "Action": "kms:*",
                    "Resource": "*",
                },
                {
                    "Sid": "ProjectLogsOnly",
                    "Effect": "Allow",
                    "Principal": {"Service": f"logs.{REGION}.amazonaws.com"},
                    "Action": [
                        "kms:Encrypt",
                        "kms:Decrypt",
                        "kms:ReEncrypt*",
                        "kms:GenerateDataKey*",
                        "kms:DescribeKey",
                    ],
                    "Resource": "*",
                    "Condition": {"ArnEquals": {"kms:EncryptionContext:aws:logs:arn": log_arn}},
                },
            ],
        }
        key = aws(
            "kms",
            "create-key",
            description="Connectivity Copilot AgentCore logs",
            policy=policy,
            tags=[{"TagKey": "Project", "TagValue": "connectivity-copilot"}],
        )["KeyMetadata"]["KeyId"]
        aws("kms", "create-alias", alias_name=alias, target_key_id=key)
        aws("kms", "enable-key-rotation", key_id=key)
    key_arn = aws("kms", "describe-key", key_id=key)["KeyMetadata"]["Arn"]
    aws("logs", "associate-kms-key", log_group_name=name, kms_key_id=key_arn)
    aws("logs", "put-retention-policy", log_group_name=name, retention_in_days=14)
    result = {"log_group": name, "kms_key_arn": key_arn, "retention_days": 14}
    (ROOT / "log-security.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
