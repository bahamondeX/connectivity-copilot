"""Bound model evidence without cutting JSON or losing query provenance."""

import json
from collections import defaultdict, deque
from statistics import median
from typing import Any

from http_semantics import is_failure, is_redirect

FIELDS = (
    "id",
    "observed_at",
    "target",
    "vantage",
    "source",
    "mode",
    "status",
    "error",
    "http_status",
    "dns_ms",
    "tcp_ms",
    "tls_ms",
    "post_tls_ttfb_ms",
    "total_ms",
    "end_to_end_ms",
    "measurement_kind",
    "transfer_ms",
    "final_url",
    "redirect_count",
)


def bounded_evidence(evidence, max_chars=24000, max_items=60):
    if "facts" in evidence:
        result = {
            k: evidence[k]
            for k in (
                "query_id",
                "generated_at",
                "window_hours",
                "window_start",
                "window_end",
                "truncated_possible",
                "statistics",
                "facts",
            )
        }
        result["facts"] = [
            {
                **f,
                "evidence_ids": f.get("evidence_ids", [])[:10],
                "evidence_id_count": f.get("evidence_id_count", len(f.get("evidence_ids", []))),
            }
            for f in evidence["facts"]
        ]
        result.update(
            items=[],
            sample_count=sum(f["samples"] for f in evidence["facts"]),
            scope="All measured rows in the closed Athena window; synthetic observations only.",
        )
        for row in evidence.get("items", [])[:max_items]:
            result["items"].append({k: row[k] for k in FIELDS if k in row})
        while len(json.dumps(result, default=str, ensure_ascii=False)) > max_chars:
            if not result["items"]:
                raise ValueError("Evidence facts exceed model budget")
            result["items"].pop()
        result["model_item_count"] = len(result["items"])
        result["omitted_item_count"] = result["sample_count"] - len(result["items"])
        return result
    rows = evidence.get("items", [])
    groups: dict[tuple, deque] = defaultdict(deque)
    for row in rows:
        groups[(row.get("target"), row.get("vantage"), row.get("mode"))].append(row)
    summary = []
    for (target, vantage, mode), group in groups.items():
        durations = [r["end_to_end_ms"] for r in group if r.get("end_to_end_ms") is not None]
        summary.append(
            {
                "target": target,
                "vantage": vantage,
                "mode": mode,
                "returned_samples": len(group),
                "failed": sum(is_failure(r) for r in group),
                "redirect_responses": sum(is_redirect(r) for r in group),
                "median_end_to_end_ms": median(durations) if durations else None,
                "oldest": min(r["observed_at"] for r in group),
                "latest": max(r["observed_at"] for r in group),
            }
        )
    selected: list[dict[str, Any]] = []
    while any(groups.values()) and len(selected) < max_items:
        for group in groups.values():
            if group and len(selected) < max_items:
                row = group.popleft()
                selected.append({k: row[k] for k in FIELDS if k in row})
    result = {
        k: evidence[k]
        for k in ("query_id", "generated_at", "window_hours", "limit", "truncated_possible", "statistics")
        if k in evidence
    }
    result.update(
        returned_item_count=len(rows),
        summary_of_returned_rows=summary,
        scope="Only rows returned by the bounded Athena query; not all traffic or users.",
    )
    result["items"] = selected
    while True:
        result.update(model_item_count=len(selected), omitted_item_count=len(rows) - len(selected))
        if len(json.dumps(result, default=str, ensure_ascii=False)) <= max_chars:
            return result
        if not selected:
            raise ValueError("Evidence provenance exceeds the model budget")
        selected.pop()
