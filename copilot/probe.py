"""Low-impact HTTPS GET probe. No scan, redirects, proxy, response body or credentials."""

import ipaddress
import json
import socket
import subprocess
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit


def validate_target(url, allowed):
    if url not in allowed:
        raise ValueError("Target must exactly match an operator-approved URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Only HTTPS on port 443 without credentials, query or fragment")
    return parsed.hostname


def public_addresses(host):
    addresses = sorted({row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError("Private, reserved and mixed public/private DNS targets are forbidden")
    return addresses


def measure(url, allowed, vantage="local-unknown", run_id=None):
    host = validate_target(url, allowed)
    row = dict(
        id=run_id or str(uuid.uuid4()),
        target=url,
        observed_at=datetime.now(timezone.utc).isoformat(),
        source="synthetic_https",
        mode="live",
        vantage=vantage,
        status="incomplete",
        error=None,
        http_status=None,
        dns_ms=None,
        tcp_ms=None,
        tls_ms=None,
        post_tls_ttfb_ms=None,
        total_ms=None,
        end_to_end_ms=None,
        addresses=[],
        selected_ip=None,
    )
    try:
        start = time.perf_counter()
        addresses = public_addresses(host)
        row["dns_ms"] = round((time.perf_counter() - start) * 1000, 3)
        row["addresses"] = addresses
        ip = addresses[0]
        row["selected_ip"] = ip
        pinned = f"[{ip}]" if ":" in ip else ip
        # --disable prevents user curl config; --resolve pins validated DNS (anti-rebinding).
        # Certificate verification stays enabled; redirects are deliberately not followed.
        result = subprocess.run(
            [
                "curl",
                "--disable",
                "--silent",
                "--show-error",
                "--noproxy",
                "*",
                "--proto",
                "=https",
                "--resolve",
                f"{host}:443:{pinned}",
                "--max-time",
                "12",
                "--connect-timeout",
                "5",
                "--max-filesize",
                "1048576",
                "--output",
                "/dev/null",
                "--user-agent",
                "ConnectivityCopilot/0.1",
                "--write-out",
                "%{json}",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        elapsed_ms = (time.perf_counter() - start) * 1000
        if result.returncode:
            row["status"] = "error"
            row["error"] = f"curl_exit_{result.returncode}"
            return row
        timing = json.loads(result.stdout)
        row.update(
            http_status=int(timing["http_code"]),
            tcp_ms=round(float(timing["time_connect"]) * 1000, 3),
            tls_ms=round((timing["time_appconnect"] - timing["time_connect"]) * 1000, 3),
            post_tls_ttfb_ms=round((timing["time_starttransfer"] - timing["time_appconnect"]) * 1000, 3),
            # Legacy field: curl transfer only; --resolve excludes the prior DNS lookup.
            total_ms=round(timing["time_total"] * 1000, 3),
            # Wall clock from before DNS through curl completion, including process overhead.
            end_to_end_ms=round(elapsed_ms, 3),
            status="ok" if 200 <= int(timing["http_code"]) < 400 else "http_error",
        )
    except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
        row.update(status="error", error=type(exc).__name__)
    return row
