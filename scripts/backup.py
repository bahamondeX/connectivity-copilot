"""Back up reviewed HEAD ancestry and its source snapshot, not other local refs.

The evidence-path guard is not a general secret scanner. Review and scan the
selected history before publication; committed files may still contain secrets.
"""

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
BUCKET = "connectivity-copilot-backups-414135856271-us-east-1"


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def guard_source_history(commit):
    """Reject private evidence even when deleted from the selected tip."""
    for revision in git("rev-list", commit).splitlines():
        paths = git("ls-tree", "-r", "--name-only", "-z", revision, "--", "docs/evidence")
        if any(path and path != "docs/evidence/README.md" for path in paths.split("\0")):
            raise RuntimeError("Selected history contains private evidence; use sanitized ancestry")


def create_source_artifacts(commit, output):
    guard_source_history(commit)
    output.mkdir(parents=True, exist_ok=True)
    bundle, archive = output / f"{commit}.bundle", output / f"{commit}.zip"
    subprocess.run(["git", "-C", str(ROOT), "bundle", "create", str(bundle), "HEAD"], check=True)
    # Detect a concurrent checkout/commit before publishing an unreviewed bundle.
    if git("bundle", "list-heads", str(bundle)) != f"{commit} HEAD":
        raise RuntimeError("HEAD changed during backup; refusing publication")
    subprocess.run(["git", "-C", str(ROOT), "bundle", "verify", str(bundle)], check=True)
    subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=zip", "-o", str(archive), commit], check=True
    )
    return bundle, archive


def main():
    if git("status", "--porcelain"):
        raise RuntimeError("Commit reviewed changes before backing up/deploying")
    commit = git("rev-parse", "HEAD")
    output = ROOT / ".build/backups"
    bundle, archive = create_source_artifacts(commit, output)
    sts = boto3.client("sts", region_name="us-east-1")
    if sts.get_caller_identity()["Account"] != "414135856271":
        raise RuntimeError("Unexpected AWS account")
    cfn = boto3.client("cloudformation", region_name="us-east-1")
    outputs = {
        v["OutputKey"]: v["OutputValue"]
        for v in cfn.describe_stacks(StackName="ConnectivityCopilotOperations")["Stacks"][0]["Outputs"]
    }
    s3 = boto3.client(
        "s3", region_name="us-east-1", config=Config(retries={"mode": "standard", "max_attempts": 3})
    )
    if s3.get_bucket_versioning(Bucket=BUCKET).get("Status") != "Enabled":
        raise RuntimeError("Backup versioning must be enabled")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    result = {"commit": commit, "created_at": timestamp, "objects": []}
    for file in (bundle, archive):
        key = f"source/{timestamp}/{file.name}"
        with file.open("rb") as body:
            response = s3.put_object(
                Bucket=BUCKET,
                Key=key,
                Body=body,
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=outputs["BackupKeyArn"],
                BucketKeyEnabled=True,
            )
        if not response.get("VersionId") or response.get("ServerSideEncryption") != "aws:kms":
            raise RuntimeError("Backup encryption/version verification failed")
        result["objects"].append(
            {
                "key": key,
                "version_id": response["VersionId"],
                "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
            }
        )
    (output / "latest.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
