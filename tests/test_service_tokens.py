import json
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from copilot.identity import verify_service
from copilot.service_tokens import claim_model, mint


class Kms:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def sign(self, **kwargs):
        assert kwargs["KeyId"] == "key" and kwargs["MessageType"] == "RAW"
        return {"Signature": self.private.sign(kwargs["Message"], padding.PKCS1v15(), hashes.SHA256())}

    def get_public_key(self, **kwargs):
        assert kwargs["KeyId"] == "key"
        return {
            "PublicKey": self.private.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        }


def test_signed_subject_audience_and_one_time_model_claim(store, tenants):
    a, b = tenants
    kms = Kms()
    job_id = str(uuid.uuid4())
    token = mint(a, job_id, "key", kms)
    assert verify_service(token, "connectivity-tools", "key", kms).user_id == a.user_id
    with pytest.raises(jwt.InvalidAudienceError):
        verify_service(token, "other-app", "key", kms)
    store.persist_job({"action": "analyze", "user_id": a.user_id, "job_id": job_id})
    assert claim_model(token, "key", kms, store).user_id == a.user_id
    with pytest.raises(store.client.exceptions.TransactionCanceledException):
        claim_model(token, "key", kms, store)
    foreign = mint(b, job_id, "key", kms)
    with pytest.raises(PermissionError):
        claim_model(foreign, "key", kms, store)


def test_expired_unsigned_and_modified_service_tokens_are_rejected(tenants):
    a, _ = tenants
    kms = Kms()
    with pytest.raises(jwt.ExpiredSignatureError):
        verify_service(mint(a, str(uuid.uuid4()), "key", kms, now=1), "connectivity-tools", "key", kms)
    token = mint(a, str(uuid.uuid4()), "key", kms)
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["sub"] = str(uuid.uuid4())
    forged = jwt.encode(claims, "attacker" * 8, algorithm="HS256")
    with pytest.raises(jwt.PyJWTError):
        verify_service(forged, "connectivity-tools", "key", kms)
    pieces = token.split(".")
    pieces[1] = __import__("base64").urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(jwt.InvalidSignatureError):
        verify_service(".".join(pieces), "connectivity-tools", "key", kms)


def test_actual_model_calls_are_limited_even_when_old_jobs_arrive_today(store, tenants):
    a, _ = tenants
    kms = Kms()
    for index in range(3):
        job_id = str(uuid.uuid4())
        store.persist_job({"action": "analyze", "job_id": job_id, "user_id": a.user_id})
        token = mint(a, job_id, "key", kms)
        if index < 2:
            claim_model(token, "key", kms, store)
        else:
            with pytest.raises(store.client.exceptions.TransactionCanceledException):
                claim_model(token, "key", kms, store)
