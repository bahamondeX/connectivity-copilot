"""Read-only live denial checks under the actual project execution roles."""

import io
import json
import time
import uuid
import zipfile
from pathlib import Path

import boto3

ACCOUNT = "414135856271"
BUCKET = "connectivity-copilot-414135856271-us-east-1"


def main():
    if boto3.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected account")
    iam = boto3.client("iam")
    client = boto3.client("lambda", region_name="us-east-1")
    results = []
    for role, forbidden in [
        ("tool", "public/diagnosis.json"),
        ("collector", "artifacts/agent-55e27c57fe7fe063.zip"),
    ]:
        arn = f"arn:aws:iam::{ACCOUNT}:role/connectivity-copilot-{role}"
        simulation = iam.simulate_principal_policy(
            PolicySourceArn=arn,
            ActionNames=["s3:GetObject", "s3:PutObject"],
            ResourceArns=[f"arn:aws:s3:::{BUCKET}/{forbidden}"],
        )["EvaluationResults"]
        if any(v["EvalDecision"] not in {"implicitDeny", "explicitDeny"} for v in simulation):
            raise RuntimeError("Policy simulation unexpectedly allows outside-prefix access")
        source = """import boto3
from botocore.exceptions import ClientError
def handler(event, context):
    try:
        response = boto3.client('s3').get_object(Bucket=event['bucket'], Key=event['key'])
        response['Body'].close()
        return {'denied': False}
    except ClientError as exc:
        return {'denied': exc.response['Error']['Code'] == 'AccessDenied', 'code': exc.response['Error']['Code']}
"""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("iam_check.py", source)
        name = "connectivity-copilot-iamcheck-" + uuid.uuid4().hex[:8]
        created = False
        try:
            client.create_function(
                FunctionName=name,
                Runtime="python3.12",
                Role=arn,
                Handler="iam_check.handler",
                Code={"ZipFile": buffer.getvalue()},
                Timeout=15,
                MemorySize=128,
                LoggingConfig={"LogGroup": f"/aws/lambda/connectivity-copilot-{role}"},
                Tags={"Project": "ConnectivityCopilot", "Purpose": "TemporaryReadOnlyIAMCheck"},
            )
            created = True
            for _ in range(30):
                if client.get_function_configuration(FunctionName=name)["State"] == "Active":
                    break
                time.sleep(1)
            response = client.invoke(
                FunctionName=name, Payload=json.dumps({"bucket": BUCKET, "key": forbidden}).encode()
            )
            with response["Payload"] as body:
                result = json.load(body)
            if response.get("FunctionError") or not result.get("denied"):
                raise RuntimeError("Actual execution role did not return AccessDenied: " + json.dumps(result))
            results.append(
                {
                    "role": role,
                    "forbidden_key": forbidden,
                    "simulation": "GetObject/PutObject denied",
                    "live_get": result["code"],
                }
            )
        finally:
            if created:
                client.delete_function(FunctionName=name)
    Path(".build/iam-verification.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results))


if __name__ == "__main__":
    main()
