"""Bounded owner-only HTTPS measurements; DNS is revalidated and pinned per hop."""

import http.client
import ipaddress
import socket
import ssl
import time
import uuid
from datetime import datetime, timezone
from typing import cast
from urllib.parse import urljoin, urlsplit, urlunsplit

from copilot.http_deadline import DeadlineSocket, deadline_timeout

TARGETS = ("oscarbahamonde.com", "voz.oscarbahamonde.com")
MAX_BODY = 1_048_576
MAX_REDIRECTS = 5
REDIRECT_CODES = {301, 302, 303, 307, 308}


def public_ip(value):
    ip = ipaddress.ip_address(value)
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return public_ip(str(mapped))
    return ip.is_global and not any(
        (ip.is_multicast, ip.is_reserved, ip.is_loopback, ip.is_link_local, ip.is_unspecified)
    )


def authorized_url(url):
    if len(url) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise ValueError("Invalid URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in TARGETS
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or "\\" in url
    ):
        raise ValueError("Unauthorized redirect destination")
    return urlunsplit(("https", parsed.hostname, parsed.path or "/", "", ""))


def request_hop(url, deadline):
    """No proxy/second DNS lookup. Never persist response headers, cookies or body."""
    url = authorized_url(url)
    host = urlsplit(url).hostname
    start = time.perf_counter()
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not answers or any(not public_ip(answer[4][0]) for answer in answers):
        raise ValueError("Non-public DNS answer")
    resolved = time.perf_counter()
    answer = next((a for a in answers if a[0] == socket.AF_INET), answers[0])
    sock = socket.socket(answer[0], socket.SOCK_STREAM)
    secured = None
    response = None
    try:
        deadline_timeout(sock, deadline)
        sock.connect(answer[4])
        connected = time.perf_counter()
        deadline_timeout(sock, deadline)
        secured = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        tls_done = time.perf_counter()
        path = urlsplit(url).path or "/"
        deadline_timeout(secured, deadline)
        secured.sendall(
            (
                f"GET {path} HTTP/1.1\r\nHost: {host}\r\n"
                "User-Agent: ConnectivityCopilot/0.3 (+https://connectivity.oscarbahamonde.com)\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
        )
        response = http.client.HTTPResponse(cast(socket.socket, DeadlineSocket(secured, deadline)))
        response.begin()
        headers_done = time.perf_counter()
        location = response.getheader("Location")
        consumed = 0
        while True:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("Probe deadline exceeded")
            secured.settimeout(min(8, remaining))
            chunk = response.read(min(65_536, MAX_BODY + 1 - consumed))
            consumed += len(chunk)
            if consumed > MAX_BODY:
                raise ValueError("Response too large")
            if not chunk:
                break
        finished = time.perf_counter()
        return {
            "http_status": response.status,
            "selected_ip": answer[4][0],
            "dns_ms": (resolved - start) * 1000,
            "tcp_ms": (connected - resolved) * 1000,
            "tls_ms": (tls_done - connected) * 1000,
            "post_tls_ttfb_ms": (headers_done - tls_done) * 1000,
            "transfer_ms": (finished - headers_done) * 1000,
            "total_ms": (finished - resolved) * 1000,
        }, location
    finally:
        if response is not None:
            response.close()
        (secured or sock).close()


def probe(host, run_id, follow_redirects=False):
    if host not in TARGETS:
        raise ValueError("Target not authorized")
    kind = "follow_redirects" if follow_redirects else "first_hop"
    url = "https://" + host + "/"
    row = dict(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, run_id + host + kind)),
        observed_at=datetime.now(timezone.utc).isoformat(),
        target=url,
        vantage="us-east-1",
        source="aws_lambda_https",
        mode="live",
        status="incomplete",
        error=None,
        http_status=None,
        selected_ip=None,
        dns_ms=None,
        tcp_ms=None,
        tls_ms=None,
        post_tls_ttfb_ms=None,
        total_ms=None,
        end_to_end_ms=None,
        transfer_ms=None,
        measurement_kind=kind,
        final_url=None,
        redirect_count=0,
        schema_version=2,
    )
    start = time.perf_counter()
    seen = set()
    try:
        for hop in range(MAX_REDIRECTS + 1):
            url = authorized_url(url)
            if url in seen:
                raise ValueError("Redirect loop")
            seen.add(url)
            measured, location = request_hop(url, start + 30)
            # Phase fields are accumulated over every completed hop for follow mode.
            for key in ("dns_ms", "tcp_ms", "tls_ms", "post_tls_ttfb_ms", "transfer_ms", "total_ms"):
                row[key] = (row[key] or 0) + measured[key]
            row.update(
                http_status=measured["http_status"], selected_ip=measured["selected_ip"], final_url=url
            )
            redirect = measured["http_status"] in REDIRECT_CODES
            row["status"] = (
                "redirect"
                if 300 <= measured["http_status"] < 400
                else "ok"
                if 200 <= measured["http_status"] < 300
                else "http_error"
            )
            if not follow_redirects or not redirect:
                break
            if not isinstance(location, str) or hop == MAX_REDIRECTS:
                raise ValueError("Redirect missing location or exceeds limit")
            # Validate before starting another connection; request_hop revalidates DNS.
            url = authorized_url(urljoin(url, location))
            row["redirect_count"] += 1
        row["end_to_end_ms"] = (time.perf_counter() - start) * 1000
    except (OSError, ValueError, UnicodeError, http.client.HTTPException) as exc:
        row.update(status="error", error=type(exc).__name__)
    return row
