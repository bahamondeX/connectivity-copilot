"""Deployed AWS collector, cached read API, and bounded evidence tool."""

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from http_semantics import is_redirect
from safe_probe import TARGETS, probe

REGION = os.environ.get("AWS_REGION", "us-east-1")
BUCKET = os.environ["LAKE_BUCKET"]
CONFIG = Config(retries={"mode": "adaptive", "total_max_attempts": 3}, connect_timeout=5, read_timeout=90)
s3 = boto3.client("s3", region_name=REGION, config=CONFIG)
athena = boto3.client("athena", region_name=REGION, config=CONFIG)


def read_json(key):
    with s3.get_object(Bucket=BUCKET, Key=key)["Body"] as body:
        return json.load(body)


def put_json(key, data):
    s3.put_object(
        Bucket=BUCKET, Key=key, Body=json.dumps(data, default=str).encode(), ContentType="application/json"
    )


def query(sql, token=None):
    params = {"QueryString": sql, "WorkGroup": "connectivity-copilot"}
    if token:
        params["ClientRequestToken"] = token
    q = athena.start_query_execution(**params)["QueryExecutionId"]
    for _ in range(60):
        execution = athena.get_query_execution(QueryExecutionId=q)["QueryExecution"]
        state = execution["Status"]["State"]
        if state == "SUCCEEDED":
            return q, execution.get("Statistics", {})
        if state in ("FAILED", "CANCELLED"):
            raise RuntimeError(json.dumps({"query_id": q, "status": execution["Status"]}))
        time.sleep(1)
    raise TimeoutError("Athena query still running: " + q)


def fetch_rows(q):
    rows = []
    names = None
    numeric = {
        "http_status",
        "dns_ms",
        "tcp_ms",
        "tls_ms",
        "post_tls_ttfb_ms",
        "transfer_ms",
        "total_ms",
        "end_to_end_ms",
        "redirect_count",
        "schema_version",
    }
    paginator = athena.get_paginator("get_query_results")
    for page in paginator.paginate(QueryExecutionId=q, PaginationConfig={"PageSize": 1000}):
        for raw in page["ResultSet"]["Rows"]:
            if names is None:
                names = [v.get("VarCharValue", "") for v in raw["Data"]]
                continue
            row = {k: v.get("VarCharValue") for k, v in zip(names, raw["Data"])}
            for k in numeric:
                if row.get(k) is not None:
                    row[k] = float(row[k])
            row["observed_at"] = row["observed_at"].replace(" ", "T") + "+00:00"
            row["measurement_kind"] = row.get("measurement_kind") or "first_hop"
            rows.append(row)
            if len(rows) > 50000:
                raise ValueError("Window exceeds Phase 1 evidence memory budget; no partial report published")
    return rows


