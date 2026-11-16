"""Bound model evidence without cutting JSON or losing query provenance."""
import json
from collections import defaultdict, deque
from statistics import median
from http_semantics import is_failure, is_redirect

FIELDS = ("id", "observed_at", "target", "vantage", "source", "mode", "status",
          "error", "http_status", "dns_ms", "tcp_ms", "tls_ms",
          "post_tls_ttfb_ms", "total_ms", "end_to_end_ms")


def bounded_evidence(evidence, max_chars=24000, max_items=60):
    rows = evidence.get("items", [])
    groups = defaultdict(deque)
    for row in rows:
        groups[(row.get("target"), row.get("vantage"), row.get("mode"))].append(row)
    summary = []
    for (target, vantage, mode), group in groups.items():
        durations = [r["end_to_end_ms"] for r in group if r.get("end_to_end_ms") is not None]
        summary.append({"target": target, "vantage": vantage, "mode": mode,
                        "returned_samples": len(group),
                        "failed": sum(is_failure(r) for r in group),
                        "redirect_responses": sum(is_redirect(r) for r in group),
                        "median_end_to_end_ms": median(durations) if durations else None,
                        "oldest": min(r["observed_at"] for r in group),
                        "latest": max(r["observed_at"] for r in group)})
    selected = []
    while any(groups.values()) and len(selected) < max_items:
        for group in groups.values():
            if group and len(selected) < max_items:
                row = group.popleft()
                selected.append({k: row[k] for k in FIELDS if k in row})
    result = {k: evidence[k] for k in ("query_id", "generated_at", "window_hours",
              "limit", "truncated_possible", "statistics") if k in evidence}
    result.update(returned_item_count=len(rows), summary_of_returned_rows=summary,
                  scope="Only rows returned by the bounded Athena query; not all traffic or users.")
    result["items"] = selected
    while True:
        result.update(model_item_count=len(selected), omitted_item_count=len(rows)-len(selected))
        if len(json.dumps(result, default=str, ensure_ascii=False)) <= max_chars:
            return result
        if not selected:
            raise ValueError("Evidence provenance exceeds the model budget")
        selected.pop()
