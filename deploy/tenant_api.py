"""Phase 2 REST surface. All tenant identities come from a verified Cognito token."""

import json
import os
import time
import uuid
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

import boto3
import dns.resolver
import jwt
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mangum import Mangum
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from copilot.identity import CognitoVerifier
from copilot.network_security import request
from copilot.tenant_queries import cache_key, evidence_key
from copilot.tenant_store import QuotaExceeded, TenantStore


class HostCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2048)
    label: str = Field(default="", max_length=80)
    interval_seconds: StrictInt = Field(default=300, ge=300, le=86400)


class HostPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str | None = Field(default=None, max_length=2048)
    label: str | None = Field(default=None, max_length=80)
    interval_seconds: StrictInt | None = Field(default=None, ge=300, le=86400)
    enabled: StrictBool | None = None


class Verification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str = Field(pattern="^(dns_txt|http_file)$")


class AnalysisRequest(BaseModel):
    language: Literal["es", "en"] = "es"
    model_config = ConfigDict(extra="forbid")
    question: str = Field(default="Resume la evidencia observada y sus limitaciones.", max_length=600)


class PauseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: StrictBool


class TenantCache:
    def __init__(self, s3, bucket):
        self.s3 = s3
        self.bucket = bucket

    def read(self, key):
        try:
            with self.s3.get_object(Bucket=self.bucket, Key=key)["Body"] as body:
                return json.load(body)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "AccessDenied"}:
                return None
            raise

    def invalidate(self, principal):
        self.s3.delete_objects(
            Bucket=self.bucket,
            Delete={
                "Objects": [
                    {"Key": cache_key(principal, k)}
                    for k in ["overview", "diagnosis", "measurements", "agent"]
                ]
            },
        )


