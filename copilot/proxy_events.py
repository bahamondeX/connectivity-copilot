"""Pinned Cauce JSONL validation and a privacy-minimized canonical event.

No event supplies an authorization identity. Mappings are server-owned inputs.
Raw headers, bodies, paths and arbitrary free text are never returned for storage.
"""

import hashlib
import json
import math
import re
import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from .identity import subject
from .tenant_queries import identifier

MAX_BODY = 524288
MAX_EVENTS = 128
MAX_LINE = 16384
TIMINGS = ("pool_wait_ms", "connect_gate_ms", "dns_ms", "tcp_ms", "tls_ms", "headers_ms", "transfer_ms")
SAFE_CODES = {
    "complete",
    "cancelled",
    "rejected",
    "stream_timeout",
    "body_error",
    "body_limit",
    "upstream",
    "downstream",
    "upstream_or_downstream",
    "proxy",
    "capacity",
    "request_or_transport",
    "stream",
    "websocket",
    "transfer",
    "tunnel",
    "headers_timeout",
    "request_deadline",
    "websocket_idle_timeout",
    "websocket_max_age",
    "tunnel_cancelled",
    "tunnel_io_error",
    "upgrade_failed",
}
SCHEMA_PATH = Path(__file__).with_name("schemas") / "cauce-access-log-1.1.json"
SOURCE_SCHEMA = json.loads(SCHEMA_PATH.read_text())
VALIDATOR = Draft202012Validator(SOURCE_SCHEMA, format_checker=FormatChecker())


class ProxyInputError(ValueError):
    """Static error codes only; never include rejected values or parser messages."""


@dataclass(frozen=True)
class ParsedBatch:
    batch_id: str
    events: tuple
    errors: tuple
    compatibility: bool


@dataclass(frozen=True)
class NamespaceMapping:
    user_id: str
    namespace_id: str
    host_id: str
    route_id: str
    upstream_id: str | None = None
    transport: str = "unknown"

    def __post_init__(self):
        subject(self.user_id)
        identifier(self.namespace_id)
        identifier(self.host_id)
        if not isinstance(self.route_id, str):
            raise ProxyInputError("invalid_mapping")
        for value in [self.route_id, self.upstream_id]:
            if value is not None and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", value):
                raise ProxyInputError("invalid_mapping")
        if self.transport not in {"unknown", "tcp", "tls", "unix"}:
            raise ProxyInputError("invalid_transport")


def canonical_uuid(value):
    if not isinstance(value, str):
        raise ProxyInputError("invalid_id")
    try:
        result = str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise ProxyInputError("invalid_id") from None
    if result != value.lower():
        raise ProxyInputError("invalid_id")
    return result


def json_object(data):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ProxyInputError("duplicate_json_key")
            result[key] = value
        return result

    def invalid(_):
        raise ProxyInputError("nonfinite_number")

    try:
        value = json.loads(data, object_pairs_hook=pairs, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError):
        raise ProxyInputError("invalid_json") from None
    if not isinstance(value, dict):
        raise ProxyInputError("invalid_object")
    return value


def decoded_body(body, encoding):
    if not isinstance(body, bytes) or not body or len(body) > MAX_BODY:
        raise ProxyInputError("body_size")
    if encoding in {"", "identity"}:
        return body
    if encoding != "gzip":
        raise ProxyInputError("unsupported_encoding")
    try:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(body, MAX_BODY + 1)
        if len(raw) > MAX_BODY or decoder.unconsumed_tail:
            raise ProxyInputError("body_size")
        raw += decoder.flush(MAX_BODY + 1 - len(raw))
        if len(raw) > MAX_BODY:
            raise ProxyInputError("body_size")
        if not decoder.eof or decoder.unused_data:
            raise ProxyInputError("invalid_gzip")
        return raw
    except zlib.error:
        raise ProxyInputError("invalid_gzip") from None


def parse_batch(body, content_type, encoding="identity", batch_id=None):
    raw = decoded_body(body, encoding)
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "application/json":
        envelope = json_object(raw)
        if (
            set(envelope) != {"contract_version", "batch_id", "events"}
            or envelope["contract_version"] != "proposal-1"
        ):
            raise ProxyInputError("unsupported_contract")
        events = envelope["events"]
        if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS:
            raise ProxyInputError("event_count")
        if not all(isinstance(event, dict) for event in events):
            raise ProxyInputError("invalid_object")
        return ParsedBatch(canonical_uuid(envelope["batch_id"]), tuple(events), (), True)
    if media != "application/x-ndjson":
        raise ProxyInputError("unsupported_media_type")
    batch = canonical_uuid(batch_id)
    lines = raw.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    if not 1 <= len(lines) <= MAX_EVENTS:
        raise ProxyInputError("event_count")
    events, errors = [], []
    for index, line in enumerate(lines):
        try:
            if not line or len(line) > MAX_LINE:
                raise ProxyInputError("line_size")
            events.append(json_object(line))
        except ProxyInputError as exc:
            events.append(None)
            errors.append({"line": index, "code": str(exc)})
    return ParsedBatch(batch, tuple(events), tuple(errors), False)


