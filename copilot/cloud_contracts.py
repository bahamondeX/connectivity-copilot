"""Cloud integration contracts, tested with injected clients; NOT deployed."""

import hashlib
import json
import re


def start_hourly_query(athena_client, database, workgroup, hours=24):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", database):
        raise ValueError("Invalid database identifier")
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError("Window must be 1..168 hours")
    sql = (
        f"SELECT * FROM {database}.hourly "
        f"WHERE hour >= current_timestamp - INTERVAL '{hours}' HOUR LIMIT 1000"
    )
    return athena_client.start_query_execution(
        QueryString=sql, QueryExecutionContext={"Database": database}, WorkGroup=workgroup
    )["QueryExecutionId"]


def write_raw(s3_client, bucket, row):
    # Stable key for a retried event. Configure version retention in the bucket.
    token = hashlib.sha256(row["id"].encode()).hexdigest()
    body = json.dumps(row, sort_keys=True).encode()
    key = f"raw/measurements/{token}.json"
    s3_client.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    return {"bucket": bucket, "key": key, "bytes": len(body), "iceberg_committed": False}


def search_evidence(client, index, query):
    if not query.strip() or len(query) > 500:
        raise ValueError("Query must be 1..500 characters")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", index):
        raise ValueError("Invalid index")
    return client.search(
        index=index,
        body={
            "size": 5,
            "_source": ["text", "source_url", "retrieved_at"],
            "query": {"match": {"text": query}},
        },
    )


# Lexical search only. Embeddings, SigV4, index provisioning and hybrid search are pending.
