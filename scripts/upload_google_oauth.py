"""Opaque one-time Google JSON -> existing Secrets Manager secret. No secret retrieval.

The input must be the freshly downloaded approved web-client configuration.
Never print payloads, credentials, request debug logs or stored secret values.
"""

import argparse
import json
import uuid
from pathlib import Path

import boto3

PROJECT = "connectivity-copilot-20261116"
CLIENT = "893590220125-sb3dp70jlfnjtboacu5bdejn11m1bcoj.apps.googleusercontent.com"
REDIRECT = "https://connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com/oauth2/idpresponse"
ROOT = Path(__file__).resolve().parents[1]


def normalize(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("web"), dict):
        raise ValueError("Expected a web-client JSON object")
    web = payload["web"]
    if web.get("project_id") != PROJECT or web.get("client_id") != CLIENT:
        raise ValueError("OAuth file does not match the approved project/client")
    if web.get("redirect_uris") != [REDIRECT] or web.get("javascript_origins") not in (None, []):
        raise ValueError("OAuth file has unexpected redirect/origin permissions")
    secret = web.get("client_secret")
    if not isinstance(secret, str) or not secret or len(secret) > 512:
        raise ValueError("OAuth file has no valid client credential")
    return {"client_id": CLIENT, "client_secret": secret}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_file", type=Path)
    parser.add_argument("--delete-source", action="store_true")
    args = parser.parse_args()
    path = args.json_file
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Expected a small regular OAuth JSON file")
    value = normalize(json.loads(path.read_text()))
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    secrets = session.client("secretsmanager")
    metadata = secrets.describe_secret(SecretId=config["GoogleSecretArn"])
    if metadata.get("VersionIdsToStages"):
        raise ValueError("Secret already has a version; refusing an unreviewed overwrite")
    result = secrets.put_secret_value(
        SecretId=config["GoogleSecretArn"],
        SecretString=json.dumps(value),
        ClientRequestToken=str(uuid.uuid4()),
    )
    del value
    if args.delete_source:
        path.unlink()
    print(
        json.dumps(
            {
                "secret_arn": result["ARN"],
                "version_id": result["VersionId"],
                "payload_displayed": False,
                "stored_secret_retrieved": False,
                "source_deleted": args.delete_source,
            }
        )
    )


if __name__ == "__main__":
    main()