def normalized_event(event, mapping, now=None):
    if not isinstance(event, dict):
        raise ProxyInputError("invalid_object")
    try:
        VALIDATOR.validate(event)
    except ValidationError:
        raise ProxyInputError("source_schema") from None
    if event["route_id"] != mapping.route_id or (
        mapping.upstream_id is not None and event["upstream_id"] != mapping.upstream_id
    ):
        raise ProxyInputError("unmapped_route")
    ids = {name: canonical_uuid(event[name]) for name in ("event_id", "instance_id", "request_id")}
    trace = event["traceparent"]
    if trace and (trace[3:35] == "0" * 32 or trace[36:52] == "0" * 16):
        raise ProxyInputError("invalid_traceparent")
    try:
        stamp = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise ProxyInputError("invalid_timestamp") from None
    clock = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0) or clock.tzinfo is None:
        raise ProxyInputError("invalid_timestamp")
    if not clock - timedelta(days=30) <= stamp <= clock + timedelta(minutes=5):
        raise ProxyInputError("timestamp_window")
    attempt = event["attempts"][0] if event["attempts"] else {}
    connection = attempt.get("connection_id")
    if connection is not None and not re.fullmatch(r"c[0-9]{1,20}", connection):
        raise ProxyInputError("invalid_connection_id")
    for value in [event["duration_ms"], event["transfer_ms"], *[attempt.get(k) for k in TIMINGS[:-1]]]:
        if value is not None and (value > 86400000 or not math.isfinite(value)):
            raise ProxyInputError("timing_range")
    for name in ["request_bytes", "response_bytes", "backpressure_observations", "config_version"]:
        if event[name] is not None and event[name] > 9223372036854775807:
            raise ProxyInputError("counter_range")
    result = {
        **ids,
        "id": hashlib.sha256(
            (mapping.namespace_id + "/" + ids["instance_id"] + "/" + ids["event_id"]).encode()
        ).hexdigest(),
        "user_id": mapping.user_id,
        "namespace_id": mapping.namespace_id,
        "host_id": mapping.host_id,
        "scope": "tenant",
        "schema_version": event["schema_version"],
        "observed_at": stamp.isoformat(),
        "route_id": mapping.route_id,
        "upstream_id": mapping.upstream_id,
        "config_version": event["config_version"],
        "traceparent": trace,
        "method": event["method"],
        "protocol": event["protocol"],
        "http_status": event["status"],
        "duration_ms": event["duration_ms"],
        "request_bytes": event["request_bytes"],
        "response_bytes": event["response_bytes"],
        "outcome": event["outcome"],
        "reused": attempt.get("reused"),
        "backpressure_observations": event["backpressure_observations"],
        "connection_ref": hashlib.sha256(
            (mapping.namespace_id + "/" + ids["instance_id"] + "/" + connection).encode()
        ).hexdigest()
        if connection
        else None,
        "redacted_field_count": 1 if event["path"] is not None else 0,
    }
    for name in ["error_direction", "error_category", "error_phase", "reason"]:
        value = event[name]
        result[name] = value if value in SAFE_CODES else None
        result["redacted_field_count"] += int(value is not None and value not in SAFE_CODES)
    for name in TIMINGS:
        value = event["transfer_ms"] if name == "transfer_ms" else attempt.get(name)
        state = "observed" if value is not None else "unknown"
        not_applicable = (
            (name in {"dns_ms", "tcp_ms", "tls_ms", "connect_gate_ms"} and attempt.get("reused") is True)
            or (name in {"dns_ms", "tcp_ms"} and mapping.transport == "unix")
            or (name == "tls_ms" and mapping.transport in {"tcp", "unix"})
        )
        if not_applicable:
            if value is not None:
                raise ProxyInputError("contradictory_timing")
            state = "not_applicable"
        result[name] = value
        result[name.removesuffix("_ms") + "_state"] = state
    result["payload_hash"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    return result
