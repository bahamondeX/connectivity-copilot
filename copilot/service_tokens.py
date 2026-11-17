"""Short-lived KMS-signed job context. Never export a private key or let a model choose sub."""

import base64
import json
import time
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Attr

from .identity import subject, verify_service
from .tenant_queries import identifier


def encoded(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def mint(principal, job_id, key_id, kms, now=None):
    now = int(now or time.time())
    claims = {
        "sub": subject(principal.user_id),
        "iss": "connectivity-copilot-jobs",
        "aud": ["connectivity-agent", "connectivity-tools"],
        "iat": now,
        "exp": now + 300,
        "jti": identifier(job_id),
        "scope": "evidence:read",
    }
    header = encoded(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = encoded(json.dumps(claims, separators=(",", ":")).encode())
    message = (header + "." + body).encode()
    result = kms.sign(
        KeyId=key_id, Message=message, MessageType="RAW", SigningAlgorithm="RSASSA_PKCS1_V1_5_SHA_256"
    )
    return message.decode() + "." + encoded(result["Signature"])


def claim_model(token, key_id, kms, store):
    principal = verify_service(token, "connectivity-agent", key_id, kms)
    # Decode only after signature/issuer/audience checks above.
    import jwt

    claims = jwt.decode(token, options={"verify_signature": False})
    job_id = identifier(claims["jti"])
    profile = store.enabled(principal)
    limit = min(2, int(profile["analyses_per_day"]))
    if limit <= 0:
        raise PermissionError("Analysis disabled")
    control = store.control
    job = control.get_item(Key={"pk": "JOB#" + job_id, "sk": "META"}, ConsistentRead=True).get("Item")
    if (
        not job
        or job.get("user_id") != principal.user_id
        or job.get("payload", {}).get("action") != "analyze"
    ):
        raise PermissionError("Job ownership check failed")
    now = int(time.time())
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    store.transact(
        TransactItems=[
            {
                "Put": {
                    "TableName": control.name,
                    "Item": {
                        "pk": "TOKEN#" + job_id,
                        "sk": "ONCE",
                        "user_id": principal.user_id,
                        "ttl": now + 691200,
                    },
                    "ConditionExpression": Attr("pk").not_exists(),
                }
            },
            {
                "Update": {
                    "TableName": control.name,
                    "Key": {"pk": "USER#" + principal.user_id, "sk": "MODEL#" + day},
                    "UpdateExpression": "ADD used :one SET #ttl = :ttl",
                    "ExpressionAttributeNames": {"#ttl": "ttl"},
                    "ExpressionAttributeValues": {":one": 1, ":ttl": now + 172800},
                    "ConditionExpression": Attr("used").not_exists() | Attr("used").lt(limit),
                }
            },
        ]
    )
    return principal
