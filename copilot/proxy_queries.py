"""Closed Athena engine-3 SQL plans; no caller-controlled SQL or table names."""

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .identity import subject
from .proxy_events import TIMINGS, canonical_uuid

TABLE = "connectivity_copilot.proxy_events"
LOCATION = "s3://connectivity-copilot-414135856271-us-east-1/warehouse/proxy_events/"
COLUMNS = {
    **dict.fromkeys(
        [
            "id",
            "event_id",
            "instance_id",
            "request_id",
            "user_id",
            "namespace_id",
            "host_id",
            "scope",
            "schema_version",
            "route_id",
            "upstream_id",
            "traceparent",
            "method",
            "protocol",
            "outcome",
            "connection_ref",
            "error_direction",
            "error_category",
            "error_phase",
            "reason",
            "payload_hash",
        ],
        "string",
    ),
    "observed_at": "timestamp",
    "observed_at_text": "string",
    "config_version": "bigint",
    "http_status": "int",
    "duration_ms": "double",
    "request_bytes": "bigint",
    "response_bytes": "bigint",
    "backpressure_observations": "bigint",
    "redacted_field_count": "int",
    "reused": "boolean",
    **dict.fromkeys(TIMINGS, "double"),
    **dict.fromkeys([name.removesuffix("_ms") + "_state" for name in TIMINGS], "string"),
}


@dataclass(frozen=True)
class QueryPlan:
    phase: str
    sql: str

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", self.phase) or len(self.sql.encode()) > 240000:
            raise ValueError("invalid_query_plan")

    @property
    def digest(self):
        return hashlib.sha256(self.sql.encode()).hexdigest()

    def token(self, job_id, attempt=0):
        if type(attempt) is not int or not 0 <= attempt <= 2:
            raise ValueError("invalid_query_attempt")
        return hashlib.sha256(
            (
                "proxy-analytics-v1/"
                + canonical_uuid(job_id)
                + "/"
                + self.phase
                + "/"
                + str(attempt)
                + "/"
                + self.digest
            ).encode()
        ).hexdigest()


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        raise ValueError("invalid_observed_at")
    return result


def literal(value, kind):
    if value is None:
        # Glue/Hive DDL STRING is Trino/Athena DML VARCHAR. DuckDB accepts
        # STRING as an alias and therefore does not catch this engine-3 error.
        return f"CAST(NULL AS {'varchar' if kind == 'string' else kind})"
    if kind == "timestamp":
        return "TIMESTAMP '" + stamp(value).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "'"
    if kind == "string":
        if not isinstance(value, str) or len(value) > 256:
            raise ValueError("invalid_string")
        return "'" + value.replace("'", "''") + "'"
    if kind == "boolean":
        if type(value) is not bool:
            raise ValueError("invalid_boolean")
        return "true" if value else "false"
    if kind in {"int", "bigint"}:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or value < 0
            or value > 9223372036854775807
            or int(value) != value
        ):
            raise ValueError("invalid_integer")
        return str(int(value))
    if kind == "double":
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or value < 0
            or value > 86400000
            or not math.isfinite(value)
        ):
            raise ValueError("invalid_timing")
        return f"CAST({float(value)!r} AS double)"
    raise ValueError("unknown_type")


def scoped_rows(mapping, rows):
    if not 1 <= len(rows) <= 128:
        raise ValueError("invalid_row_count")
    result = []
    seen = set()
    for row in rows:
        if set(row) != set(COLUMNS) - {"observed_at_text"}:
            raise ValueError("canonical_schema_mismatch")
        if (
            any(
                row[name] != getattr(mapping, name)
                for name in ["user_id", "namespace_id", "host_id", "route_id", "upstream_id"]
            )
            or row["scope"] != "tenant"
        ):
            raise PermissionError("unscoped_row")
        for name in ["event_id", "instance_id", "request_id"]:
            canonical_uuid(row[name])
        stable = hashlib.sha256(
            (mapping.namespace_id + "/" + row["instance_id"] + "/" + row["event_id"]).encode()
        ).hexdigest()
        if row["id"] != stable or row["id"] in seen or not re.fullmatch(r"[0-9a-f]{64}", row["payload_hash"]):
            raise ValueError("invalid_event_identity")
        seen.add(row["id"])
        record = {**row, "observed_at_text": row["observed_at"]}
        for name, kind in COLUMNS.items():
            literal(record[name], kind)
        result.append(record)
    return sorted(result, key=lambda row: row["id"])


