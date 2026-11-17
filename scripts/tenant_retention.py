"""Merge narrowly scoped lifecycle rules; never expire current Iceberg files."""

import json

import boto3
from botocore.exceptions import ClientError

BUCKET = "connectivity-copilot-414135856271-us-east-1"


def rules():
    result = []
    for prefix in [
        "tenant-raw/",
        "tenant-evidence/",
        "tenant-cache/",
        "raw/measurements/",
        "evidence/",
        "public/",
    ]:
        result.append(
            {
                "ID": "Copilot30d-" + prefix.rstrip("/"),
                "Status": "Enabled",
                "Filter": {"Prefix": prefix},
                "Expiration": {"Days": 30},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
            }
        )
    result.extend(
        [
            {
                "ID": "CopilotAthenaTemporary7d",
                "Status": "Enabled",
                "Filter": {"Prefix": "athena-results/"},
                "Expiration": {"Days": 7},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
            },
            {
                "ID": "CopilotTenantIcebergVersions7d",
                "Status": "Enabled",
                "Filter": {"Prefix": "warehouse/tenant_measurements/"},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
                "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
            },
        ]
    )
    result.append(
        {
            "ID": "CopilotLegacyIcebergVersions7d",
            "Status": "Enabled",
            "Filter": {"Prefix": "warehouse/measurements/"},
            "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
        }
    )
    return result


def apply(s3):
    try:
        current = s3.get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchLifecycleConfiguration":
            raise
        current = []
    expected = rules()
    own = {rule["ID"] for rule in expected}
    # Preserve all unrelated rules exactly, including ones introduced meanwhile.
    merged = [rule for rule in current if rule["ID"] not in own] + expected
    s3.put_bucket_lifecycle_configuration(Bucket=BUCKET, LifecycleConfiguration={"Rules": merged})
    actual = s3.get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
    assert {rule["ID"] for rule in actual} == {rule["ID"] for rule in merged}
    return {"verified_rule_ids": [rule["ID"] for rule in actual]}


if __name__ == "__main__":
    session = boto3.Session(region_name="us-east-1")
    assert session.client("sts").get_caller_identity()["Account"] == "414135856271"
    print(json.dumps(apply(session.client("s3"))))
