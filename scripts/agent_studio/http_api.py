"""HTTP front door: REST under /agent/v1, MCP at /mcp (both need an API key), and key management for the dashboard."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from . import mcp
from .document import ops_json_schema
from .keys import DEFAULT_SCOPES, SCOPES, KeyStore
from .media import MediaError
from .service import GUIDE, TOOLS, Access, Studio, ToolError

MAX_UPLOAD = 20 * 1024**3
MAX_JSON = 20 * 1024**2


def openapi() -> dict[str, Any]:
    paths = {f"/agent/v1/tools/{name}": {"post": {
        "operationId": name, "summary": t["description"][:120], "description": f"{t['description']}\n\nScope: {t['scope']}",
        "requestBody": {"required": True, "content": {"application/json": {"schema": t["schema"]}}},
        "responses": {"200": {"description": "Result. Images are returned as base64 in image_base64.", "content": {"application/json": {"schema": {"type": "object"}}}},
                      "400": {"description": "The call could not be completed; see error."}, "401": {"description": "Missing or invalid API key."}}}} for name, t in TOOLS.items()}
    edit = paths["/agent/v1/tools/apply_edits"]["post"]["requestBody"]["content"]["application/json"]
    edit["schema"] = {**edit["schema"], "properties": {**edit["schema"]["properties"], "operations": {"type": "array", "items": {"oneOf": ops_json_schema()}}}}
    return {"openapi": "3.1.0", "info": {"title": "AI Studio Editor API", "version": "1.0.0", "description": GUIDE},
            "servers": [{"url": "http://127.0.0.1:8765"}], "security": [{"key": []}],
            "components": {"securitySchemes": {"key": {"type": "http", "scheme": "bearer"}}}, "paths": paths}


def build_routes(studio: Studio, keys: KeyStore) -> list[Route]:
    def access_for(request: Request) -> Access | None:
        header = request.headers.get("authorization", "")
        secret = header[7:].strip() if header.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
        rec = keys.verify(secret) if secret else None
        return Access(rec["scopes"], rec["projects"], rec["name"]) if rec else None

    def denied() -> JSONResponse:
        return JSONResponse({"error": "Missing or invalid API key. Send 'Authorization: Bearer <key>'."}, status_code=401, headers={"WWW-Authenticate": "Bearer"})

    async def read_json(request: Request) -> Any:
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_JSON:
                raise ValueError("Request body is too large.")
        return json.loads(bytes(body) or b"{}")

    async def tool_list(request: Request) -> Response:
        access = await run_in_threadpool(access_for, request)
        if access is None:
            return denied()
        return JSONResponse({"tools": [{"name": k, "description": t["description"], "input_schema": t["schema"]} for k, t in TOOLS.items() if t["scope"] in access.scopes]})

    async def tool_call(request: Request) -> Response:
        access = await run_in_threadpool(access_for, request)
        if access is None:
            return denied()
        return await run_tool(request, access)

    async def run_tool(request: Request, access: Access) -> Response:
        try:
            result = dict(await run_in_threadpool(studio.call, request.path_params["name"], await read_json(request), access))
        except (ToolError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        jpeg = result.pop("_jpeg", None)
        if jpeg:
            result["image_base64"], result["image_type"] = base64.b64encode(jpeg).decode(), "image/jpeg"
        return JSONResponse(result)

    async def upload(request: Request) -> Response:
        access = await run_in_threadpool(access_for, request)
        if access is None:
            return denied()
        return await receive_file(request, access)

    async def receive_file(request: Request, access: Access) -> Response:
        pid = request.path_params["project_id"]
        part: Path | None = None
        try:
            target = studio.upload_target(pid, request.path_params["filename"], access)
            part, size = target.with_name(f".upload_{target.name}"), 0
            with part.open("wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise ToolError("File is larger than 20 GB.")
                    await run_in_threadpool(fh.write, chunk)
            if not size:
                raise ToolError("The upload was empty. Send the file bytes as the request body.")
            part.replace(target)
            try:
                return JSONResponse(await run_in_threadpool(studio.call, "import_media", {"project_id": pid, "path": target.relative_to(studio.root).as_posix()}, access), status_code=201)
            except ToolError:
                target.unlink(missing_ok=True)
                raise
        except ToolError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        finally:
            if part is not None:
                part.unlink(missing_ok=True)

    async def download(request: Request) -> Response:
        access = await run_in_threadpool(access_for, request)
        p = request.path_params
        if access is None:
            return denied()
        path = studio.rendered_file(p["project_id"], p["kind"], p["name"])
        if path is None or "read" not in access.scopes or (access.projects is not None and p["project_id"] not in access.projects):
            return JSONResponse({"error": "File not found."}, status_code=404)
        return FileResponse(str(path), filename=path.name)

    async def spec(request: Request) -> Response:
        return JSONResponse(openapi())

    async def mcp_endpoint(request: Request) -> Response:
        """MCP Streamable HTTP, stateless: every request gets a plain JSON answer."""
        access = await run_in_threadpool(access_for, request)
        if access is None:
            return denied()
        everything = request.query_params.get("tools") == "all"
        try:
            msg = await read_json(request)
        except ValueError:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON."}}, status_code=400)
        if isinstance(msg, list):
            replies = [r for m in msg[:50] if (r := await run_in_threadpool(mcp.handle, studio, access, m, everything))]
            return JSONResponse(replies) if replies else Response(status_code=202)
        reply = await run_in_threadpool(mcp.handle, studio, access, msg, everything)
        return JSONResponse(reply) if reply else Response(status_code=202)

    # Key management, the edit viewer and the Studio screen have no key of their own: the dashboard middleware only lets this computer reach them.
    async def keys_list(request: Request) -> Response:
        return JSONResponse({"keys": keys.list(), "scopes": SCOPES, "default_scopes": DEFAULT_SCOPES, "studio_root": str(studio.root)})

    async def keys_create(request: Request) -> Response:
        try:
            body = await read_json(request)
            secret, rec = keys.create(body.get("name", ""), body.get("scopes"), body.get("projects"), body.get("days"))
        except (ValueError, TypeError, AttributeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"api_key": secret, "key": rec}, status_code=201)

    async def keys_revoke(request: Request) -> Response:
        ok = keys.revoke(request.path_params["key_id"])
        return JSONResponse({"ok": ok}, status_code=200 if ok else 404)

    async def edits_list(request: Request) -> Response:
        return JSONResponse({"edits": await run_in_threadpool(studio.edits_overview)})

    async def edits_watch(request: Request) -> Response:
        p = request.path_params
        path = studio.rendered_file(p["project_id"], p["kind"], p["name"])
        return FileResponse(str(path)) if path else JSONResponse({"error": "File not found."}, status_code=404)

    human = Access(SCOPES, None, "You (Studio)")

    async def studio_tool(request: Request) -> Response:
        return await run_tool(request, human)

    async def studio_upload(request: Request) -> Response:
        return await receive_file(request, human)

    async def studio_look(request: Request) -> Response:
        p, what = request.path_params, request.path_params["what"]
        pid, mid = p["project_id"], request.query_params.get("media_id", "")
        try:
            if what == "screen":
                return JSONResponse(await run_in_threadpool(studio.screen, pid))
            if what == "catalog":
                return JSONResponse(studio.catalog())
            if what == "words":
                return JSONResponse(await run_in_threadpool(studio.spoken_words, pid))
            if what == "thumb":
                path = await run_in_threadpool(studio.thumb, pid, mid, float(request.query_params.get("t", 0)))
                return FileResponse(str(path), headers={"Cache-Control": "max-age=86400"})
            if what == "waveform":
                return JSONResponse(await run_in_threadpool(studio.waveform, pid, mid))
            if what == "source":
                return FileResponse(str((await run_in_threadpool(studio._media, pid, mid, "video", "audio", "image"))[1]))
        except (ToolError, MediaError, ValueError, OSError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse({"error": "Not found."}, status_code=404)

    return [
        Route("/api/studio/tools/{name}", studio_tool, methods=["POST"]),
        Route("/api/studio/{project_id}/upload/{filename}", studio_upload, methods=["PUT"]),
        Route("/api/studio/{project_id}/{what}", studio_look, methods=["GET"]),
        Route("/api/agent-edits", edits_list, methods=["GET"]),
        Route("/api/agent-edits/{project_id}/{kind}/{name}", edits_watch, methods=["GET"]),
        Route("/mcp", mcp_endpoint, methods=["POST"]),
        Route("/agent/v1/openapi.json", spec, methods=["GET"]),
        Route("/agent/v1/tools", tool_list, methods=["GET"]),
        Route("/agent/v1/tools/{name}", tool_call, methods=["POST"]),
        Route("/agent/v1/projects/{project_id}/upload/{filename}", upload, methods=["PUT"]),
        Route("/agent/v1/projects/{project_id}/files/{kind}/{name}", download, methods=["GET"]),
        Route("/api/agent-keys", keys_list, methods=["GET"]),
        Route("/api/agent-keys", keys_create, methods=["POST"]),
        Route("/api/agent-keys/{key_id}/revoke", keys_revoke, methods=["POST"]),
    ]
