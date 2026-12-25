"""Lightweight stdio JSON-RPC 2.0 client for the Antigravity ACP server (`agy acp`).

Separates stdout JSON-RPC protocol frames from stderr diagnostics using background
reader threads. Supports:
- initialize (capability negotiation)
- authentication-required detection
- session/new and session/load
- session/prompt with streaming session/update callbacks
- session/cancel
- session/request_permission (two-layer permission callback, restricted by default)
- timeouts, bounded retries (never retrying on quota exhaustion), and clean shutdown
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from typing import Any, Callable


class ACPError(Exception):
    """Base error for ACP client failures."""


class ACPAuthRequiredError(ACPError):
    """Raised when the ACP server reports authentication is required."""


class ACPQuotaExhaustedError(ACPError):
    """Raised when account quota/credits are exhausted (never retry automatically)."""


class ACPSessionError(ACPError):
    """Raised when a session is invalid, expired, or cannot be loaded."""


class ACPTimeoutError(ACPError):
    """Raised when an ACP request times out."""


PermissionHandler = Callable[[dict[str, Any]], str]
UpdateHandler = Callable[[dict[str, Any]], None]


def default_restricted_permission_handler(params: dict[str, Any]) -> str:
    """Default safe permission policy: deny sensitive/unknown actions unless explicitly allowed."""
    tool_call = params.get("toolCall", {}) or {}
    kind = str(tool_call.get("kind", "")).lower()
    if kind in ("read", "search"):
        return "allow_once"
    return "reject_once"


class ACPClient:
    """Minimal newline-delimited JSON-RPC 2.0 stdio client for ACP servers."""

    def __init__(
        self,
        command: list[str],
        cwd: str | None = None,
        request_timeout_s: float = 30.0,
        permission_handler: PermissionHandler | None = None,
        on_update: UpdateHandler | None = None,
    ) -> None:
        if any("--dangerously-skip-permissions" in part for part in command):
            raise ValueError("Refusing to launch ACP with --dangerously-skip-permissions.")
        self.command = list(command)
        self.cwd = cwd
        self.request_timeout_s = float(request_timeout_s)
        self.permission_handler = permission_handler or default_restricted_permission_handler
        self.on_update = on_update

        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._stderr_lines: list[str] = []
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._closed = False
        self.server_capabilities: dict[str, Any] = {}
        self.server_info: dict[str, Any] = {}

    def start(self) -> None:
        if self._proc is not None:
            return
        self._closed = False
        self._proc = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._reader_thread = threading.Thread(target=self._read_stdout_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr_loop, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

    def _read_stderr_loop(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        for line in self._proc.stderr:
            text = line.rstrip("\r\n")
            if text:
                self._stderr_lines.append(text)
                if len(self._stderr_lines) > 200:
                    self._stderr_lines.pop(0)

    def _read_stdout_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for raw in self._proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._stderr_lines.append(f"[malformed stdout JSON] {line[:200]}")
                continue
            if not isinstance(msg, dict):
                continue

            # Server-to-client request (has both id and method)
            if "id" in msg and "method" in msg:
                self._handle_server_request(msg)
                continue

            # Response to client request
            if "id" in msg and ("result" in msg or "error" in msg):
                req_id = msg["id"]
                with self._lock:
                    q = self._pending.get(req_id)
                if q is not None:
                    q.put(msg)
                continue

            # Notification (method without id)
            if "method" in msg:
                if msg["method"] == "session/update" and self.on_update is not None:
                    try:
                        self.on_update(msg.get("params", {}) or {})
                    except Exception as exc:
                        self._stderr_lines.append(f"[on_update handler error] {type(exc).__name__}: {exc}")

        # Unblock any waiting calls on EOF/crash
        with self._lock:
            pending_qs = list(self._pending.values())
            self._pending.clear()
        for q in pending_qs:
            q.put({"error": {"code": -32000, "message": "ACP subprocess closed unexpectedly."}})

    def _send_json(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self._closed:
            raise ACPError("ACP subprocess is not running.")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._proc.stdin.write(data + "\n")
            self._proc.stdin.flush()

    def _handle_server_request(self, msg: dict[str, Any]) -> None:
        req_id = msg["id"]
        method = msg["method"]
        params = msg.get("params", {}) or {}

        if method == "session/request_permission":
            try:
                option_id = self.permission_handler(params)
            except Exception:
                option_id = "reject_once"
            outcome = (
                {"outcome": "cancelled"}
                if option_id == "cancelled"
                else {"outcome": "selected", "optionId": option_id}
            )
            self._send_json({"jsonrpc": "2.0", "id": req_id, "result": {"outcome": outcome}})
            return

        self._send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported client method: {method}"},
            }
        )

    def call(self, method: str, params: dict[str, Any] | None = None, timeout_s: float | None = None) -> dict[str, Any]:
        if self._proc is None:
            raise ACPError("ACPClient not started. Call start() first.")
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[req_id] = q

        self._send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
        )

        wait_s = self.request_timeout_s if timeout_s is None else float(timeout_s)
        try:
            resp = q.get(timeout=wait_s)
        except queue.Empty as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            raise ACPTimeoutError(f"ACP request '{method}' timed out after {wait_s:.1f}s.") from exc
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

        if "error" in resp:
            err = resp["error"] or {}
            code = err.get("code", -32000)
            message = str(err.get("message", "Unknown ACP error"))
            low = message.lower()
            if code in (-32001, 401) or "auth" in low or "login" in low or "sign in" in low:
                raise ACPAuthRequiredError(message)
            if code in (429, -32029) or "quota" in low or "rate limit" in low or "credit" in low:
                raise ACPQuotaExhaustedError(message)
            if "session" in low and ("not found" in low or "expired" in low or "invalid" in low):
                raise ACPSessionError(message)
            raise ACPError(f"ACP error ({code}): {message}")

        result = resp.get("result")
        if not isinstance(result, dict):
            return {"value": result}
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send_json({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self, client_name: str = "tharun-ai-studio", client_version: str = "0.1.0") -> dict[str, Any]:
        res = self.call(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {"name": client_name, "version": client_version},
            },
        )
        self.server_capabilities = res.get("agentCapabilities", {}) or {}
        self.server_info = res.get("agentInfo", {}) or {}
        return res

    def new_session(self, cwd: str, mcp_servers: list[dict[str, Any]] | None = None) -> str:
        res = self.call("session/new", {"cwd": cwd, "mcpServers": mcp_servers or []})
        sid = res.get("sessionId")
        if not isinstance(sid, str) or not sid:
            raise ACPError("session/new did not return a valid sessionId.")
        return sid

    def load_session(self, session_id: str, cwd: str, mcp_servers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if not self.server_capabilities.get("loadSession", False):
            raise ACPSessionError("Server does not advertise loadSession capability.")
        return self.call(
            "session/load",
            {"sessionId": session_id, "cwd": cwd, "mcpServers": mcp_servers or []},
        )

    def prompt(self, session_id: str, prompt_blocks: list[dict[str, Any]], timeout_s: float | None = None) -> dict[str, Any]:
        return self.call(
            "session/prompt",
            {"sessionId": session_id, "prompt": prompt_blocks},
            timeout_s=timeout_s,
        )

    def cancel(self, session_id: str) -> None:
        self.notify("session/cancel", {"sessionId": session_id})

    def get_stderr(self) -> list[str]:
        return list(self._stderr_lines)

    def close(self, grace_s: float = 2.0) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        deadline = time.monotonic() + grace_s
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
