"""Optional authenticated owner control plane; machine ingestion uses another app."""

from typing import Literal
from uuid import UUID

from fastapi import Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from copilot.proxy_control import ProxyControlConflict, ProxyControlQuota


class NamespaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host_id: UUID
    route_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    upstream_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    transport: Literal["unknown", "tcp", "tls", "unix"] = "unknown"


class TokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ttl_seconds: StrictInt = Field(default=86400, ge=3600, le=604800)
    replace_token_id: UUID | None = None


def register_proxy_routes(app, principal, control):
    @app.exception_handler(ProxyControlConflict)
    async def conflict(request, exc):
        return JSONResponse({"code": str(exc)}, status_code=409)

    @app.exception_handler(ProxyControlQuota)
    async def quota(request, exc):
        return JSONResponse({"code": str(exc)}, status_code=429)

    @app.get("/v1/proxy/namespaces")
    def namespaces(identity=Depends(principal)):
        return control.list_namespaces(identity)

    @app.post("/v1/proxy/namespaces", status_code=201)
    def create(body: NamespaceCreate, identity=Depends(principal), idempotency_key: UUID = Header()):
        return control.create_namespace(
            identity,
            str(body.host_id),
            body.route_id,
            body.upstream_id,
            body.transport,
            idempotency_key=str(idempotency_key),
        )

    @app.delete("/v1/proxy/namespaces/{namespace_id}", status_code=202)
    def remove(namespace_id: UUID, identity=Depends(principal)):
        return control.disable_namespace(identity, str(namespace_id))

    @app.get("/v1/proxy/namespaces/{namespace_id}/tokens")
    def tokens(namespace_id: UUID, identity=Depends(principal)):
        return control.list_tokens(identity, str(namespace_id))

    @app.post("/v1/proxy/namespaces/{namespace_id}/tokens", status_code=201)
    def issue(
        namespace_id: UUID, body: TokenCreate, identity=Depends(principal), idempotency_key: UUID = Header()
    ):
        return control.issue_token(
            identity,
            str(namespace_id),
            ttl_seconds=body.ttl_seconds,
            replace_token_id=str(body.replace_token_id) if body.replace_token_id else None,
            idempotency_key=str(idempotency_key),
        )

    @app.delete("/v1/proxy/namespaces/{namespace_id}/tokens/{token_id}")
    def revoke(namespace_id: UUID, token_id: UUID, identity=Depends(principal)):
        return control.revoke_token(identity, str(namespace_id), str(token_id))

    @app.get("/v1/proxy/namespaces/{namespace_id}/jobs")
    def jobs(
        namespace_id: UUID,
        after_batch_id: UUID | None = None,
        limit: int = Query(default=25, ge=1, le=25),
        identity=Depends(principal),
    ):
        return control.list_jobs(
            identity,
            str(namespace_id),
            after_batch_id=str(after_batch_id) if after_batch_id else None,
            limit=limit,
        )

    @app.get("/v1/proxy/namespaces/{namespace_id}/jobs/{job_id}")
    def status(namespace_id: UUID, job_id: UUID, identity=Depends(principal)):
        return control.job_status(identity, str(namespace_id), str(job_id))

    @app.get("/v1/proxy/namespaces/{namespace_id}/jobs/{job_id}/evidence")
    def evidence(namespace_id: UUID, job_id: UUID, identity=Depends(principal)):
        return control.evidence(identity, str(namespace_id), str(job_id))
