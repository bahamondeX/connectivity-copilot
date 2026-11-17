"""Dependency-injected HTTP adapter. No default app, AWS handler or live route.

Deploy only after a real authenticator and durable sink pass integration gates.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from copilot.proxy_events import MAX_BODY, ProxyInputError
from copilot.proxy_ingest import BatchConflict, IngressQuotaExceeded, accept_batch, prepare_batch


def make_ingest_app(authorize, sink, clock):
    """authorize(token) returns an active, server-owned IngressGrant.

    It must reject revoked/expired tokens and inactive tenants, namespaces and
    hosts. The sink must independently enforce these checks at write time.
    """
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def quota_response(exc):
        code = str(exc)
        if code not in {"ingress_rate", "ingress_quota", "ingress_retry_budget"}:
            code = "ingress_quota"
        headers = {"Retry-After": "60"} if code == "ingress_rate" else {}
        return JSONResponse({"code": code}, 429, headers=headers)

    @app.middleware("http")
    async def private_response(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    async def receive(request, expected_media):
        headers = request.headers
        values = headers.getlist("authorization")
        if len(values) != 1:
            return JSONResponse({"code": "unauthorized"}, 401)
        scheme, separator, token = values[0].partition(" ")
        if scheme.lower() != "bearer" or not separator or not token or len(token) > 512:
            return JSONResponse({"code": "unauthorized"}, 401)
        try:
            grant = await run_in_threadpool(authorize, token)
        except PermissionError:
            return JSONResponse({"code": "unauthorized"}, 401)
        except IngressQuotaExceeded as exc:
            return quota_response(exc)
        except OSError:
            return JSONResponse({"code": "storage_unavailable"}, 503, headers={"Retry-After": "5"})
        if headers.get("content-type", "").split(";", 1)[0].strip().lower() != expected_media:
            return JSONResponse({"code": "unsupported_media_type"}, 415)
        # Do not trust Content-Length: bound the actual stream before buffering.
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY:
                return JSONResponse({"code": "body_size"}, 413)
            body.extend(chunk)
        try:
            batch = await run_in_threadpool(
                prepare_batch,
                bytes(body),
                expected_media,
                grant.mapping,
                headers.get("content-encoding", "identity"),
                headers.get("x-batch-id"),
                clock(),
                grant,
            )
            status, payload = await run_in_threadpool(accept_batch, batch, sink)
            return JSONResponse(payload, status)
        except ProxyInputError as exc:
            return JSONResponse({"code": str(exc)}, 422)
        except BatchConflict:
            return JSONResponse({"code": "batch_conflict"}, 409)
        except PermissionError:
            return JSONResponse({"code": "ingress_disabled"}, 403)
        except IngressQuotaExceeded as exc:
            return quota_response(exc)
        except OSError:
            return JSONResponse({"code": "storage_unavailable"}, 503, headers={"Retry-After": "5"})

    @app.post("/v1/ingest/cauce-proposal")
    async def proposal(request: Request):
        return await receive(request, "application/json")

    @app.post("/v1/ingest/proxy-events")
    async def ndjson(request: Request):
        return await receive(request, "application/x-ndjson")

    return app
