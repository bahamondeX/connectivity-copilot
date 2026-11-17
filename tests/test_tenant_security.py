import time
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from copilot.identity import CognitoVerifier, Principal
from copilot.network_security import addresses, normalize_url, observe, public_address
from copilot.tenant_queries import cache_key, evidence_key, measurement_query

USER_A, USER_B = str(uuid.uuid4()), str(uuid.uuid4())


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "224.0.0.1",
        "0.0.0.0",
        "192.0.2.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "64:ff9b::a9fe:a9fe",
        "2002:7f00:0001::",
    ],
)
def test_reserved_and_translated_ips(ip):
    assert not public_address(ip)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/",
        "http://169.254.169.254/",
        "https://user:pass@example.com/",
        "https://example.com:22/",
        "ftp://example.com/",
        "https://example.com/?secret=1",
        "https://example.com/#private",
        "https://example.com/\r\nHost:metadata",
        "https://connectivity.oscarbahamonde.com/",
        "https://foo.local/",
        "https://[::1]/",
    ],
)
def test_input_cannot_target_internal_services(url):
    with pytest.raises(ValueError):
        normalize_url(url)


def test_idn_and_default_port_normalization():
    assert normalize_url("https://BÜCHER.example.:443/a") == "https://xn--bcher-kva.example/a"
    assert normalize_url("http://example.com") == "http://example.com/"


def test_mixed_dns_rejected():
    resolver = Mock()
    resolver.resolve.side_effect = [["8.8.8.8"], ["::1"]]
    with patch("copilot.network_security.dns.resolver.Resolver", return_value=resolver):
        with pytest.raises(ValueError):
            addresses("example.com", 443)


def hop(status=200, location=None):
    return {
        "http_status": status,
        "location": location,
        "selected_ip": "8.8.8.8",
        "dns_ms": 1,
        "tcp_ms": 2,
        "tls_ms": 3,
        "post_tls_ttfb_ms": 4,
        "transfer_ms": 5,
        "total_ms": 14,
        "end_to_end_ms": 15,
    }


def test_cross_tenant_redirect_cannot_connect():
    with patch("copilot.network_security.request") as request:

        def guarded(url, hosts, deadline):
            if "evil.example" in url:
                raise ValueError("Unauthorized host")
            return hop(302, "https://evil.example/")

        request.side_effect = guarded
        result = observe("https://example.com/", {"example.com"}, True)
    assert result["status"] == "error" and request.call_count == 2


def test_https_downgrade_and_redirect_loop():
    for destination in ["http://example.com/", "/"]:
        with patch("copilot.network_security.request", return_value=hop(302, destination)):
            assert observe("https://example.com/", {"example.com"}, True)["status"] == "error"


def test_server_injects_tenant_and_partition_window():
    q = measurement_query(Principal(USER_A), host_id=USER_B)
    assert f"user_id = '{USER_A}'" in q["sql"] and "scope = 'tenant'" in q["sql"]
    assert "observed_at >=" in q["sql"] and "observed_at <" in q["sql"]
    for value in ["other;DROP TABLE x", "' OR 1=1--", "../other"]:
        with pytest.raises(ValueError):
            measurement_query(Principal(USER_A), host_id=value)
        with pytest.raises(ValueError):
            evidence_key(Principal(USER_A), value)
    assert cache_key(Principal(USER_A), "overview") != cache_key(Principal(USER_B), "overview")
    assert evidence_key(Principal(USER_A), USER_B) != evidence_key(Principal(USER_B), USER_B)


@pytest.fixture
def verifier():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    provider = Mock()
    provider.get_signing_key_from_jwt.return_value = SimpleNamespace(key=key.public_key())
    cognito = Mock()
    cognito.get_user.return_value = {
        "Username": USER_A,
        "UserAttributes": [
            {"Name": "sub", "Value": USER_A},
            {"Name": "email", "Value": "a@example.com"},
            {"Name": "email_verified", "Value": "true"},
        ],
    }
    verify = CognitoVerifier("https://cognito-idp.us-east-1.amazonaws.com/test", "client", cognito, provider)

    def token(**changes):
        claims = {
            "sub": USER_A,
            "iss": verify.issuer,
            "client_id": "client",
            "token_use": "access",
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
            **changes,
        }
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "known"})

    return verify, token


def test_verified_subject_only_and_no_admin_by_email_input(verifier):
    verify, token = verifier
    assert verify.verify(token()).user_id == USER_A
    assert not verify.verify(token(email="oscar.bahamonde.dev@gmail.com")).admin


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://attacker.invalid"},
        {"client_id": "other"},
        {"token_use": "id"},
        {"exp": 1},
        {"sub": "../other"},
        {"aud": "other"},
    ],
)
def test_wrong_tokens_rejected(verifier, changes):
    verify, token = verifier
    with pytest.raises((ValueError, jwt.PyJWTError)):
        verify.verify(token(**changes))


def test_unsigned_unverified_and_revoked_tokens_rejected(verifier):
    verify, token = verifier
    with pytest.raises(ValueError):
        verify.verify(jwt.encode({"sub": USER_A}, key="", algorithm="none", headers={"kid": "x"}))
    verify.cognito.get_user.return_value["UserAttributes"][-1]["Value"] = "false"
    with pytest.raises(ValueError):
        verify.verify(token())
