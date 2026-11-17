"""Read-only verification of the approved retention configuration and eligible rows."""

import json
from datetime import datetime, timezone
from pathlib import Path

import boto3
from tenant_retention import BUCKET, rules
from tenant_workers import Analytics

ROOT = Path(__file__).resolve().parents[1]


def main():
    session = boto3.Session(region_name="us-east-1")
    identity = session.client("sts").get_caller_identity()
    assert identity["Account"] == "414135856271" and ":assumed-role/" in identity["Arn"]
    actual = session.client("s3").get_bucket_lifecycle_configuration(Bucket=BUCKET)["Rules"]
    by_id = {r["ID"]: r for r in actual}
    for rule in rules():
        assert by_id[rule["ID"]] == rule
    for rule in actual:
        if rule.get("Filter", {}).get("Prefix", "").startswith("warehouse/"):
            assert "Expiration" not in rule
    schedule = session.client("scheduler").get_schedule(
        Name="connectivity-tenant-retention", GroupName="connectivity-copilot"
    )
    assert schedule["State"] == "ENABLED" and schedule["ScheduleExpression"] == "cron(0 4 * * ? *)"
    athena = session.client("athena")
    analytics = Analytics(athena)
    counts = {}
    for table in ["connectivity_copilot.tenant_measurements", "connectivity_copilot.measurements"]:
        query, _ = analytics.execute(
            f"SELECT count(*), count_if(observed_at < current_timestamp - INTERVAL '30' DAY) FROM {table}"
        )
        result = athena.get_query_results(QueryExecutionId=query)
        values = [int(x["VarCharValue"]) for x in result["ResultSet"]["Rows"][1]["Data"]]
        counts[table] = {"query_id": query, "total_rows": values[0], "eligible_older_30_days": values[1]}
    receipt = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "lifecycle_rules": actual,
        "schedule": {"state": schedule["State"], "expression": schedule["ScheduleExpression"]},
        "counts": counts,
        "manual_cleanup_executed": False,
        "manual_cleanup_blocked_by_approval_review": True,
        "current_iceberg_files_expire": False,
    }
    (ROOT / "docs/evidence/phase2-approved-retention-config.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )
    print(
        json.dumps(
            {
                "configuration_verified": True,
                "rule_count": len(actual),
                "counts": counts,
                "manual_cleanup_executed": False,
            }
        )
    )


if __name__ == "__main__":
    main()