def make_app(
    store,
    verifier,
    cache,
    enqueue,
    delete_account=None,
    analysis_enabled=True,
    proxy_management=None,
    mcp_enabled=False,
):
    app = FastAPI(title="Connectivity Copilot private API", docs_url=None, redoc_url=None, openapi_url=None)
    bearer = HTTPBearer(auto_error=False)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://connectivity.oscarbahamonde.com"],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"]
        + (["MCP-Protocol-Version"] if mcp_enabled else []),
    )

    @app.middleware("http")
    async def private_response(req, call_next):
        response = await call_next(req)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def principal(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not credentials or credentials.scheme.lower() != "bearer":
            raise HTTPException(401, "Sign-in required", headers={"WWW-Authenticate": "Bearer"})
        try:
            identity = verifier.verify(credentials.credentials)
            store.ensure_user(identity)
            store.consume_api_request(identity, write=request.method not in {"GET", "HEAD"})
            return identity
        except QuotaExceeded as exc:
            raise HTTPException(429, str(exc)) from None
        except (ValueError, jwt.PyJWTError, PermissionError):
            raise HTTPException(401, "Invalid or unverified session") from None
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NotAuthorizedException", "UserNotFoundException"}:
                raise HTTPException(401, "Session unavailable") from None
            raise

    @app.exception_handler(LookupError)
    async def not_found(req, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "Not found"}, status_code=404)

    @app.exception_handler(QuotaExceeded)
    async def quota(req, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": str(exc)}, status_code=429)

    @app.exception_handler(PermissionError)
    async def denied(req, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "Operation unavailable"}, status_code=403)

    @app.exception_handler(ValueError)
    async def invalid(req, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": str(exc)}, status_code=422)

    def owned_cache(identity, key):
        result = cache.read(key)
        if result and result.get("user_id") != identity.user_id:
            raise HTTPException(503, "Evidence ownership check failed")
        return result

    def overview(identity):
        result = owned_cache(identity, cache_key(identity, "overview"))
        if not result:
            return {"diagnosis": None, "agent": None, "status": "collecting", "user_id": identity.user_id}
        allowed = {h["host_id"] for h in store.list_hosts(identity)}
        if not set(result.get("host_ids", [])).issubset(allowed):
            return {
                "diagnosis": None,
                "agent": None,
                "status": "updating_after_host_change",
                "user_id": identity.user_id,
            }
        if result.get("agent") and result["agent"].get("evidence_query_id") != result["diagnosis"].get(
            "query_id"
        ):
            raise HTTPException(503, "Evidence window mismatch")
        return result

    @app.get("/v1/me")
    def me(identity=Depends(principal)):
        return {
            **store.profile(identity),
            "admin": identity.admin,
            "capabilities": {"analysis_language": True, "mcp_readonly": bool(mcp_enabled)},
        }

    @app.get("/v1/hosts")
    def hosts(identity=Depends(principal)):
        return {"items": store.list_hosts(identity), "quota": int(store.profile(identity)["host_limit"])}

    @app.get("/v1/hosts/{host_id}")
    def get_host(host_id: uuid.UUID, identity=Depends(principal)):
        return store.get_host(identity, str(host_id))

    @app.post("/v1/hosts", status_code=201)
    def create(payload: HostCreate, identity=Depends(principal)):
        return store.create_host(identity, **payload.model_dump())

    @app.patch("/v1/hosts/{host_id}")
    def patch_host(host_id: uuid.UUID, payload: HostPatch, identity=Depends(principal)):
        host = store.replace_host(
            identity, str(host_id), payload.model_dump(exclude_unset=True, exclude_none=True)
        )
        cache.invalidate(identity)
        return host

    @app.delete("/v1/hosts/{host_id}", status_code=202)
    def remove_host(host_id: uuid.UUID, identity=Depends(principal)):
        removed = store.delete_host(identity, str(host_id))
        cache.invalidate(identity)
        enqueue(
            {
                "action": "purge_host",
                "user_id": identity.user_id,
                "host_id": str(host_id),
                "job_id": removed["purge_job_id"],
            }
        )
        return {"status": "access_removed_purge_queued"}

    @app.post("/v1/hosts/{host_id}/verify")
    def verify_host(host_id: uuid.UUID, payload: Verification, identity=Depends(principal)):
        host = store.get_host(identity, str(host_id))
        store.verification_slot(identity, str(host_id))
        token = host["verification"]["token"]
        name = urlsplit(host["url"]).hostname
        valid = False
        if payload.method == "dns_txt":
            resolver = dns.resolver.Resolver()
            resolver.lifetime = 3
            try:
                answers = resolver.resolve("_connectivity-verify." + name, "TXT", lifetime=3)
                valid = any(b"".join(answer.strings).decode("ascii") == token for answer in answers)
            except (dns.exception.DNSException, UnicodeError):
                valid = False
        else:
            # Exact token file only, no redirects, no stored body, revalidated/pinned public DNS.
            parsed = urlsplit(host["url"])
            url = parsed.scheme + "://" + parsed.netloc + "/.well-known/connectivity-copilot.txt"
            try:
                valid = request(url, {name}, time.perf_counter() + 10, expected_token=token)["token_match"]
            except (OSError, ValueError, dns.exception.DNSException):
                valid = False
        if not valid:
            return {"verified": False, "reason": "Ownership token not found"}
        return {"verified": True, "host": store.mark_verified(identity, str(host_id), token, payload.method)}

    @app.get("/overview", include_in_schema=False)
    @app.get("/v1/overview")
    def get_overview(identity=Depends(principal)):
        return overview(identity)

    @app.get("/diagnosis", include_in_schema=False)
    @app.get("/v1/diagnosis")
    def get_diagnosis(identity=Depends(principal)):
        return overview(identity).get("diagnosis") or {"status": "collecting"}

    @app.get("/agent", include_in_schema=False)
    @app.get("/v1/agent")
    def get_agent(identity=Depends(principal)):
        return overview(identity).get("agent") or {"status": "pending"}

    @app.get("/measurements", include_in_schema=False)
    @app.get("/v1/measurements")
    def measurements(
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0, le=10000),
        identity=Depends(principal),
    ):
        data = owned_cache(identity, cache_key(identity, "measurements"))
        if not data:
            return {"items": [], "status": "collecting"}
        hosts = {v["host_id"] for v in store.list_hosts(identity)}
        rows = [
            r
            for r in data.get("items", [])
            if r.get("user_id") == identity.user_id and r.get("host_id") in hosts
        ]
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "query_id": data["query_id"],
            "window_start": data["window_start"],
            "window_end": data["window_end"],
        }

    @app.get("/v1/evidence/{query_id}")
    def evidence(
        query_id: uuid.UUID,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0, le=10000),
        identity=Depends(principal),
    ):
        data = owned_cache(identity, evidence_key(identity, str(query_id)))
        if not data:
            raise HTTPException(404, "Evidence unavailable")
        hosts = {v["host_id"] for v in store.list_hosts(identity)}
        if not set(data.get("host_ids", [])).issubset(hosts):
            raise HTTPException(410, "Evidence contains a removed host")
        return {
            **{k: v for k, v in data.items() if k not in {"items", "diagnosis"}},
            "items": data.get("items", [])[offset : offset + limit],
            "total": len(data.get("items", [])),
        }

    @app.post("/v1/analysis", status_code=202)
    def analyze(
        payload: AnalysisRequest,
        idempotency_key: str | None = Header(default=None),
        identity=Depends(principal),
    ):
        if not analysis_enabled:
            raise HTTPException(503, "Tenant agent integration is not enabled yet")
        job = store.reserve_analysis(
            identity,
            idempotency_key or str(uuid.uuid4()),
            question=payload.question,
            language=payload.language,
        )
        if not job.get("duplicate"):
            enqueue({**job, "question": payload.question, "language": payload.language})
        return {"job_id": job["job_id"], "status": "queued", "duplicate": job["duplicate"]}

    @app.post("/v1/me/pause")
    def pause(payload: PauseRequest, identity=Depends(principal)):
        store.users.update_item(
            Key={"user_id": identity.user_id},
            UpdateExpression="SET enabled = :enabled",
            ExpressionAttributeValues={":enabled": not payload.paused},
        )
        return {"paused": payload.paused}

    @app.post("/v1/admin/pause")
    def global_pause(payload: PauseRequest, identity=Depends(principal)):
        if not identity.admin:
            raise HTTPException(403, "Administrator required")
        store.control.put_item(Item={"pk": "SYSTEM", "sk": "SETTINGS", "paused": payload.paused})
        return {"paused": payload.paused}

    @app.delete("/v1/me", status_code=202)
    def remove_me(identity=Depends(principal)):
        job = store.delete_user(identity)
        cache.invalidate(identity)
        enqueue(job)
        if delete_account:
            delete_account(identity)
        return {"status": "access_revoked_purge_queued"}

    @app.get("/v1/openapi")
    def schema(identity=Depends(principal)):
        return app.openapi()

    if proxy_management is not None:
        from proxy_management import register_proxy_routes

        register_proxy_routes(app, principal, proxy_management)
    if mcp_enabled:
        from mcp_api import dispatcher, register_mcp_routes

        register_mcp_routes(app, principal, dispatcher(store, cache, proxy_management))
    return app


