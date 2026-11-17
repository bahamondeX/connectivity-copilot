"""Opt-in real Rust collector over local verified TLS; AWS is simulated by moto.

Set CAUCE_COLLECTOR_BINARY to an explicitly selected existing owner-built
binary. Copy it into temporary storage; never build/write in the proxy repo.
"""

import hashlib
import importlib.util
import ipaddress
import json
import os
import shutil
import ssl
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi.testclient import TestClient
from proxy_ingest_api import make_ingest_app

from tests.test_proxy_events import FIXTURES, NOW
from tests.test_proxy_store import proxy as proxy  # explicit pytest fixture import

BINARY = os.environ.get("CAUCE_COLLECTOR_BINARY")


def tls_material(directory):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Connectivity local test CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    (directory / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (directory / "server.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private = directory / "server-key.pem"
    private.touch(mode=0o600)
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return directory / "ca.pem", directory / "server.pem", private


@pytest.mark.skipif(not BINARY, reason="requires an explicitly selected real Cauce collector binary")
def test_real_collector_retries_lost_ack_and_drains_spool_once(proxy, tmp_path):  # noqa: F811
    sink, token = proxy
    binary = tmp_path / "cauce-collector"
    shutil.copy2(Path(BINARY), binary)
    binary.chmod(0o700)
    source = tmp_path / "access.jsonl"
    # Cauce deliberately waits for a newline before checkpointing a record.
    source.write_bytes((FIXTURES / "http1-source.jsonl").read_bytes().rstrip(b"\n") + b"\n")
    token_path = tmp_path / "token"
    token_path.touch(mode=0o600)
    token_path.write_text(token)
    ca, cert, key = tls_material(tmp_path)
    client = TestClient(make_ingest_app(sink.authorize, sink, lambda: NOW))
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            assert length <= 524288
            payload = self.rfile.read(length)
            response = client.post(
                self.path,
                content=payload,
                headers={
                    "Authorization": self.headers.get("Authorization", ""),
                    "Content-Type": self.headers.get("Content-Type", ""),
                },
            )
            received.append({"batch_id": json.loads(payload)["batch_id"], "status": response.status_code})
            # The first request COMMITTED. Simulate its ACK being unavailable.
            status = 503 if len(received) == 1 else response.status_code
            body = b'{"code":"simulated_lost_ack"}' if status == 503 else response.content
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = tmp_path / "collector.toml"
    config.write_text(
        "[collector]\n"
        + "\n".join(
            [
                f'access_log = "{source}"',
                f'state_path = "{tmp_path / "state.db"}"',
                'delivery = "proposal-http"',
                f'endpoint = "https://127.0.0.1:{server.server_port}/v1/ingest/cauce-proposal"',
                f'token_file = "{token_path}"',
                f'ca_file = "{ca}"',
            ]
        )
        + "\n"
    )

    def run(mode):
        return subprocess.run(
            [str(binary), "--config", str(config), mode], capture_output=True, text=True, timeout=15
        )

    try:
        first = run("--once")
        assert first.returncode != 0, "lost ACK must not discard the local spool"
        pending = json.loads(run("--status").stdout)
        assert pending["pending_batches"] == 1 and pending["pending_events"] == 2
        second = run("--once")
        assert second.returncode == 0, "retry must receive the original full receipt"
        drained = json.loads(run("--status").stdout)
        assert drained["pending_batches"] == drained["pending_events"] == 0
        assert len(received) == 2 and received[0] == received[1]
        rows = sink.read_accepted(sink.authorize(token), received[0]["batch_id"])
        assert len(rows) == 2
        state = sink.store.control.scan()["Items"]
        assert len([item for item in state if item["pk"].startswith("INGEST_JOB#")]) == 1
        assert all(item["used_microusd"] == 2000 for item in state if item["sk"].startswith("COST#"))
        receipt = {
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "transport": "verified local HTTPS with explicit temporary CA",
            "aws": "moto simulation; no live AWS writes",
            "first_committed_response_hidden": True,
            "retry_used_same_batch": True,
            "spool_before_retry": pending["pending_events"],
            "spool_after_retry": drained["pending_events"],
            "unique_events": len(rows),
        }
        if importlib.util.find_spec("duckdb"):
            import pyarrow.parquet as pq

            from copilot.proxy_consumer import ProxyConsumer
            from tests.proxy_sql_lab import SQLLab

            lab = SQLLab()
            job = next(item for item in state if item["pk"].startswith("INGEST_JOB#"))
            result = ProxyConsumer(sink, lab, clock=lambda: int(NOW.timestamp())).run(
                {"job_id": job["pk"].split("#", 1)[1]}
            )
            assert result["status"] == "done"
            parquet = tmp_path / "cauce-events.parquet"
            lab.export_parquet(parquet)
            assert pq.read_table(parquet).num_rows == 2
            receipt["consumer"] = {
                "status": "done",
                "sql_engine": "DuckDB 1.4.3, not Athena",
                "parquet_rows": 2,
                "evidence_query_id_present": bool(result["query_id"]),
            }
        print(json.dumps(receipt, sort_keys=True))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        client.close()
