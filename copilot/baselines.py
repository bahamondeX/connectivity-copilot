"""Bounded deterministic comparisons; no inferred causality or significance claim.

Call only with authenticated, authorized host/namespace rows from a complete
bounded query. Historical and current windows are half open and never overlap.
"""

import math
from datetime import datetime, timedelta
from statistics import median

from .identity import subject
from .tenant_queries import identifier

PROBE_DIMENSIONS = ("user_id", "host_id", "target", "vantage", "mode", "measurement_kind")
CAUCE_DIMENSIONS = ("user_id", "namespace_id", "host_id", "route_id", "protocol", "upstream_id")
PROBE_METRICS = ("total_ms", "end_to_end_ms")
CAUCE_METRICS = ("duration_ms", "headers_ms")
MIN_HISTORY_SAMPLES = 20
MIN_HISTORY_SPAN_SECONDS = 24 * 3600
MIN_CURRENT_SAMPLES = 5
MAX_CURRENT_AGE_SECONDS = 900
MAX_ROWS = 10000


def utc(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return parsed


def percentile(values, fraction):
    """Exact linear interpolation (Hyndman/Fan type 7), not approximate Athena p95."""
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def summary(rows, metric, source):
    values = []
    measured_stamps = []
    for row in rows:
        value = row.get(metric)
        # Cauce phase timers are usable only if actually observed.
        if source == "cauce" and metric == "headers_ms" and row.get("headers_state") != "observed":
            if value is not None:
                raise ValueError("Unobserved Cauce timing has a value")
            continue
        if value is not None:
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 86400000:
                raise ValueError("Invalid timing")
            values.append(value)
            measured_stamps.append(row["observed_at"])
    center = median(values) if values else None
    return {
        "rows": len(rows),
        "samples": len(values),
        "missing_samples": len(rows) - len(values),
        "coverage_fraction": len(values) / len(rows) if rows else None,
        "median_ms": center,
        "p95_ms": percentile(values, 0.95),
        "mad_ms": median([abs(value - center) for value in values]) if values else None,
        "first_observed_at": min(measured_stamps, default=None),
        "last_observed_at": max(measured_stamps, default=None),
    }


def baseline_snapshot(
    principal,
    historical_rows,
    current_rows,
    *,
    window_start,
    split_at,
    window_end,
    source="probe",
    expected_interval_seconds=None,
):
    """Pure integration helper: reject contamination, duplicates, truncation and bad clocks.

    Coverage measures observed rows with a metric. Scheduled coverage is emitted
    only when a trusted server cadence is supplied for probe measurements.
    """
    user = subject(principal.user_id)
    if source not in {"probe", "cauce"}:
        raise ValueError("Unknown measurement source")
    start, split, end = map(utc, (window_start, split_at, window_end))
    if not start < split < end or end - start > timedelta(days=7):
        raise ValueError("Window must be ordered and at most seven days")
    if expected_interval_seconds is not None and (
        source != "probe" or type(expected_interval_seconds) is not int or expected_interval_seconds < 60
    ):
        raise ValueError("Invalid scheduled cadence")
    dimensions = PROBE_DIMENSIONS if source == "probe" else CAUCE_DIMENSIONS
    metrics = PROBE_METRICS if source == "probe" else CAUCE_METRICS
    groups: dict[tuple, tuple[list, list]] = {}
    seen = set()
    for index, (rows, lower, upper) in enumerate(
        ((historical_rows, start, split), (current_rows, split, end))
    ):
        if len(rows) > MAX_ROWS:
            raise ValueError("Incomplete bounded window")
        for original in rows:
            row = dict(original)
            if row.get("user_id") != user or row.get("scope") != "tenant":
                raise PermissionError("Tenant boundary failed")
            identifier(row["host_id"])
            if source == "cauce":
                identifier(row["namespace_id"])
            elif row.get("measurement_kind") not in {"first_hop", "follow_redirects"}:
                raise ValueError("Explicit measurement kind required")
            if any(
                not isinstance(row.get(key), str) or not 1 <= len(row[key]) <= 256
                for key in dimensions
                if key != "upstream_id"
            ):
                raise ValueError("Invalid measurement dimensions")
            if (
                source == "cauce"
                and row.get("upstream_id") is not None
                and (not isinstance(row["upstream_id"], str) or len(row["upstream_id"]) > 256)
            ):
                raise ValueError("Invalid upstream dimension")
            stamp = utc(row["observed_at"])
            if not lower <= stamp < upper:
                raise ValueError("Row outside requested window")
            row["observed_at"] = stamp.isoformat()
            identity = (user, row.get("namespace_id"), row.get("id"))
            if not isinstance(row.get("id"), str) or not row["id"] or identity in seen:
                raise ValueError("Missing or duplicated evidence identity")
            seen.add(identity)
            key = tuple(row.get(key) for key in dimensions)
            groups.setdefault(key, ([], []))[index].append(row)
    result = []
    for key, (history, current) in sorted(groups.items(), key=lambda item: repr(item[0])):
        metric_results = {}
        for metric in metrics:
            previous, recent = summary(history, metric, source), summary(current, metric, source)
            valid_history = [row for row in history if row.get(metric) is not None]
            span = (
                (
                    max(utc(row["observed_at"]) for row in valid_history)
                    - min(utc(row["observed_at"]) for row in valid_history)
                ).total_seconds()
                if valid_history
                else 0
            )
            ready = previous["samples"] >= MIN_HISTORY_SAMPLES and span >= MIN_HISTORY_SPAN_SECONDS
            enough_current = recent["samples"] >= MIN_CURRENT_SAMPLES
            latest_age = (
                (end - utc(recent["last_observed_at"])).total_seconds()
                if recent["last_observed_at"] is not None
                else None
            )
            fresh = latest_age is not None and latest_age <= MAX_CURRENT_AGE_SECONDS
            # No arbitrary epsilon when dispersion is zero: a flat baseline is
            # explicitly unscorable, rather than assigning an infinite z-score.
            scale = previous["mad_ms"] * 1.4826 if ready else None
            scorable = ready and enough_current and fresh and scale is not None and scale > 0
            score = (recent["median_ms"] - previous["median_ms"]) / scale if scorable else None
            status = (
                "insufficient_history"
                if not ready
                else "insufficient_current"
                if not enough_current
                else "stale_current"
                if not fresh
                else "zero_dispersion"
                if not scorable
                else "elevated"
                if score is not None and score > 3.5
                else "within_threshold"
            )
            metric_results[metric] = {
                "historical": previous,
                "current": recent,
                "historical_span_seconds": span,
                "current_latest_age_seconds": latest_age,
                "baseline_status": "ready" if ready else "insufficient_history",
                "anomaly_status": status,
                "robust_median_shift": score,
                "confidence": "descriptive_only_no_probability",
                "threshold": 3.5,
            }
        item = {"dimensions": dict(zip(dimensions, key, strict=True)), "metrics": metric_results}
        if source == "probe":
            # Response rate is explicitly first-hop-aware, never final destination availability.
            item["response_summary"] = {
                "current_samples": len(current),
                "http_response_samples": sum(
                    type(row.get("http_status")) is int and 200 <= row["http_status"] <= 399
                    for row in current
                ),
                "redirect_samples": sum(
                    type(row.get("http_status")) is int and 300 <= row["http_status"] <= 399
                    for row in current
                ),
                "scheduled_expected_samples": (
                    math.ceil((end - split).total_seconds() / expected_interval_seconds)
                    if expected_interval_seconds
                    else None
                ),
            }
        result.append(item)
    return {
        "schema_version": "baseline-1",
        "user_id": user,
        "source": source,
        "window_start": start.isoformat(),
        "split_at": split.isoformat(),
        "window_end": end.isoformat(),
        "policy": {
            "min_history_samples": MIN_HISTORY_SAMPLES,
            "min_history_span_seconds": MIN_HISTORY_SPAN_SECONDS,
            "min_current_samples": MIN_CURRENT_SAMPLES,
            "max_current_age_seconds": MAX_CURRENT_AGE_SECONDS,
            "max_window_days": 7,
        },
        "groups": result,
        "limitations": [
            "Descriptive median shift heuristic; no calibrated significance or root-cause inference.",
            "A bounded seven-day window does not establish weekly seasonality or population coverage.",
            "HTTP responses and redirects do not prove destination or business availability.",
            "Probe transfer time excludes separate DNS; end-to-end includes DNS and process overhead.",
            "Cauce client-reported duration/headers differ from probe and application-only timings; request coverage unknown.",
        ],
    }