def proxy_control(store, s3):
    if os.environ.get("PROXY_MANAGEMENT_ENABLED") != "1":
        return None
    from copilot.proxy_control import ProxyControl
    from copilot.proxy_store import ProxyStore

    return ProxyControl(ProxyStore(store, s3, os.environ["LAKE_BUCKET"]))


@lru_cache(maxsize=1)
def runtime_app():
    config = Config(retries={"mode": "standard", "total_max_attempts": 3}, connect_timeout=3, read_timeout=10)
    db = boto3.resource("dynamodb", region_name="us-east-1", config=config)
    store = TenantStore(db)
    cognito = boto3.client("cognito-idp", region_name="us-east-1", config=config)
    s3 = boto3.client("s3", region_name="us-east-1", config=config)
    sqs = boto3.client("sqs", region_name="us-east-1", config=config)

    def enqueue(job):
        job_id = store.persist_job(job)
        try:
            sqs.send_message(
                QueueUrl=os.environ["JOBS_QUEUE_URL"], MessageBody=json.dumps({"job_id": job_id})
            )
        except ClientError:
            # Durable outbox is retried by the dispatcher; never lose the job.
            return
        store.mark_dispatched(job_id)

    def delete(identity):
        cognito.admin_delete_user(
            UserPoolId=os.environ["USER_POOL_ID"], Username=identity.username or identity.user_id
        )

    return make_app(
        store,
        CognitoVerifier(os.environ["COGNITO_ISSUER"], os.environ["COGNITO_CLIENT_ID"], cognito),
        TenantCache(s3, os.environ["LAKE_BUCKET"]),
        enqueue,
        delete,
        analysis_enabled=os.environ.get("ANALYSIS_ENABLED") == "1",
        proxy_management=proxy_control(store, s3),
        mcp_enabled=os.environ.get("MCP_ENABLED") == "1",
    )


def handler(event, context):
    return Mangum(runtime_app(), lifespan="off")(event, context)
