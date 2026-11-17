"""Explicit additive tenant table creation, without modifying legacy history."""

import boto3
from botocore.exceptions import ClientError

from copilot.tenant_queries import TABLE

LOCATION = "s3://connectivity-copilot-414135856271-us-east-1/warehouse/tenant_measurements/"
COLUMNS = {
    "id": "string",
    "observed_at": "timestamp",
    "target": "string",
    "vantage": "string",
    "source": "string",
    "mode": "string",
    "status": "string",
    "error": "string",
    "http_status": "int",
    "selected_ip": "string",
    "dns_ms": "double",
    "tcp_ms": "double",
    "tls_ms": "double",
    "post_tls_ttfb_ms": "double",
    "total_ms": "double",
    "end_to_end_ms": "double",
    "measurement_kind": "string",
    "final_url": "string",
    "redirect_count": "int",
    "transfer_ms": "double",
    "schema_version": "int",
    "user_id": "string",
    "host_id": "string",
    "scope": "string",
}


def ensure_table(glue, analytics):
    try:
        table = glue.get_table(DatabaseName="connectivity_copilot", Name="tenant_measurements")["Table"]
        # Never silently reuse an unrelated table with this name/location.
        if table["Parameters"].get("table_type", "").upper() != "ICEBERG" or table["StorageDescriptor"].get(
            "Location", ""
        ).rstrip("/") != LOCATION.rstrip("/"):
            raise ValueError("Unexpected existing tenant table")
        actual = {column["Name"]: column["Type"] for column in table["StorageDescriptor"]["Columns"]}
        if actual != COLUMNS:
            raise ValueError("Unexpected tenant table schema")
        return {"status": "existing_validated"}
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "EntityNotFoundException":
            raise
    ddl = (
        f"CREATE TABLE {TABLE} ("
        + ",".join(k + " " + v for k, v in COLUMNS.items())
        + f") PARTITIONED BY (day(observed_at), user_id) LOCATION '{LOCATION}' TBLPROPERTIES ('table_type'='ICEBERG','format'='parquet','write_compression'='zstd','vacuum_min_snapshots_to_keep'='1','vacuum_max_snapshot_age_seconds'='86400')"
    )
    q, _ = analytics.execute(ddl)
    return {"status": "created", "query_id": q}


if __name__ == "__main__":
    import json

    from tenant_workers import Analytics

    session = boto3.Session(region_name="us-east-1")
    assert session.client("sts").get_caller_identity()["Account"] == "414135856271"
    print(json.dumps(ensure_table(session.client("glue"), Analytics(session.client("athena")))))
