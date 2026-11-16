import json
import socket
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from copilot.store import Store
from copilot.probe import validate_target, public_addresses, measure
from copilot.api import create_app
from copilot.diagnosis import diagnose

@pytest.fixture
def rows():
    with open("fixtures/replay.json") as f:return json.load(f)

@pytest.mark.parametrize("url",["https://127.0.0.1/","http://example.org/","https://user:pass@example.org/","https://example.org/?token=secret","https://example.org:8443/"])
def test_url_restrictions(url):
    if "127.0.0.1" in url:
        with pytest.raises(ValueError):public_addresses("127.0.0.1")
    else:
        with pytest.raises(ValueError):validate_target(url,[url])

def test_exact_allowlist():
    with pytest.raises(ValueError):validate_target("https://example.org.evil/",["https://example.org/"])

def test_mixed_dns_rejected():
    with patch("socket.getaddrinfo",return_value=[(0,0,0,0,("8.8.8.8",443)),(0,0,0,0,("10.0.0.1",443))]):
        with pytest.raises(ValueError):public_addresses("approved.example")

def test_probe_pins_ip_and_preserves_tls():
    timing=dict(http_code=200,time_connect=.03,time_appconnect=.07,time_starttransfer=.1,time_total=.2)
    with patch("copilot.probe.public_addresses",return_value=["8.8.8.8"]), patch("subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps(timing))) as run:
        row=measure("https://example.org/",["https://example.org/"])
    args=run.call_args.args[0]
    assert "--resolve" in args and "--location" not in args and "--insecure" not in args
    assert row["tls_ms"]==40 and row["post_tls_ttfb_ms"]==30
    assert row["status"]=="ok"

def test_failed_probe_is_not_healthy():
    with patch("copilot.probe.public_addresses",return_value=["8.8.8.8"]), patch("subprocess.run",return_value=SimpleNamespace(returncode=28,stdout="")):
        row=measure("https://example.org/",["https://example.org/"])
    assert row["status"]=="error" and row["total_ms"] is None

def test_idempotency_and_parquet(tmp_path,rows):
    import pyarrow.parquet as pq
    store=Store(str(tmp_path/"db"))
    assert all(store.put(r) for r in rows)
    assert not any(store.put(r) for r in rows)
    result=store.export(tmp_path/"rows.parquet")
    assert result["rows"]==8 and result["iceberg_committed"] is False
    table=pq.read_table(tmp_path/"rows.parquet")
    assert table.num_rows==8
    assert table.schema.field("observed_at").type.tz=="UTC"

def test_diagnosis_keeps_provenance_and_abstains(rows):
    live=dict(rows[0],id="live-test",mode="live")
    report=diagnose(rows+[live])
    assert len(report["facts"])==2
    assert all(f["stale"] for f in report["facts"])
    assert "Insufficient evidence" in report["conclusion"]
    assert sum(f["samples"] for f in report["facts"])==9

def test_empty_abstention():
    assert diagnose([])["facts"]==[]

def test_api(tmp_path,rows):
    path=str(tmp_path/"db")
    store=Store(path)
    for row in rows:store.put(row)
    with TestClient(create_app(path)) as client:
        assert client.get("/health").json()["cloud_deployed"] is False
        assert client.get("/measurements?limit=10001").status_code==422
        assert len(client.get("/measurements?limit=2").json()["items"])==2
        assert client.get("/diagnosis").json()["facts"][0]["failed"]==2
        assert client.post("/probe",json={"target":"http://localhost"}).status_code==404
