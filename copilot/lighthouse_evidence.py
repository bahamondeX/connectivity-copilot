"""Parse bounded Lighthouse JSON, without launching Chrome or navigating URLs."""

import json
import math
from urllib.parse import urlsplit

from .identity import Principal, subject
from .tenant_queries import identifier
from .tenant_search import instant

MAX_BYTES = 2_000_000
METRICS = {
    "first-contentful-paint": "ms",
    "largest-contentful-paint": "ms",
    "total-blocking-time": "ms",
    "cumulative-layout-shift": "unitless",
    "speed-index": "ms",
}
CATEGORIES = {"performance", "accessibility", "best-practices", "seo"}


def parse_lighthouse_json(payload: bytes, *, principal: Principal, verified_host: dict):
    if verified_host.get("user_id") != subject(principal.user_id) or verified_host.get("deleted"):
        raise PermissionError("Host ownership mismatch")
    identifier(verified_host.get("host_id"))
    if verified_host.get("verification", {}).get("status") != "verified":
        raise PermissionError("Verified host required")
    if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
        raise ValueError("Lighthouse JSON exceeds limit")
    try:
        report = json.loads(payload)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid Lighthouse JSON") from exc
    if not isinstance(report, dict) or report.get("runtimeError"):
        raise ValueError("Lighthouse run incomplete")
    hostname = urlsplit(verified_host.get("url", "")).hostname
    if not hostname:
        raise ValueError("Host record missing hostname")
    for field in ("requestedUrl", "finalDisplayedUrl", "finalUrl"):
        value = report.get(field)
        if value is None and field != "requestedUrl":
            continue
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError("Missing or invalid run URL")
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or url.hostname != hostname
            or url.username
            or url.password
            or url.port not in (None, 443)
        ):
            raise PermissionError("Run escaped verified HTTPS host")
    if not report.get("finalDisplayedUrl") and not report.get("finalUrl"):
        raise ValueError("Final URL evidence required")
    fetched = instant(report.get("fetchTime")).isoformat()
    version = report.get("lighthouseVersion")
    if not isinstance(version, str) or not 1 <= len(version) <= 40:
        raise ValueError("Missing Lighthouse version")
    categories = report.get("categories", {})
    audits = report.get("audits", {})
    if not isinstance(categories, dict) or not isinstance(audits, dict):
        raise ValueError("Invalid Lighthouse results")

    def number(value, low=0, high=86_400_000):
        if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError("Invalid numeric result")
        return value

    scores, metrics = {}, {}
    for name in sorted(CATEGORIES):
        entry = categories.get(name)
        if entry is not None:
            if not isinstance(entry, dict):
                raise ValueError("Invalid category")
            score = entry.get("score")
            scores[name] = None if score is None else number(score, high=1)
    for name, unit in METRICS.items():
        entry = audits.get(name)
        if entry is not None:
            if not isinstance(entry, dict) or entry.get("numericUnit") != unit:
                raise ValueError("Metric unit mismatch")
            metrics[name] = {"value": number(entry.get("numericValue")), "unit": unit}
    if not scores or not metrics:
        raise ValueError("No supported lab evidence")
    # Discard URL paths/query, HTML snippets, screenshots, diagnostics and prose:
    # these can contain tokens/PII or prompt instructions supplied by a web page.
    return {
        "source": "lighthouse_json",
        "kind": "lighthouse_lab",
        "host_id": verified_host["host_id"],
        "observed_at": fetched,
        "lighthouse_version": version,
        "categories": scores,
        "metrics": metrics,
        "provenance": "imported_json_unattested",
        "scope": "synthetic lab; not probe DNS/total or Cauce timings",
    }


class LighthouseExecutionDisabled:
    """Fail closed until isolated browser egress/redirect/subresource controls exist."""

    def run(self, principal, host_id):
        raise PermissionError("Lighthouse execution disabled: controlled egress runner not deployed")
