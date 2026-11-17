"""Bounded DNS and IP-pinned requests; no ambient proxy, redirect or TLS bypass."""

import hashlib
import http.client
import ipaddress
import socket
import ssl
import time
from typing import Any, cast
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import dns.resolver

from .http_deadline import DeadlineSocket, deadline_timeout

BLOCKED_DOMAINS = {
    "localhost",
    "metadata.google.internal",
    "connectivity.oscarbahamonde.com",
    "vlmj7ea8uh.execute-api.us-east-1.amazonaws.com",
    "connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com",
    "connectivity-copilot-414135856271-us-east-1.s3.amazonaws.com",
}
REDIRECTS = {301, 302, 303, 307, 308}


def public_address(value):
    ip = ipaddress.ip_address(value)
    if ip.version == 6:
        if ip.ipv4_mapped:
            return public_address(str(ip.ipv4_mapped))
        if ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not any(
        (ip.is_multicast, ip.is_reserved, ip.is_unspecified, ip.is_loopback, ip.is_link_local)
    )


def normalize_url(value):
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or "\\" in value
        or any(ord(c) < 33 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Only HTTP(S), no credentials, query strings or fragments")
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if host in BLOCKED_DOMAINS or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Platform or internal host blocked")
    try:
        if not public_address(host):
            raise ValueError("Non-public address")
    except ValueError:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if (
                "." not in host
                or len(host) > 253
                or any(not part or len(part) > 63 for part in host.split("."))
            ):
                raise ValueError("Invalid public hostname") from None
        else:
            raise
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port != (443 if parsed.scheme == "https" else 80):
        raise ValueError("Only default ports 80 and 443")
    authority = "[" + host + "]" if ":" in host else host
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    return urlunsplit((parsed.scheme, authority, path, "", ""))


def addresses(host, port):
    try:
        ip = ipaddress.ip_address(host)
        results = [str(ip)]
    except ValueError:
        resolver = dns.resolver.Resolver()
        resolver.timeout = 1
        resolver.lifetime = 2
        results = []
        for record in ["A", "AAAA"]:
            try:
                results.extend(str(answer) for answer in resolver.resolve(host, record, lifetime=2))
            except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
                continue
    if not results or any(not public_address(ip) for ip in results):
        raise ValueError("DNS returned non-public or no addresses")
    # The connection receives this sockaddr; no second DNS lookup occurs.
    return [
        (socket.AF_INET6 if ":" in ip else socket.AF_INET, (ip, port, 0, 0) if ":" in ip else (ip, port))
        for ip in results
    ]


def request(url, allowed_hosts, deadline, expected_token=None):
    url = normalize_url(url)
    parsed = urlsplit(url)
    if parsed.hostname not in allowed_hosts:
        raise ValueError("Redirect host is not authorized")
    start = time.perf_counter()
    answers = addresses(parsed.hostname, 443 if parsed.scheme == "https" else 80)
    resolved = time.perf_counter()
    family, addr = next((a for a in answers if a[0] == socket.AF_INET), answers[0])
    connection = socket.socket(family, socket.SOCK_STREAM)
    secured = None
    response = None
    try:
        deadline_timeout(connection, deadline)
        connection.connect(addr)
        connected = time.perf_counter()
        if parsed.scheme == "https":
            deadline_timeout(connection, deadline)
            secured = ssl.create_default_context().wrap_socket(connection, server_hostname=parsed.hostname)
        stream = secured or connection
        tls_done = time.perf_counter()
        deadline_timeout(stream, deadline)
        stream.sendall(
            (
                f"GET {parsed.path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
                "User-Agent: ConnectivityCopilot/0.4 (+https://connectivity.oscarbahamonde.com)\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
        )
        response = http.client.HTTPResponse(cast(socket.socket, DeadlineSocket(stream, deadline)))
        response.begin()
        headers = time.perf_counter()
        limit = 256 if expected_token is not None else 1_048_576
        count = 0
        digest = hashlib.sha256()
        while True:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("Total deadline")
            stream.settimeout(min(5, remaining))
            chunk = response.read(min(65_536, limit + 1 - count))
            count += len(chunk)
            if count > limit:
                raise ValueError("Response size limit")
            digest.update(chunk)
            if not chunk:
                break
        end = time.perf_counter()
        return {
            "http_status": response.status,
            "location": response.getheader("Location"),
            "selected_ip": addr[0],
            "dns_ms": (resolved - start) * 1000,
            "tcp_ms": (connected - resolved) * 1000,
            "tls_ms": (tls_done - connected) * 1000 if secured else None,
            "post_tls_ttfb_ms": (headers - tls_done) * 1000,
            "transfer_ms": (end - headers) * 1000,
            "total_ms": (end - resolved) * 1000,
            "end_to_end_ms": (end - start) * 1000,
            "token_match": expected_token is not None
            and response.status == 200
            and digest.digest() == hashlib.sha256(expected_token.encode()).digest(),
        }
    finally:
        if response is not None:
            response.close()
        (secured or connection).close()


def observe(url, allowed_hosts, follow=False):
    url = normalize_url(url)
    start = time.perf_counter()
    seen = set()
    result: dict[str, Any] = {
        "status": "incomplete",
        "http_status": None,
        "error": None,
        "final_url": None,
        "selected_ip": None,
        "dns_ms": None,
        "tcp_ms": None,
        "tls_ms": None,
        "post_tls_ttfb_ms": None,
        "transfer_ms": None,
        "total_ms": None,
        "end_to_end_ms": None,
        "redirect_count": 0,
    }
    try:
        for hop in range(6):
            if url in seen:
                raise ValueError("Redirect loop")
            seen.add(url)
            measured = request(url, allowed_hosts, start + 25)
            for key in ["dns_ms", "tcp_ms", "tls_ms", "post_tls_ttfb_ms", "transfer_ms", "total_ms"]:
                if measured[key] is not None:
                    result[key] = (result[key] or 0) + measured[key]
            result.update(
                http_status=measured["http_status"], selected_ip=measured["selected_ip"], final_url=url
            )
            code = measured["http_status"]
            result["status"] = (
                "redirect" if 300 <= code < 400 else "ok" if 200 <= code < 300 else "http_error"
            )
            if not follow or code not in REDIRECTS:
                break
            if hop == 5 or not isinstance(measured["location"], str):
                raise ValueError("Redirect limit/location")
            target = normalize_url(urljoin(url, measured["location"]))
            if urlsplit(url).scheme == "https" and urlsplit(target).scheme != "https":
                raise ValueError("TLS downgrade")
            url = target
            result["redirect_count"] += 1
        result["end_to_end_ms"] = (time.perf_counter() - start) * 1000
    except (OSError, ValueError, dns.exception.DNSException, http.client.HTTPException) as exc:
        result.update(status="error", error=type(exc).__name__)
    return result