def literal(v, key):
    if v is None:
        return "NULL"
    if key == "observed_at":
        return (
            "TIMESTAMP '"
            + datetime.fromisoformat(v).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            + "'"
        )
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def collect(event, context):
    if event.get("action") == "analyze":
        return analyze(event, context)
    from copilot.diagnosis import diagnose

    run = str(event.get("id") or event.get("time") or uuid.uuid4())
    batch = hashlib.sha256(run.encode()).hexdigest()
    key = "raw/measurements/" + batch + ".json"
    try:
        rows = read_json(key)
    except s3.exceptions.NoSuchKey:
        rows = [probe(host, run, follow) for host in TARGETS for follow in (False, True)]
        put_json(key, rows)
    columns = list(rows[0])
    vals = ",".join("(" + ",".join(literal(row[k], k) for k in columns) + ")" for row in rows)
    sql = (
        "MERGE INTO connectivity_copilot.measurements t USING (VALUES "
        + vals
        + ") s("
        + ",".join(columns)
        + ") ON t.id=s.id WHEN NOT MATCHED THEN INSERT ("
        + ",".join(columns)
        + ") VALUES ("
        + ",".join("s." + k for k in columns)
        + ")"
    )
    merge, merge_stats = query(sql, hashlib.sha256(("merge-v2" + batch).encode()).hexdigest())
    result = make_evidence(context)
    report = diagnose(
        [{**row, "status": "ok"} if row.get("status") == "redirect" else row for row in result["items"]]
    )
    for fact in report["facts"]:
        fact["redirect_responses"] = sum(
            is_redirect(row)
            for row in result["items"]
            if all(row[k] == fact[k] for k in ("target", "vantage", "mode", "measurement_kind"))
        )
    report.update(
        window_start=result["window_start"],
        window_end=result["window_end"],
        generated_at=datetime.now(timezone.utc).isoformat(),
        query_id=result["query_id"],
        ingestion_query_id=merge,
        query_statistics=result["statistics"],
        storage="s3-iceberg-athena",
        cloud_deployed=True,
    )
    report["limitations"].append(
        "AWS probe post_tls_ttfb_ms measures completion of HTTP response headers; this is not wire-level first-byte timing."
    )
    report["limitations"].append(
        "First-hop 3xx does not verify the destination. Follow-redirect measurements are separate, owner-only, capped at five redirects, with public DNS revalidated and IP pinned at each hop. Neither mode verifies user flows."
    )
    result["facts"] = report["facts"]
    result["diagnosis"] = report
    put_json("evidence/snapshots/" + result["query_id"] + ".json", result)
    put_json("evidence/latest.json", {"query_id": result["query_id"]})
    put_json("public/measurements.json", {k: v for k, v in result.items() if k != "diagnosis"})
    put_json("public/diagnosis.json", report)
    return {
        "rows_in_batch": len(rows),
        "merge_query_id": merge,
        "read_query_id": result["query_id"],
        "batch": batch,
    }


def analyze(event, context):
    runtime = "arn:aws:bedrock-agentcore:us-east-1:414135856271:runtime/connectivity_copilot-335t2IFSMl"
    evidence = read_json("evidence/latest.json")
    client = boto3.client("bedrock-agentcore", region_name="us-east-1", config=CONFIG)
    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime,
        qualifier="DEFAULT",
        runtimeSessionId=str(uuid.uuid4()),
        payload=json.dumps(
            {
                "query_id": evidence["query_id"],
                "question": "Resume el estado observado y sus limitaciones en español. Cita la consulta y el intervalo real de evidencia.",
            }
        ).encode(),
    )
    with response["response"] as body:
        analysis = json.loads(body.read())
    if analysis.get("status") != "ok" or analysis.get("evidence_query_id") != evidence["query_id"]:
        raise ValueError("Agent did not return evidence provenance")
    put_json("public/analysis/" + evidence["query_id"] + ".json", analysis)
    put_json("public/agent.json", analysis)
    return {
        "status": "ok",
        "evidence_query_id": analysis["evidence_query_id"],
        "sample_count": analysis["sample_count"],
    }


def make_evidence(context):
    from datetime import timedelta

    end = datetime.now(timezone.utc)
    begin = end - timedelta(hours=24)
    sql = (
        "SELECT * FROM connectivity_copilot.measurements WHERE observed_at >= "
        + literal(begin.isoformat(), "observed_at")
        + " AND observed_at < "
        + literal(end.isoformat(), "observed_at")
        + " ORDER BY observed_at DESC"
    )
    q, stats = query(sql)
    rows = fetch_rows(q)
    return {
        "items": rows,
        "query_id": q,
        "statistics": stats,
        "window_hours": 24,
        "window_start": begin.isoformat(),
        "window_end": end.isoformat(),
        "limit": None,
        "truncated_possible": False,
        "generated_at": end.isoformat(),
    }


def tool(event, context):
    from evidence import bounded_evidence

    if type(event.get("hours", 24)) is not int or event.get("hours", 24) != 24:
        raise ValueError("Only the committed 24 hour window is available")
    q = event.get("query_id") or read_json("evidence/latest.json")["query_id"]
    if not isinstance(q, str) or str(uuid.UUID(q)) != q:
        raise ValueError("Invalid evidence query id")
    snapshot = read_json("evidence/snapshots/" + q + ".json")
    if snapshot["query_id"] != q:
        raise ValueError("Evidence provenance mismatch")
    return bounded_evidence(snapshot)
