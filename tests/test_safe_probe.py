from unittest.mock import Mock, patch

import pytest
from safe_probe import authorized_url, probe, public_ip, request_hop


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "224.0.0.1",
        "0.0.0.0",
        "192.0.2.1",
        "::1",
        "::",
        "fe80::1",
        "ff02::1",
        "fc00::1",
        "::ffff:127.0.0.1",
    ],
)
def test_nonpublic_addresses_rejected(ip):
    assert not public_ip(ip)


@pytest.mark.parametrize(
    "url",
    [
        "http://oscarbahamonde.com/",
        "https://evil.example/",
        "https://oscarbahamonde.com:444/",
        "https://u:p@oscarbahamonde.com/",
        "https://oscarbahamonde.com/?token=secret",
        "https://oscarbahamonde.com/\r\nX:bad",
    ],
)
def test_redirect_destination_policy(url):
    with pytest.raises(ValueError):
        authorized_url(url)


def hop(code=200):
    return dict(
        http_status=code,
        selected_ip="8.8.8.8",
        dns_ms=1,
        tcp_ms=2,
        tls_ms=3,
        post_tls_ttfb_ms=4,
        transfer_ms=5,
        total_ms=14,
    )


def test_first_hop_redirect_never_claims_verified_destination():
    with patch("safe_probe.request_hop", return_value=(hop(302), "/es")) as request:
        row = probe("oscarbahamonde.com", "run")
    assert row["status"] == "redirect"
    assert row["measurement_kind"] == "first_hop"
    assert request.call_count == 1


def test_follow_redirect_measurement_accumulates_phases_and_final_destination():
    with patch("safe_probe.request_hop", side_effect=[(hop(302), "/es"), (hop(), None)]) as request:
        row = probe("oscarbahamonde.com", "run", True)
    assert row["status"] == "ok" and row["redirect_count"] == 1
    assert row["final_url"] == "https://oscarbahamonde.com/es"
    assert row["total_ms"] == 28 and row["transfer_ms"] == 10
    assert request.call_count == 2


def test_redirect_to_unauthorized_host_never_connects():
    with patch("safe_probe.request_hop", return_value=(hop(302), "https://169.254.169.254/")) as request:
        row = probe("oscarbahamonde.com", "run", True)
    assert row["status"] == "error" and request.call_count == 1


def test_redirect_limit():
    with patch("safe_probe.request_hop", side_effect=[(hop(302), f"/{i}") for i in range(6)]) as request:
        row = probe("oscarbahamonde.com", "run", True)
    assert row["status"] == "error" and request.call_count == 6
    assert row["redirect_count"] == 5


def test_redirect_loop():
    with patch("safe_probe.request_hop", return_value=(hop(302), "/")) as request:
        row = probe("oscarbahamonde.com", "run", True)
    assert row["status"] == "error" and request.call_count == 1


def test_rebinding_between_hops_rejected_before_second_socket():
    answers = [[(2, 1, 6, "", ("8.8.8.8", 443))], [(2, 1, 6, "", ("127.0.0.1", 443))]]
    sock = Mock()
    secured = Mock()
    response = Mock(status=302)
    response.getheader.return_value = "/es"
    response.read.return_value = b""
    with (
        patch("safe_probe.socket.getaddrinfo", side_effect=answers),
        patch("safe_probe.socket.socket", return_value=sock) as factory,
        patch("safe_probe.ssl.create_default_context") as ctx,
        patch("safe_probe.http.client.HTTPResponse", return_value=response),
    ):
        ctx.return_value.wrap_socket.return_value = secured
        row = probe("oscarbahamonde.com", "run", True)
    assert row["status"] == "error" and factory.call_count == 1
    sock.connect.assert_called_once_with(("8.8.8.8", 443))
    ctx.return_value.wrap_socket.assert_called_once_with(sock, server_hostname="oscarbahamonde.com")


def test_body_limit_closes_connection():
    secured = Mock()
    response = Mock(status=200)
    response.read.return_value = b"x" * 65_536
    with (
        patch("safe_probe.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("8.8.8.8", 443))]),
        patch("safe_probe.ssl.create_default_context") as ctx,
        patch("safe_probe.socket.socket"),
        patch("safe_probe.http.client.HTTPResponse", return_value=response),
    ):
        ctx.return_value.wrap_socket.return_value = secured
        with pytest.raises(ValueError, match="large"):
            request_hop("https://oscarbahamonde.com/", 1e20)
    secured.close.assert_called_once()
