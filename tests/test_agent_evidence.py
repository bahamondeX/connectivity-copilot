import json

import pytest

from copilot.agent_evidence import prepare_evidence, serialize_evidence


def evidence(n):
    return dict(
        query_id="athena-query-123",
        generated_at="2026-11-16T00:00:00Z",
        window_hours=24,
        limit=500,
        truncated_possible=n >= 500,
        items=[
            dict(
                id=str(i),
                observed_at=f"2026-11-16T00:{i // 60:02d}:{i % 60:02d}Z",
                target="https://example.com/",
                vantage="us-east-1",
                mode="live",
                status="ok",
                end_to_end_ms=i,
                unused="x" * 1000,
            )
            for i in range(n)
        ],
    )


def test_oversized_evidence_preserves_json_provenance_and_coverage():
    source = evidence(500)
    assert len(json.dumps(source)) > 45000
    payload = serialize_evidence(source)
    assert len(payload) <= 45000
    result = json.loads(payload)
    assert result["query_id"] == "athena-query-123"
    assert result["truncated_possible"] is True
    coverage = result["coverage"]
    assert 0 < coverage["included_detail_rows"] < 500
    assert coverage["included_detail_rows"] + coverage["omitted_detail_rows"] == 500
    assert len(result["items"]) == coverage["included_detail_rows"]
    assert result["items"][0]["id"] == "499"
    assert result["aggregates"][0]["samples"] == 500
    assert result["aggregates"][0]["median_end_to_end_ms"] == 249.5
    assert len(source["items"]) == 500 and "unused" in source["items"][0]


def test_empty_and_small_evidence():
    assert prepare_evidence(evidence(0))["coverage"]["omitted_detail_rows"] == 0
    result = prepare_evidence(evidence(2))
    assert result["coverage"]["included_detail_rows"] == 2
    assert result["truncated_possible"] is False


def test_metadata_over_budget_fails_closed():
    with pytest.raises(ValueError, match="metadata"):
        prepare_evidence(evidence(1), max_chars=20)
