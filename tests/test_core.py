import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from copilot.api import create_app
from copilot.diagnosis import diagnose
from copilot.probe import measure, public_addresses, validate_target
from copilot.store import Store


@pytest.fixture
def rows():
    with open("fixtures/replay.json") as f:
        return json.load(f)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/",
        "http://example.org/",
        "https://user:pass@example.org/",
        "https://example.org/?token=secret",
        "https://example.org:8443/",
    ],
)
def test_url_restrictions(url):
    if "127.0.0.1" in url:
        with pytest.raises(ValueError):
            public_addresses("127.0.0.1")
    else:
        with pytest.raises(ValueError):
            validate_target(url, [url])


def test_exact_allowlist():
    with pytest.raises(ValueError):
        validate_target("https://example.org.evil/", ["https://example.org/"])


def test_mixed_dns_rejected():
    with patch(
        "socket.getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443)), (0, 0, 0, 0, ("10.0.0.1", 443))]
    ):
        with pytest.raises(ValueError):
            public_addresses("approved.example")


def test_probe_pins_ip_and_preserves_tls():
    timing = dict(
        http_code=200, time_connect=0.03, time_appconnect=0.07, time_starttransfer=0.1, time_total=0.2
    )
    with (
        patch("copilot.probe.public_addresses", return_value=["8.8.8.8"]),
        patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(timing))) as run,
    ):
        row = measure("https://example.org/", ["https://example.org/"])
    args = run.call_args.args[0]
    assert "--resolve" in args and "--location" not in args and "--insecure" not in args
    assert row["tls_ms"] == 40 and row["post_tls_ttfb_ms"] == 30
    assert row["status"] == "ok"


def test_failed_probe_is_not_healthy():
    with (
        patch("copilot.probe.public_addresses", return_value=["8.8.8.8"]),
        patch("subprocess.run", return_value=SimpleNamespace(returncode=28, stdout="")),
    ):
        row = measure("https://example.org/", ["https://example.org/"])
    assert row["status"] == "error" and row["total_ms"] is None


def test_idempotency_and_parquet(tmp_path, rows):
    import pyarrow.parquet as pq

    store = Store(str(tmp_path / "db"))
    assert all(store.put(r) for r in rows)
    assert not any(store.put(r) for r in rows)
    result = store.export(tmp_path / "rows.parquet")
    assert result["rows"] == 8 and result["iceberg_committed"] is False
    table = pq.read_table(tmp_path / "rows.parquet")
    assert table.num_rows == 8
    assert table.schema.field("observed_at").type.tz == "UTC"


def test_diagnosis_keeps_provenance_and_abstains(rows):
    live = dict(rows[0], id="live-test", mode="live")
    report = diagnose(rows + [live])
    assert len(report["facts"]) == 2
    assert all(f["stale"] for f in report["facts"])
    assert "Insufficient evidence" in report["conclusion"]
    assert sum(f["samples"] for f in report["facts"]) == 9


def test_empty_abstention():
    assert diagnose([])["facts"] == []


def test_api(tmp_path, rows):
    path = str(tmp_path / "db")
    store = Store(path)
    for row in rows:
        store.put(row)
    with TestClient(create_app(path)) as client:
        assert client.get("/health").json()["cloud_deployed"] is False
        assert client.get("/measurements?limit=10001").status_code == 422
        assert len(client.get("/measurements?limit=2").json()["items"]) == 2
        assert client.get("/diagnosis").json()["facts"][0]["failed"] == 2
        assert client.post("/probe", json={"target": "http://localhost"}).status_code == 404


@pytest.mark.parametrize("http_code", [200, 503])
def test_end_to_end_includes_dns_and_process_overhead(http_code):
    timing = dict(
        http_code=http_code, time_connect=0.03, time_appconnect=0.07, time_starttransfer=0.1, time_total=0.2
    )
    with (
        patch("copilot.probe.public_addresses", return_value=["8.8.8.8"]),
        patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(timing))),
        patch("copilot.probe.time.perf_counter", side_effect=[10.0, 10.025, 10.250]),
    ):
        row = measure("https://example.org/", ["https://example.org/"])
    assert row["dns_ms"] == 25.0
    assert row["total_ms"] == 200.0  # legacy curl transfer semantics preserved
    assert row["end_to_end_ms"] == 250.0  # includes 25ms DNS + 25ms process overhead
    assert row["status"] == ("ok" if http_code == 200 else "http_error")


def test_timing_migration_does_not_reconstruct_old_values(tmp_path, rows):
    import pyarrow.parquet as pq

    current = dict(rows[0], id="current", end_to_end_ms=250.0)
    report = diagnose(rows + [current])
    assert report["facts"][0]["end_to_end_samples"] == 1
    assert report["facts"][0]["median_end_to_end_ms"] == 250.0
    assert diagnose(rows)["facts"][0]["median_end_to_end_ms"] is None
    store = Store(str(tmp_path / "db"))
    store.put(rows[0])
    store.put(current)
    store.export(tmp_path / "timing.parquet")
    values = pq.read_table(tmp_path / "timing.parquet")["end_to_end_ms"].to_pylist()
    assert sorted(v for v in values if v is not None) == [250.0] and values.count(None) == 1


def test_failed_transfer_has_no_completed_duration():
    with (
        patch("copilot.probe.public_addresses", return_value=["8.8.8.8"]),
        patch("subprocess.run", return_value=SimpleNamespace(returncode=28, stdout="")),
        patch("copilot.probe.time.perf_counter", side_effect=[10.0, 10.025, 22.025]),
    ):
        row = measure("https://example.org/", ["https://example.org/"])
    assert row["dns_ms"] == 25 and row["total_ms"] is None and row["end_to_end_ms"] is None
