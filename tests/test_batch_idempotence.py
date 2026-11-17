from unittest.mock import patch

from safe_probe import probe


def test_scheduler_retries_keep_rows_but_next_occurrence_gets_new_ids():
    hop = dict(
        http_status=200,
        selected_ip="8.8.8.8",
        dns_ms=1,
        tcp_ms=1,
        tls_ms=1,
        post_tls_ttfb_ms=1,
        transfer_ms=1,
        total_ms=4,
    )
    # execution-id differs per attempt, but the deployed payload identity uses scheduled-time.
    with patch("safe_probe.request_hop", return_value=(hop, None)):
        first = [
            probe("oscarbahamonde.com", "connectivity-probes:2026-11-16T17:00:00Z", follow)["id"]
            for follow in (False, True)
        ]
        retry = [
            probe("oscarbahamonde.com", "connectivity-probes:2026-11-16T17:00:00Z", follow)["id"]
            for follow in (False, True)
        ]
        later = [
            probe("oscarbahamonde.com", "connectivity-probes:2026-11-16T17:05:00Z", follow)["id"]
            for follow in (False, True)
        ]
    assert first == retry
    assert set(first).isdisjoint(later) and first[0] != first[1]
