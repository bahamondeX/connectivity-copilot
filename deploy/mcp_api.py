"""Opt-in, stateless JSON-only Streamable HTTP MCP with existing Cognito auth."""

import json

from botocore.exceptions import ClientError
from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response
from mcp_readers import EvidenceReaders
from starlette.concurrency import run_in_threadpool

from copilot.readonly_mcp import ReadOnlyMCP
from copilot.tenant_store import QuotaExceeded

ORIGIN = "https://connectivity.oscarbahamonde.com"
VERSIONS = {"2025-03-26", "2025-06-18"}
MAX_REQUEST = 8192
PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def transport_error(code, status, headers=None):
    return JSONResponse({"code": code}, status, headers={**PRIVATE_HEADERS, **(headers or {})})


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def rpc_error(request_id, code, message, status=200):
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}, status_code=status
    )


def dispatcher(store, cache, proxy=None):
    readers = EvidenceReaders(store, cache, proxy)
    return ReadOnlyMCP(
        verifier=None,
        get_host=readers.host,
        evidence_reader=readers.evidence,
        marts_reader=readers.marts,
        search=None,
        reserve=lambda principal, name: store.consume_api_request(principal, write=False),
    )


def register_mcp_routes(app, principal, tools):
    @app.middleware("http")
    async def transport_guard(request, call_next):
        if request.url.path == "/v1/mcp":
            origins = request.headers.getlist("origin")
            if len(origins) > 1 or (origins and origins[0] != ORIGIN):
                return transport_error("origin_not_allowed", 403)
            if request.headers.get("cookie"):
                return transport_error("bearer_auth_only", 400)
            if request.method == "OPTIONS" and origins == [ORIGIN]:
                requested = {
                    header.strip().lower()
                    for header in request.headers.get("access-control-request-headers", "").split(",")
                    if header.strip()
                }
                if request.headers.get("access-control-request-method") not in {
                    "POST",
                    "GET",
                } or not requested <= {"authorization", "content-type", "accept", "mcp-protocol-version"}:
                    return transport_error("preflight_not_allowed", 400)
                return Response(
                    status_code=204,
                    headers={
                        **PRIVATE_HEADERS,
                        "Access-Control-Allow-Origin": ORIGIN,
                        "Access-Control-Allow-Methods": "POST, GET",
                        "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, MCP-Protocol-Version",
                        "Vary": "Origin",
                    },
                )
            if len(request.headers.getlist("authorization")) != 1:
                return transport_error("authorization_required", 401, {"WWW-Authenticate": "Bearer"})
            version = request.headers.get("mcp-protocol-version")
            if version is not None and version not in VERSIONS:
                return transport_error("unsupported_protocol", 400)
        return await call_next(request)

    @app.get("/v1/mcp")
    def no_stream(identity=Depends(principal)):
        return Response(status_code=405, headers={"Allow": "POST"})

    @app.post("/v1/mcp")
    async def rpc(request: Request, identity=Depends(principal)):
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return JSONResponse({"code": "json_required"}, 415)
        accepted = {
            value.strip().split(";", 1)[0].lower() for value in request.headers.get("accept", "").split(",")
        }
        if not {"application/json", "text/event-stream"}.issubset(accepted):
            return JSONResponse({"code": "mcp_accept_required"}, 406)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_REQUEST:
                return JSONResponse({"code": "request_too_large"}, 413)
            raw.extend(chunk)
        try:
            value = json.loads(
                raw,
                object_pairs_hook=_object,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")),
            )
        except (ValueError, UnicodeError, RecursionError):
            return rpc_error(None, -32700, "Invalid JSON", 400)
        if (
            not isinstance(value, dict)
            or set(value) - {"jsonrpc", "id", "method", "params"}
            or value.get("jsonrpc") != "2.0"
        ):
            return rpc_error(None, -32600, "Invalid request", 400)
        method, params = value.get("method"), value.get("params", {})
        if method == "notifications/initialized" and "id" not in value and params == {}:
            return Response(status_code=202)
        request_id = value.get("id")
        if type(request_id) not in (int, str) or len(str(request_id)) > 128:
            return rpc_error(None, -32600, "Request id required", 400)
        if method not in {"initialize", "tools/list", "tools/call"}:
            return rpc_error(request_id, -32601, "Unsupported read-only method")
        if not isinstance(params, dict):
            return rpc_error(request_id, -32602, "Invalid parameters")
        if method == "initialize":
            info = params.get("clientInfo")
            if (
                set(params) != {"protocolVersion", "capabilities", "clientInfo"}
                or params.get("protocolVersion") not in VERSIONS
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict)
                or set(info) != {"name", "version"}
                or any(
                    not isinstance(info.get(key), str) or not 1 <= len(info[key]) <= 128
                    for key in ["name", "version"]
                )
            ):
                return rpc_error(request_id, -32602, "Invalid initialization")
        elif request.headers.get("mcp-protocol-version", "2025-03-26") not in VERSIONS:
            return transport_error("unsupported_protocol", 400)
        try:
            result = await run_in_threadpool(tools.handle_principal, identity, value)
            return JSONResponse(result)
        except QuotaExceeded:
            return JSONResponse({"code": "quota_exceeded"}, 429, headers={"Retry-After": "60"})
        except LookupError:
            return rpc_error(request_id, -32602, "Owned evidence unavailable")
        except PermissionError:
            return JSONResponse({"code": "evidence_access_denied"}, 403)
        except ValueError:
            return rpc_error(request_id, -32602, "Invalid parameters or evidence")
        except (OSError, ClientError):
            return rpc_error(request_id, -32603, "Evidence temporarily unavailable", 503)
