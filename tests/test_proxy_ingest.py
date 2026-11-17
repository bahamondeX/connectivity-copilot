"""Contract tests with a fake sink, NOT evidence of deployed AWS persistence."""

import json
from dataclasses import replace

import pytest

from copilot.proxy_events import ProxyInputError
from copilot.proxy_ingest import BatchConflict, DurableReceipt, accept_batch, prepare_batch
from tests.test_proxy_events import BATCH, NOW, event, mapping


class MemorySink:
    def __init__(self):
        self.receipts = {}
        self.writes = 0

    def persist(self, batch):
        key = (batch.mapping.user_id, batch.mapping.namespace_id, batch.batch_id)
        prior = self.receipts.get(key)
        if prior and prior.digest != batch.digest:
            raise BatchConflict("batch_conflict")
        if prior:
            return prior
        self.writes += 1
        result = DurableReceipt(batch.batch_id, batch.digest)
        self.receipts[key] = result
        return result


def proposal(events):
    return json.dumps({"contract_version": "proposal-1", "batch_id": BATCH, "events": events}).encode()


def prepare(events=None):
    return prepare_batch(proposal(events or [event()]), "application/json", mapping(), now=NOW)


def test_collector_requires_exact_full_ack_after_persistence():
    sink = MemorySink()
    status, ack = accept_batch(prepare(), sink)
    assert status == 200 and ack == {"batch_id": BATCH, "accepted_count": 1}
    assert sink.writes == 1


def test_proposal_rejects_entire_batch_and_does_not_reach_sink():
    invalid = event()
    invalid["headers"] = {"Authorization": "secret"}
    with pytest.raises(ProxyInputError, match="invalid_proposal_event"):
        prepare([event(), invalid])


def test_ndjson_partial_rejection_only_returns_static_codes():
    body = json.dumps(event()).encode() + b'\n{"token":"never-return-this"}\ninvalid\n'
    batch = prepare_batch(body, "application/x-ndjson", mapping(), batch_id=BATCH, now=NOW)
    status, ack = accept_batch(batch, MemorySink())
    assert status == 207 and ack["accepted_count"] == 1
    assert [error["line"] for error in ack["errors"]] == [1, 2]
    assert "never-return" not in json.dumps(ack) + repr(batch)


def test_duplicate_events_count_toward_full_ack_but_only_one_stored_row():
    batch = prepare([event(), event()])
    assert len(batch.rows) == 1 and batch.accepted_count == 2
    assert accept_batch(batch, MemorySink())[1]["accepted_count"] == 2


def test_same_event_different_payload_fails_before_any_persistence():
    changed = event()
    changed["duration_ms"] += 1
    with pytest.raises(BatchConflict, match="event_conflict"):
        prepare([event(), changed])


def test_identical_retry_has_same_ack_and_no_second_quota_reservation():
    sink = MemorySink()
    first = accept_batch(prepare(), sink)
    assert accept_batch(prepare(), sink) == first
    assert sink.writes == 1
    changed = event()
    changed["duration_ms"] += 1
    with pytest.raises(BatchConflict, match="batch_conflict"):
        accept_batch(prepare([changed]), sink)
    assert sink.writes == 1


def test_identical_batch_uuid_in_another_namespace_is_independent():
    sink = MemorySink()
    accept_batch(prepare(), sink)
    other = mapping(namespace_id="eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")
    batch = prepare_batch(proposal([event()]), "application/json", other, now=NOW)
    accept_batch(batch, sink)
    assert sink.writes == 2


def test_sink_failure_never_produces_a_success_ack():
    class FailedSink:
        def persist(self, batch):
            raise OSError("unavailable")

    with pytest.raises(OSError):
        accept_batch(prepare(), FailedSink())


@pytest.mark.parametrize("wrong_field", ["batch_id", "digest"])
def test_mismatched_receipt_never_produces_a_success_ack(wrong_field):
    class WrongSink:
        def persist(self, batch):
            return replace(DurableReceipt(batch.batch_id, batch.digest), **{wrong_field: "wrong"})

    with pytest.raises(RuntimeError, match="invalid_durable_receipt"):
        accept_batch(prepare(), WrongSink())
