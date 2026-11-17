import importlib.util
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from evidence import bounded_evidence
from fastapi.testclient import TestClient

from copilot.diagnosis import diagnose


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", "test")
    spec = importlib.util.spec_from_file_location("cloud_runtime", Path("deploy/cloud_runtime.py"))
    module = importlib.util.module_from_spec(spec)
    with patch("boto3.client", return_value=Mock()):
        spec.loader.exec_module(module)
    return module


def test_all_rows_paginated_no_500_row_cutoff(runtime):
    def row(*values):
        return {"Data": [{"VarCharValue": v} for v in values]}

    runtime.athena.get_paginator.return_value.paginate.return_value = [
        {
            "ResultSet": {
                "Rows": [
                    row("id", "observed_at", "http_status"),
                    *[row(str(i), "2026-11-16 10:00:00", "302") for i in range(501)],
                ]
            }
        },
        {"ResultSet": {"Rows": [row("last", "2026-11-16 10:01:00", "200")]}},
    ]
    rows = runtime.fetch_rows("qid")
    assert len(rows) == 502 and rows[-1]["http_status"] == 200
    assert all(r["measurement_kind"] == "first_hop" for r in rows)


def test_closed_window_and_only_one_query(runtime):
    runtime.query = Mock(return_value=("qid", {}))
    runtime.fetch_rows = Mock(return_value=[])
    result = runtime.make_evidence(None)
    sql = runtime.query.call_args.args[0]
    assert "current_timestamp" not in sql and "LIMIT" not in sql
    assert "observed_at >=" in sql and "observed_at <" in sql
    assert result["window_start"] < result["window_end"]
    runtime.query.assert_called_once()


def test_readonly_tool_uses_pinned_snapshot_never_requeries(runtime):
    q = str(uuid.uuid4())
    snapshot = {
        "query_id": q,
        "window_start": "start",
        "window_end": "end",
        "window_hours": 24,
        "generated_at": "now",
        "statistics": {},
        "truncated_possible": False,
        "items": [],
        "facts": [],
    }
    runtime.read_json = Mock(return_value=snapshot)
    runtime.query = Mock(side_effect=AssertionError("Must not query again"))
    result = runtime.tool({"query_id": q}, None)
    assert result["query_id"] == q
    runtime.read_json.assert_called_once_with("evidence/snapshots/" + q + ".json")


@pytest.mark.parametrize("qid", ["../public/agent", "other", "", 42])
def test_evidence_ids_cannot_address_arbitrary_s3_keys(runtime, qid):
    runtime.read_json = Mock(return_value={"query_id": "invalid"})
    with pytest.raises((ValueError, TypeError, AttributeError)):
        runtime.tool({"query_id": qid}, None)


def test_bounded_model_evidence_keeps_full_window_aggregates():
    rows = [
        dict(
            id=str(i),
            target="https://example/",
            vantage="test",
            mode="live",
            status="ok",
            observed_at="2026-11-16T10:00:00+00:00",
            end_to_end_ms=i,
            total_ms=i,
        )
        for i in range(600)
    ]
    facts = diagnose(rows)["facts"]
    source = dict(
        query_id="qid",
        window_start="s",
        window_end="e",
        window_hours=24,
        generated_at="now",
        statistics={},
        truncated_possible=False,
        facts=facts,
        items=rows,
    )
    result = bounded_evidence(source)
    assert result["sample_count"] == 600
    assert result["facts"][0]["median_end_to_end_ms"] == 299.5
    assert len(result["items"]) <= 60
    assert bounded_evidence(result)["facts"][0]["median_end_to_end_ms"] == 299.5
    assert result["facts"][0]["evidence_id_count"] == 600


def test_overview_never_mixes_agent_query_ids(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", "test")
    with patch("boto3.client", return_value=Mock()):
        import api_runtime
    client = TestClient(api_runtime.app)
    with patch.object(
        api_runtime,
        "read_json",
        side_effect=[{"query_id": "new"}, {"status": "ok", "evidence_query_id": "old"}],
    ):
        assert client.get("/overview").status_code == 503
    with patch.object(
        api_runtime,
        "read_json",
        side_effect=[{"query_id": "same"}, {"status": "ok", "evidence_query_id": "same"}],
    ):
        result = client.get("/overview").json()
        assert result["diagnosis"]["query_id"] == result["agent"]["evidence_query_id"]
