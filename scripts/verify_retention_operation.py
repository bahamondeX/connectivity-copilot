"""Read-only by default; the execution flag requires separate concrete approval.

The fixed production operation deletes rows older 30 days and VACUUMs only the
two Connectivity tables. Never use the flag to bypass an approval rejection.
"""

import argparse
import base64
import json
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from tenant_workers import Analytics

ROOT = Path(__file__).resolve().parents[1]
TABLES = ["connectivity_copilot.tenant_measurements", "connectivity_copilot.measurements"]


def counts(analytics, athena):
    result = {}
    for table in TABLES:
        query, _ = analytics.execute(
            f"SELECT count(*), count_if(observed_at < current_timestamp - INTERVAL '30' DAY) FROM {table}"
        )
        values = athena.get_query_results(QueryExecutionId=query)["ResultSet"]["Rows"][1]["Data"]
        result[table] = {
            "query_id": query,
            "rows": int(values[0]["VarCharValue"]),
            "expired": int(values[1]["VarCharValue"]),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-approved-cleanup", action="store_true")
    args = parser.parse_args()
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    config = json.loads((ROOT / "infra/auth-config.json").read_text())
    assert config["TenantActive"] and config["RetentionEnabled"]
    db = session.resource("dynamodb")
    marker = db.Table(config["ControlTable"]).get_item(
        Key={"pk": "SYSTEM", "sk": "LEGACY_MIGRATION"}, ConsistentRead=True
    )["Item"]
    assert marker["state"] == "cutover" and marker["user_id"] == config["AdminSub"]
    owner = db.Table(config["UsersTable"]).get_item(Key={"user_id": config["AdminSub"]}, ConsistentRead=True)[
        "Item"
    ]
    assert owner.get("deleted") is False
    athena = session.client("athena")
    analytics = Analytics(athena)
    receipt = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "before": counts(analytics, athena),
        "manual_cleanup_executed": False,
    }
    if not args.execute_approved_cleanup:
        print(json.dumps(receipt))
        return
    client = session.client("lambda", config=Config(read_timeout=320, retries={"total_max_attempts": 1}))
    name = "connectivity-copilot-tenant-maintenance"
    function = client.get_function_configuration(FunctionName=name)
    expected = Path(config["ServicesArtifact"]).stem.removeprefix("lambda-")
    assert base64.b64decode(function["CodeSha256"]).hex() == expected
    assert function["Handler"] == "tenant_workers.maintenance"
    response = client.invoke(FunctionName=name, Payload=b"{}")
    with response["Payload"] as body:
        result = json.load(body)
    if response.get("FunctionError"):
        raise RuntimeError("Maintenance failed: " + str(result.get("errorType")))
    assert set(result) == {
        "retention_delete_query_id",
        "vacuum_query_id",
        "legacy_delete_query_id",
        "legacy_vacuum_query_id",
    }
    for query in result.values():
        assert (
            athena.get_query_execution(QueryExecutionId=query)["QueryExecution"]["Status"]["State"]
            == "SUCCEEDED"
        )
    after = counts(analytics, athena)
    for table in TABLES:
        assert after[table]["expired"] == 0
        assert after[table]["rows"] >= receipt["before"][table]["rows"] - receipt["before"][table]["expired"]
    receipt.update(manual_cleanup_executed=True, maintenance_queries=result, after=after)
    (ROOT / "docs/evidence/phase2-manual-retention-operation.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
