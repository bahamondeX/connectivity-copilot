"""Opt-in local SQL/Parquet checks. No claim that DuckDB is Athena engine 3."""

import copy
import importlib.util
import uuid

import pyarrow.parquet as pq
import pytest

from copilot.identity import Principal
from copilot.proxy_consumer import ProxyConsumer
from copilot.proxy_events import TIMINGS, normalized_event
from copilot.proxy_queries import TABLE, delete_plan, mart_query, plans
from tests.proxy_sql_lab import SQLLab
from tests.test_proxy_consumer import accepted
from tests.test_proxy_events import NOW, event
from tests.test_proxy_store import EPOCH
from tests.test_proxy_store import proxy as proxy

pytestmark = pytest.mark.skipif(
    not importlib.util.find_spec("duckdb"), reason="optional pinned SQL lab dependency is not installed"
)


def test_consumer_executes_real_merge_sql_and_materializes_parquet(proxy, tmp_path):  # noqa: F811
    source, prepared, job_id, _ = accepted(proxy)
    lab = SQLLab()
    result = ProxyConsumer(source, lab, clock=lambda: EPOCH).run({"job_id": job_id})
    assert result["status"] == "done"
    queries = plans(prepared.mapping, list(prepared.rows))
    lab.start(queries[1], queries[1].token(str(uuid.uuid4())))
    assert lab.db.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] == 1
    artifact = tmp_path / "events.parquet"
    lab.export_parquet(artifact)
    table = pq.read_table(artifact)
    assert table.num_rows == 1 and table.column("id")[0].as_py() == prepared.rows[0]["id"]
    assert pq.ParquetFile(artifact).metadata.row_group(0).column(0).compression == "ZSTD"
    sql = mart_query(
        Principal(prepared.mapping.user_id),
        prepared.mapping.namespace_id,
        now=__import__("datetime").datetime.fromtimestamp(EPOCH + 1, __import__("datetime").timezone.utc),
    )
    assert lab.db.execute(sql).fetchone()[3] == 1


def test_conflicts_are_detected_by_sql_and_delete_never_erases_another_namespace(proxy):  # noqa: F811
    source, prepared, job_id, _ = accepted(proxy)
    lab = SQLLab()
    queries = plans(prepared.mapping, list(prepared.rows))
    lab.start(queries[1], queries[1].token(job_id))
    foreign_ns = str(uuid.uuid4())
    lab.db.execute(f"INSERT INTO {TABLE} SELECT * REPLACE (? AS namespace_id) FROM {TABLE}", [foreign_ns])
    lab.db.execute(
        f"UPDATE {TABLE} SET payload_hash='changed' WHERE namespace_id=?", [prepared.mapping.namespace_id]
    )
    q = lab.start(queries[0], queries[0].token(job_id))
    assert lab.rows(q) == [{"conflicts": "1"}]
    plan = delete_plan(prepared.mapping)
    lab.start(plan, plan.token(str(uuid.uuid4())))
    assert lab.db.execute(f"SELECT namespace_id FROM {TABLE}").fetchall() == [(foreign_ns,)]


def test_precision_zero_and_null_survive_real_sql_round_trip(proxy):  # noqa: F811
    source, prepared, job_id, _ = accepted(proxy)
    rows = copy.deepcopy(list(prepared.rows))
    row = rows[0]
    row.update(
        observed_at="2026-11-17T00:00:00.123456+00:00",
        dns_ms=0,
        dns_state="observed",
        tls_ms=None,
        tls_state="unknown",
    )
    lab = SQLLab()
    queries = plans(prepared.mapping, rows)
    lab.start(queries[1], queries[1].token(job_id))
    data = lab.db.execute(
        f"SELECT observed_at,observed_at_text,dns_ms,tls_ms,tls_state FROM {TABLE}"
    ).fetchone()
    assert data[0].microsecond == 123000 and data[1] == row["observed_at"]
    assert data[2] == 0 and data[3] is None and data[4] == "unknown"


def test_full_128_event_batch_has_bounded_sql_and_real_merge_round_trip(proxy):  # noqa: F811
    source, prepared, job_id, _ = accepted(proxy)
    values = []
    for _ in range(128):
        value = event()
        value.update(
            event_id=str(uuid.uuid4()),
            request_id=str(uuid.uuid4()),
            duration_ms=86400000,
            transfer_ms=86400000,
            request_bytes=9223372036854775807,
            response_bytes=9223372036854775807,
        )
        value["attempts"][0].update(reused=False, **{name: 86400000 for name in TIMINGS[:-1]})
        values.append(normalized_event(value, prepared.mapping, NOW))
    queries = plans(prepared.mapping, values)
    assert all(len(plan.sql.encode()) <= 240000 for plan in queries)
    lab = SQLLab()
    for plan in queries:
        query_id = lab.start(plan, plan.token(job_id))
    assert len(lab.rows(query_id)) == 128
    assert lab.db.execute(f"SELECT count(*),sum(request_bytes::HUGEINT) FROM {TABLE}").fetchone() == (
        128,
        128 * 9223372036854775807,
    )
