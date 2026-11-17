"""Signed identities only. No tenant selector, JWT algorithm or JWKS URL from user input."""

import ssl
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import certifi
import jwt
from cryptography.hazmat.primitives.serialization import load_der_public_key

ADMIN_EMAIL = "oscar.bahamonde.dev@gmail.com"


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str = ""
    admin: bool = False
    username: str = ""


def subject(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid subject")
    return value


class CognitoVerifier:
    def __init__(self, issuer, client_id, cognito_client, keys=None):
        self.issuer = issuer
        self.client_id = client_id
        self.cognito = cognito_client
        self.keys = keys or jwt.PyJWKClient(
            issuer + "/.well-known/jwks.json",
            timeout=3,
            cache_keys=True,
            ssl_context=ssl.create_default_context(cafile=certifi.where()),
        )

    def verify(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 16_384:
            raise ValueError("Invalid bearer token")
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or len(header["kid"]) > 200:
            raise ValueError("Invalid token header")
        key = self.keys.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=self.issuer,
            options={"require": ["exp", "iat", "sub", "iss", "token_use", "client_id"], "verify_aud": False},
            leeway=10,
        )
        if claims["token_use"] != "access" or claims["client_id"] != self.client_id:
            raise ValueError("Wrong token use or client")
        if claims.get("aud") not in (None, self.client_id):
            raise ValueError("Wrong token audience")
        sub = subject(claims["sub"])
        # Cognito validates revocation and returns server-owned, confirmed attributes.
        result = self.cognito.get_user(AccessToken=token)
        attributes = {v["Name"]: v["Value"] for v in result["UserAttributes"]}
        if attributes.get("sub") != sub or attributes.get("email_verified") != "true":
            raise ValueError("Verified email required")
        email = attributes.get("email", "").lower()
        admin = email == ADMIN_EMAIL and "admin" in claims.get("cognito:groups", [])
        return Principal(sub, email, admin, result["Username"])


@lru_cache(maxsize=4)
def service_public_key(key_id, kms_client):
    # Public key only: no private key or Secrets Manager read.
    return load_der_public_key(kms_client.get_public_key(KeyId=key_id)["PublicKey"])


def verify_service(token, audience, key_id, kms_client):
    if not isinstance(token, str) or len(token) > 4096:
        raise ValueError("Invalid service context")
    claims = jwt.decode(
        token,
        service_public_key(key_id, kms_client),
        algorithms=["RS256"],
        issuer="connectivity-copilot-jobs",
        audience=audience,
        options={"require": ["exp", "iat", "sub", "iss", "aud", "jti", "scope"]},
        leeway=5,
    )
    if claims["exp"] - claims["iat"] > 300 or claims["scope"] != "evidence:read":
        raise ValueError("Invalid service scope")
    return Principal(subject(claims["sub"]))
