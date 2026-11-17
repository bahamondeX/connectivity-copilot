from unittest.mock import Mock

import pytest

from copilot.cloud_contracts import search_evidence, start_hourly_query, write_raw
from copilot.store import Store
from copilot.tools import evidence_tool


def test_athena_bounds():
    client = Mock()
    client.start_query_execution.return_value = {"QueryExecutionId": "q1"}
    assert start_hourly_query(client, "connectivity", "demo", 24) == "q1"
    assert "LIMIT 1000" in client.start_query_execution.call_args.kwargs["QueryString"]
    for hours in (0, 169, True, "24; DROP TABLE x"):
        with pytest.raises(ValueError):
            start_hourly_query(client, "connectivity", "demo", hours)
    with pytest.raises(ValueError):
        start_hourly_query(client, "x;DROP", "demo")


def test_s3_retry_key_stable():
    client = Mock()
    one = write_raw(client, "bucket", {"id": "run-1", "mode": "live"})
    two = write_raw(client, "bucket", {"id": "run-1", "mode": "live"})
    assert one["key"] == two["key"] and not one["iceberg_committed"]


def test_opensearch_is_bounded():
    client = Mock()
    search_evidence(client, "evidence", "DNS failures")
    assert client.search.call_args.kwargs["body"]["size"] == 5
    with pytest.raises(ValueError):
        search_evidence(client, "evidence", "x" * 501)


def test_langchain_tool(tmp_path):
    tool = evidence_tool(Store(str(tmp_path / "db")))
    assert tool.invoke({"limit": 10})["facts"] == []
    with pytest.raises(ValueError):
        tool.invoke({"limit": 1001})