def scope(mapping, alias="t"):
    if alias not in {"t", ""}:
        raise ValueError("invalid_alias")
    prefix = alias + "." if alias else ""
    return f"{prefix}user_id='{subject(mapping.user_id)}' AND {prefix}namespace_id='{canonical_uuid(mapping.namespace_id)}' AND {prefix}host_id='{canonical_uuid(mapping.host_id)}' AND {prefix}scope='tenant'"


def plans(mapping, rows):
    records = scoped_rows(mapping, rows)
    columns = ",".join(COLUMNS)
    values = [
        "(" + ",".join(literal(row[name], kind) for name, kind in COLUMNS.items()) + ")" for row in records
    ]
    join = "t.user_id=s.user_id AND t.namespace_id=s.namespace_id AND t.id=s.id"

    def merge(chunk):
        source = f"(VALUES {','.join(chunk)}) AS s({columns})"
        return f"MERGE INTO {TABLE} AS t USING {source} ON {join} WHEN NOT MATCHED THEN INSERT ({columns}) VALUES ({','.join('s.' + name for name in COLUMNS)})"

    chunks: list[list[str]] = []
    current: list[str] = []
    for value in values:
        if current and len(merge([*current, value]).encode()) > 240000:
            chunks.append(current)
            current = []
        current.append(value)
    chunks.append(current)
    # Read-side joins need only stable IDs and hashes; do not duplicate all data.
    source = (
        "(VALUES "
        + ",".join(
            "(" + literal(row["id"], "string") + "," + literal(row["payload_hash"], "string") + ")"
            for row in records
        )
        + ") AS s(id,payload_hash)"
    )
    conflicts = f"SELECT count(*) AS conflicts FROM {TABLE} AS t JOIN {source} ON t.id=s.id WHERE {scope(mapping)} AND t.payload_hash<>s.payload_hash"
    evidence = f"SELECT {','.join('t.' + name for name in COLUMNS)} FROM {TABLE} AS t JOIN {source} ON t.id=s.id WHERE {scope(mapping)} AND t.payload_hash=s.payload_hash ORDER BY t.id LIMIT 129"
    return [
        QueryPlan("conflicts", conflicts),
        *[QueryPlan("merge" if i == 0 else f"merge_{i}", merge(chunk)) for i, chunk in enumerate(chunks)],
        QueryPlan("evidence", evidence),
    ]


def ddl():
    return (
        f"CREATE TABLE {TABLE} ("
        + ",".join(name + " " + kind for name, kind in COLUMNS.items())
        + f") PARTITIONED BY (day(observed_at),user_id,namespace_id) LOCATION '{LOCATION}' TBLPROPERTIES ('table_type'='ICEBERG','format'='parquet','write_compression'='zstd','vacuum_min_snapshots_to_keep'='1','vacuum_max_snapshot_age_seconds'='86400')"
    )


def delete_plan(mapping):
    return QueryPlan("delete", f"DELETE FROM {TABLE} WHERE {scope(mapping, '')}")


def retention_plan(cutoff):
    return QueryPlan("retention", f"DELETE FROM {TABLE} WHERE observed_at < {literal(cutoff, 'timestamp')}")


def mart_query(principal, namespace_id, hours=24, now=None):
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError("invalid_window")
    end = now or datetime.now(timezone.utc)
    if end.tzinfo is None:
        raise ValueError("invalid_window")
    start = end - timedelta(hours=hours)
    return f"SELECT date_trunc('minute',observed_at) AS minute,route_id,protocol,count(*) AS events,count_if(http_status>=500) AS http_5xx,count_if(outcome<>'complete') AS incomplete_transfers,avg(duration_ms) AS mean_duration_ms,approx_percentile(duration_ms,0.95) AS approx_p95_duration_ms,count(dns_ms) AS dns_samples,avg(dns_ms) AS mean_dns_ms,count_if(dns_state='unknown') AS dns_unknown,count_if(dns_state='not_applicable') AS dns_not_applicable FROM {TABLE} WHERE user_id='{subject(principal.user_id)}' AND namespace_id='{canonical_uuid(namespace_id)}' AND scope='tenant' AND observed_at>={literal(start.isoformat(), 'timestamp')} AND observed_at<{literal(end.isoformat(), 'timestamp')} GROUP BY 1,2,3 ORDER BY 1 LIMIT 10081"
