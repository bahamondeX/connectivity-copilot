"""Closed EMF builders and explicit emitters; no SDK calls or import side effects.

Never accept report/evidence/request objects or arbitrary dimensions/properties.
Only the runtime decision boundary emits; pure verifiers and imports do not.
"""

import json
import math
import time

NAMESPACE = "ConnectivityCopilot"


def _event(component, metrics, timestamp_ms):
    stamp = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    if type(stamp) is not int or not 0 <= stamp <= 253402300799999:
        raise ValueError("Invalid metric timestamp")
    return {
        "_aws": {
            "Timestamp": stamp,
            "CloudWatchMetrics": [
                {
                    "Namespace": NAMESPACE,
                    "Dimensions": [["Component"]],
                    "Metrics": [
                        {"Name": name, "Unit": unit, "StorageResolution": 60} for name, unit, _ in metrics
                    ],
                }
            ],
        },
        "Component": component,
        **{name: value for name, _, value in metrics},
    }


def report_verification_event(accepted, *, timestamp_ms=None):
    if type(accepted) is not bool:
        raise ValueError("Report metric requires a verifier decision")
    return _event(
        "ReportVerifier",
        [
            ("RejectedModelReports", "Count", 0 if accepted else 1),
            ("VerifiedReports", "Count", 1 if accepted else 0),
        ],
        timestamp_ms,
    )


def baseline_event(unavailable, *, query_latency_ms=None, scan_bytes=None, timestamp_ms=None):
    if type(unavailable) is not bool:
        raise ValueError("Baseline metric requires an availability decision")
    metrics = [("BaselineUnavailable", "Count", int(unavailable))]
    if query_latency_ms is not None:
        if (
            type(query_latency_ms) not in (int, float)
            or not math.isfinite(query_latency_ms)
            or not 0 <= query_latency_ms <= 86400000
        ):
            raise ValueError("Invalid query duration metric")
        metrics.append(("BaselineQueryLatencyMs", "Milliseconds", query_latency_ms))
    if scan_bytes is not None:
        if type(scan_bytes) is not int or not 0 <= scan_bytes <= 2**63 - 1:
            raise ValueError("Invalid scan byte metric")
        metrics.append(("BaselineQueryScanBytes", "Bytes", scan_bytes))
    return _event("BaselineAnalysis", metrics, timestamp_ms)


def emit_report_verification(accepted):
    print(json.dumps(report_verification_event(accepted), separators=(",", ":"), allow_nan=False))


def emit_baseline(unavailable, *, query_latency_ms=None, scan_bytes=None):
    print(
        json.dumps(
            baseline_event(unavailable, query_latency_ms=query_latency_ms, scan_bytes=scan_bytes),
            separators=(",", ":"),
            allow_nan=False,
        )
    )
