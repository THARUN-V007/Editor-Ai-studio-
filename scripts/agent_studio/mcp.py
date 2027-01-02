"""Model Context Protocol (JSON-RPC 2.0) over the Studio tools; shared by stdio and HTTP. No extra packages."""

from __future__ import annotations

import base64
import json
import traceback
from typing import Any

from .service import GUIDE, TOOLS, Access, Studio, ToolError

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def _tools(access: Access) -> list[dict[str, Any]]:
    return [{"name": name, "description": t["description"], "inputSchema": t["schema"],
             "annotations": {"readOnlyHint": t["scope"] == "read", "destructiveHint": False}}
            for name, t in TOOLS.items() if t["scope"] in access.scopes]


def _call(studio: Studio, access: Access, params: dict[str, Any]) -> dict[str, Any]:
    try:
        result = dict(studio.call(params.get("name", ""), params.get("arguments"), access))
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    jpeg = result.pop("_jpeg", None)
    content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
    if jpeg:
        content.append({"type": "image", "data": base64.b64encode(jpeg).decode(), "mimeType": "image/jpeg"})
    return {"content": content, "isError": False}


def handle(studio: Studio, access: Access, msg: Any) -> dict[str, Any] | None:
    """Answer one JSON-RPC message. Returns None for notifications."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request."}}
    if "id" not in msg or "method" not in msg:
        return None
    method, params = msg["method"], msg.get("params") or {}
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"]}
    try:
        if method == "initialize":
            asked = params.get("protocolVersion")
            reply["result"] = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}},
                               "serverInfo": {"name": "ai-studio-editor", "version": "1.0.0"}, "instructions": GUIDE}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": _tools(access)}
        elif method == "tools/call":
            reply["result"] = _call(studio, access, params)
        else:
            reply["error"] = {"code": -32601, "message": f"Method not found: {method}"}
    except Exception as exc:  # a bug in one tool must not take the server down
        traceback.print_exc()
        reply["error"] = {"code": -32603, "message": f"Internal error: {type(exc).__name__}: {exc}"}
    return reply
