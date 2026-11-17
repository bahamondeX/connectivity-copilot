"""Bound model context without cutting JSON or concealing coverage."""

import json
from collections import defaultdict
from statistics import median

FIELDS = (
    "id",
    "observed_at",
    "target",
    "vantage",
    "mode",
    "status",
    "http_status",
    "dns_ms",
    "total_ms",
    "end_to_end_ms",
)


def prepare_evidence(evidence, max_chars=45000):
    rows = evidence["items"]
    groups = defaultdict(list)
    for row in rows:
        groups[(row.get("target"), row.get("vantage"), row.get("mode"))].append(row)
    aggregates = []
    for (target, vantage, mode), observations in sorted(groups.items(), key=lambda pair: str(pair[0])):
        values = [
            r["end_to_end_ms"] for r in observations if isinstance(r.get("end_to_end_ms"), (int, float))
        ]
        times = [r["observed_at"] for r in observations if r.get("observed_at")]
        aggregates.append(
            dict(
                target=target,
                vantage=vantage,
                mode=mode,
                samples=len(observations),
                failed=sum(r.get("status") != "ok" for r in observations),
                end_to_end_samples=len(values),
                median_end_to_end_ms=median(values) if values else None,
                first=min(times) if times else None,
                latest=max(times) if times else None,
            )
        )
    bounded = {
        key: evidence.get(key)
        for key in ("query_id", "generated_at", "window_hours", "limit", "truncated_possible")
    }
    bounded.update(
        coverage=dict(
            received_rows=len(rows),
            included_detail_rows=0,
            omitted_detail_rows=len(rows),
            summary_scope="all rows returned by the bounded query, not the entire requested window",
            selection="newest observations first; complete records only",
        ),
        aggregates=aggregates,
        items=[],
    )

    def encode():
        return json.dumps(bounded, ensure_ascii=True, allow_nan=False, separators=(",", ":"))

    if len(encode()) > max_chars:
        raise ValueError("Evidence metadata exceeds model context budget")
    # Query output is newest first, but sort explicitly for other callers.
    for row in sorted(rows, key=lambda r: r.get("observed_at") or "", reverse=True):
        bounded["items"].append({k: row.get(k) for k in FIELDS})
        bounded["coverage"]["included_detail_rows"] += 1
        bounded["coverage"]["omitted_detail_rows"] -= 1
        if len(encode()) > max_chars:
            bounded["items"].pop()
            bounded["coverage"]["included_detail_rows"] -= 1
            bounded["coverage"]["omitted_detail_rows"] += 1
            break
    return bounded


def serialize_evidence(evidence, max_chars=45000):
    return json.dumps(
        prepare_evidence(evidence, max_chars), ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
