"""The loopback door between a running Verdell and the tools of one execution.

A command line tool is a separate program, so it cannot call Verdell's services directly. It is given a token that
names one execution. Through it, it can list and call exactly the Verdell tools that execution's grant allows, and its
pre-tool hook can ask whether a tool call may proceed. The answer comes from the same bridge gate the in-process
runtime uses, so a grant, a folder boundary or a consequential-command rule means the same thing for every runtime.
"""

from __future__ import annotations

import json
import secrets
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bridge import BRIDGE


@dataclass
class Grant:
    execution_id: str
    session_id: str
    #: tool name -> schema, exactly what this execution may call.
    tools: dict[str, dict]
    #: ``(tool, args) -> refusal or None`` for the command line tool's own (native) tools.
    gate: object


def _mcp_content(result) -> dict:
    """A Verdell tool result as an MCP tool result. The multimodal envelope becomes image content."""
    if isinstance(result, dict) and result.get("_multimodal"):
        content = []
        for part in result.get("content") or []:
            if part.get("type") == "text":
                content.append({"type": "text", "text": part.get("text", "")})
            elif part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:") and ";base64," in url:
                    header, data = url[5:].split(";base64,", 1)
                    content.append({"type": "image", "mimeType": header, "data": data})
        return {"content": content or [{"type": "text", "text": str(result.get("text_summary", ""))}]}
    text = result if isinstance(result, str) else json.dumps(result, default=str)
    failed = False
    try:
        failed = "error" in json.loads(text)
    except (ValueError, TypeError):
        pass
    return {"content": [{"type": "text", "text": text}], "isError": failed}


class ToolGateway:
    def __init__(self) -> None:
        self._grants: dict[str, Grant] = {}
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        with self._lock:
            if self._server is None:
                self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
                self._server.daemon_threads = True
                threading.Thread(target=self._server.serve_forever, name="verdell-gateway", daemon=True).start()
            return f"http://127.0.0.1:{self._server.server_address[1]}"

    def open(self, grant: Grant) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._grants[token] = grant
        return token

    def close(self, token: str) -> None:
        with self._lock:
            self._grants.pop(token, None)

    def grant(self, token: str) -> Grant | None:
        with self._lock:
            return self._grants.get(token)

    # ── the three questions ──────────────────────────────────────────────────
    def tools(self, grant: Grant) -> dict:
        return {"tools": [{"name": name, "description": schema["description"], "inputSchema": schema["parameters"]}
                          for name, schema in sorted(grant.tools.items())]}

    def call(self, grant: Grant, name: str, arguments: dict) -> dict:
        if name not in grant.tools:
            return _mcp_content({"error": f"{name} is not part of this execution's grant"})
        return _mcp_content(BRIDGE.dispatch(name, arguments, task_id=grant.execution_id,
                                            session_id=grant.session_id))

    def check(self, grant: Grant, tool: str, args: dict) -> dict:
        return {"refused": grant.gate(tool, args) or ""}


def _handler(gateway: ToolGateway):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_POST(self) -> None:
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            grant = gateway.grant(token)
            if grant is None:
                self.send_error(403)
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/tools":
                    reply = gateway.tools(grant)
                elif self.path == "/call":
                    reply = gateway.call(grant, str(body.get("name")), body.get("arguments") or {})
                elif self.path == "/gate":
                    reply = gateway.check(grant, str(body.get("tool")), body.get("args") or {})
                else:
                    self.send_error(404)
                    return
            except Exception as exc:
                self.send_error(500, type(exc).__name__)
                return
            payload = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Handler


GATEWAY = ToolGateway()
