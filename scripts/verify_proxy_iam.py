"""Read-only custom-policy review, not a live-role/tenant-isolation test.

Uses the same complete adversarial simulation contexts as the inactive runner;
no real KMS/S3/IAM operation is performed by a simulated action.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from apply_inactive_proxy import identity, review  # noqa: E402
from apply_worker_iam import save  # noqa: E402


def main():
    session = boto3.Session(region_name="us-east-1")
    session._session.set_default_client_config(
        Config(connect_timeout=5, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 2})
    )
    identity(session)
    desired = json.loads((ROOT / "infra/proxy/inactive.template.json").read_text())
    result = review(session, desired)
    receipt = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        **result,
        "cloud_resources_changed": False,
    }
    output = ROOT / ".build/proxy-iam-verified.json"
    save(output, receipt)
    print(json.dumps({"passed": result["passed"], "checks": len(result["checks"]), "receipt": str(output)}))


if __name__ == "__main__":
    main()
