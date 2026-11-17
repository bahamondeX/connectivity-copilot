from fastapi.testclient import TestClient
from proxy_ingest_api import make_ingest_app

from copilot.proxy_events import MAX_BODY
from copilot.proxy_ingest import IngressGrant
from tests.test_proxy_events import BATCH, NOW, event, mapping
from tests.test_proxy_ingest import MemorySink, proposal

HEADERS = {"Authorization": "Bearer test-only-token", "Content-Type": "application/json"}
ROUTE = "/v1/ingest/cauce-proposal"


def client(sink=None):
    def authorize(token):
        if token != "test-only-token":
            raise PermissionError("must not disclose token")
        return IngressGrant(mapping(), BATCH, "0" * 64)

    return TestClient(make_ingest_app(authorize, sink or MemorySink(), lambda: NOW))


def test_http_collector_ack_is_exact_and_private():
    response = client().post(ROUTE, headers=HEADERS, content=proposal([event()]))
    assert response.status_code == 200
    assert response.json() == {"batch_id": BATCH, "accepted_count": 1}
    assert response.headers["cache-control"] == "private, no-store"


def test_authorization_happens_before_any_parsing_or_storage():
    sink = MemorySink()
    for headers in [{}, {**HEADERS, "Authorization": "Bearer revoked-token"}]:
        response = client(sink).post(ROUTE, headers=headers, content=b"invalid private content")
        assert response.status_code == 401
        assert response.json() == {"code": "unauthorized"}
    assert sink.writes == 0


def test_protocol_cannot_be_switched_by_media_type():
    response = client().post(
        ROUTE, headers={**HEADERS, "Content-Type": "application/x-ndjson"}, content=b"invalid"
    )
    assert response.status_code == 415


def test_large_stream_is_rejected_without_persisting():
    sink = MemorySink()
    response = client(sink).post(ROUTE, headers=HEADERS, content=b"a" * (MAX_BODY + 1))
    assert response.status_code == 413 and sink.writes == 0


def test_ndjson_route_reports_rejected_lines_without_their_contents():
    response = client().post(
        "/v1/ingest/proxy-events",
        headers={**HEADERS, "Content-Type": "application/x-ndjson", "X-Batch-ID": BATCH},
        content=b'{"secret":"do-not-return"}\n',
    )
    assert response.status_code == 207
    assert response.json()["accepted_count"] == 0
    assert "do-not-return" not in response.text


def test_storage_failure_is_retryable_without_false_full_ack():
    class BrokenSink:
        def persist(self, batch):
            raise OSError("private infrastructure details")

    response = client(BrokenSink()).post(ROUTE, headers=HEADERS, content=proposal([event()]))
    assert response.status_code == 503 and response.headers["retry-after"] == "5"
    assert response.json() == {"code": "storage_unavailable"}


def test_bad_proposal_does_not_receive_partial_ack():
    sink = MemorySink()
    value = event()
    value["user_id"] = "foreign"
    response = client(sink).post(ROUTE, headers=HEADERS, content=proposal([event(), value]))
    assert response.status_code == 422 and sink.writes == 0
