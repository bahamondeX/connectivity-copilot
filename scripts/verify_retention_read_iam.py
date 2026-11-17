"""Disposable read-only Lambda verification; never invokes maintenance or deletes lake data."""

import io
import json
import time
import zipfile
from pathlib import Path

import boto3

CODE = """import boto3\nfrom botocore.exceptions import ClientError\ndef handler(event,context):\n s=boto3.client("s3");out={}\n for label,key in event.items():\n  try:\n   response=s.get_object(Bucket="connectivity-copilot-414135856271-us-east-1",Key=key)\n   response["Body"].close();out[label]="allowed"\n  except ClientError as exc:\n   out[label]=exc.response["Error"]["Code"]\n return out\n"""


def main():
    s = boto3.Session(region_name="us-east-1")
    identity = s.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    glue = s.client("glue")
    keys = {}
    for table in ["measurements", "tenant_measurements"]:
        meta = glue.get_table(DatabaseName="connectivity_copilot", Name=table)["Table"]["Parameters"][
            "metadata_location"
        ]
        prefix = "s3://connectivity-copilot-414135856271-us-east-1/"
        assert meta.startswith(prefix + "warehouse/" + table + "/metadata/")
        keys[table] = meta.removeprefix(prefix)
    keys["outside_prefix"] = (
        "artifacts/phase2/lambda-67339e2cdfcef8d666ca4cb227b70f7d4d7ab952c8afc4e7ed9dc2c8e250df9c.zip"
    )
    client = s.client("lambda")
    name = "connectivity-copilot-maintenance-read-check-20261117"
    try:
        client.get_function(FunctionName=name)
    except client.exceptions.ResourceNotFoundException:
        pass
    else:
        raise RuntimeError("Refusing to overwrite an existing temporary function")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("check.py", CODE)
    created = False
    try:
        client.create_function(
            FunctionName=name,
            Runtime="python3.12",
            Role="arn:aws:iam::414135856271:role/connectivity-copilot-tenant-maintenance",
            Handler="check.handler",
            Code={"ZipFile": output.getvalue()},
            Timeout=30,
            MemorySize=128,
            Tags={"Project": "ConnectivityCopilot", "Purpose": "DisposableReadOnlyMaintenanceIAMCheck"},
            LoggingConfig={"LogGroup": "/aws/lambda/connectivity-copilot-tenant-maintenance"},
        )
        created = True
        for _ in range(30):
            state = client.get_function_configuration(FunctionName=name)["State"]
            if state == "Active":
                break
            if state == "Failed":
                raise RuntimeError("Temporary read check could not activate")
            time.sleep(1)
        else:
            raise TimeoutError("Temporary read check did not activate")
        response = client.invoke(FunctionName=name, Payload=json.dumps(keys).encode())
        with response["Payload"] as body:
            result = json.load(body)
        if response.get("FunctionError"):
            raise RuntimeError("Read verification failed: " + str(result.get("errorType")))
        assert result == {
            "measurements": "allowed",
            "tenant_measurements": "allowed",
            "outside_prefix": "AccessDenied",
        }, result
    finally:
        if created:
            client.delete_function(FunctionName=name)
    receipt = {
        "live_read_only_lambda": True,
        "result": result,
        "temporary_function_removed": True,
        "cleanup_invoked": False,
        "lake_write_or_delete_executed": False,
        "simulation_organization_deny_unresolved": True,
    }
    Path("docs/evidence/phase2-retention-live-read-iam.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
