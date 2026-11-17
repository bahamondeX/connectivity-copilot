"""Transport-neutral ingress contract; no AWS resources or endpoints are created.

The durable sink is deliberately injected. Admission atomically reserves quota
before object writes; a final transaction commits the receipt and outbox.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol

from .proxy_events import NamespaceMapping, ProxyInputError, normalized_event, parse_batch


class BatchConflict(Exception):
    """A batch/event identifier was reused with different canonical content."""


class IngressQuotaExceeded(Exception):
    """A server-controlled byte or batch quota was reached."""


@dataclass(frozen=True)
class IngressGrant:
    mapping: NamespaceMapping
    token_id: str
    token_hash: str


@dataclass(frozen=True)
class PreparedBatch:
    batch_id: str
    mapping: NamespaceMapping
    rows: tuple
    errors: tuple
    accepted_count: int
    compatibility: bool
    digest: str
    grant: IngressGrant | None = None


@dataclass(frozen=True)
class DurableReceipt:
    batch_id: str
    digest: str


class DurableSink(Protocol):
    def persist(self, batch: PreparedBatch) -> DurableReceipt:
        """Persist sanitized rows and durable work; raise on failure or conflict.

        Key receipts by authenticated user + namespace + batch UUID, not UUID
        alone. An identical retry returns the original receipt without spending
        quota twice. Check active user/host/namespace/token and global pause in
        the same write decision; a preflight authentication check is insufficient.
        Never issue a receipt for an SQS-only write or an uncommitted S3 upload.
        """
        ...


def prepare_batch(body, content_type, mapping, encoding="identity", batch_id=None, now=None, grant=None):
    if grant is not None and grant.mapping != mapping:
        raise PermissionError("invalid_grant")
    parsed = parse_batch(body, content_type, encoding, batch_id)
    errors = {error["line"]: error for error in parsed.errors}
    rows: dict[str, dict[str, Any]] = {}
    accepted = 0
    for index, event in enumerate(parsed.events):
        if index in errors:
            continue
        try:
            row = normalized_event(event, mapping, now)
        except ProxyInputError as exc:
            errors[index] = {"line": index, "code": str(exc)}
            continue
        previous = rows.get(row["id"])
        if previous and previous["payload_hash"] != row["payload_hash"]:
            raise BatchConflict("event_conflict")
        rows[row["id"]] = row
        accepted += 1
    rejected = tuple(errors[index] for index in sorted(errors))
    # Cauce has no partial ACK. Do not persist the valid subset of a bad proposal.
    if parsed.compatibility and rejected:
        raise ProxyInputError("invalid_proposal_event")
    canonical_rows = tuple(rows[key] for key in sorted(rows))
    content = {
        "user_id": mapping.user_id,
        "namespace_id": mapping.namespace_id,
        "host_id": mapping.host_id,
        "compatibility": parsed.compatibility,
        "rows": canonical_rows,
        "accepted_count": accepted,
        "errors": rejected,
    }
    digest = hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    return PreparedBatch(
        parsed.batch_id, mapping, canonical_rows, rejected, accepted, parsed.compatibility, digest, grant
    )


def accept_batch(batch, sink: DurableSink):
    """Return an ACK only after a matching durable receipt; no exception logging."""
    receipt = sink.persist(batch)
    if receipt.batch_id != batch.batch_id or receipt.digest != batch.digest:
        raise RuntimeError("invalid_durable_receipt")
    if batch.compatibility:
        # Rust collector uses deny_unknown_fields: do not add metadata here.
        return 200, {"batch_id": batch.batch_id, "accepted_count": batch.accepted_count}
    return (207 if batch.errors else 202), {
        "batch_id": batch.batch_id,
        "accepted_count": batch.accepted_count,
        "unique_event_count": len(batch.rows),
        "errors": list(batch.errors),
        "status": "durably_queued",
    }
