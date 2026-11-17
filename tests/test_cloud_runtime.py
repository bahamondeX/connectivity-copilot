import importlib.util
from pathlib import Path
from unittest.mock import Mock, patch

import pytest


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", "test-bucket")
    # Deployed ZIP places helper modules next to the handler.
    monkeypatch.syspath_prepend(str(Path("deploy").resolve()))
    spec = importlib.util.spec_from_file_location("cloud_runtime", Path("deploy/cloud_runtime.py"))
    module = importlib.util.module_from_spec(spec)
    with patch("boto3.client", return_value=Mock()):
        spec.loader.exec_module(module)
    return module


def test_only_owner_targets(cloud):
    with pytest.raises(ValueError):
        cloud.probe("other.example", "run")


def test_private_resolution_never_connects(cloud):
    with (
        patch("safe_probe.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]),
        patch("safe_probe.socket.socket") as connect,
    ):
        row = cloud.probe("oscarbahamonde.com", "run")
    assert row["status"] == "error" and row["end_to_end_ms"] is None
    connect.assert_not_called()


def test_literal_escaping_and_bounds(cloud):
    assert cloud.literal("a'b", "target") == "'a''b'"
    for hours in (-1, 169, True, "1; DROP"):
        with pytest.raises(ValueError):
            cloud.tool({"hours": hours}, None)


def test_completed_http_timing(cloud):
    from safe_probe import probe

    measured = dict(
        http_status=200,
        selected_ip="8.8.8.8",
        dns_ms=20,
        tcp_ms=30,
        tls_ms=45,
        post_tls_ttfb_ms=100,
        transfer_ms=100,
        total_ms=275,
    )
    with (
        patch("safe_probe.request_hop", return_value=(measured, None)),
        patch("safe_probe.time.perf_counter", side_effect=[10, 10.3]),
    ):
        row = probe("oscarbahamonde.com", "run")
    assert row["status"] == "ok"
    assert row["dns_ms"] == pytest.approx(20)
    assert row["end_to_end_ms"] == pytest.approx(300)
    assert row["total_ms"] == pytest.approx(275)
    assert row["transfer_ms"] == pytest.approx(100)
