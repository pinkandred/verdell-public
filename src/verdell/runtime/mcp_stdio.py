"""Verdell's MCP server, as the command line tools see it.

``claude``, ``codex`` and ``agy`` each start this file as a stdio MCP server. It holds no meaning of its own: every
tool list and tool call goes to the running Verdell application over a loopback port, with a token that names one
execution. Verdell decides what that execution may see and do (see :mod:`verdell.runtime.gateway`).

Standard library only, so it starts under any Python and from any working folder.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

PROTOCOL = "2025-06-18"


def ask(path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        os.environ["VERDELL_GATEWAY"] + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["VERDELL_TOKEN"]})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=3600) as response:
        return json.loads(response.read().decode())


def handle(method: str, params: dict) -> dict | None:
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {}},
                "serverInfo": {"name": "verdell", "version": "1"}}
    if method == "tools/list":
        return {"tools": ask("/tools", {})["tools"]}
    if method == "tools/call":
        return ask("/call", {"name": params.get("name"), "arguments": params.get("arguments") or {}})
    if method == "ping":
        return {}
    return None


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message or "method" not in message:
            continue  # a notification, or a reply to nothing we asked
        reply: dict = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            result = handle(message["method"], message.get("params") or {})
            if result is None:
                reply["error"] = {"code": -32601, "message": "method not found"}
            else:
                reply["result"] = result
        except Exception as exc:  # the tool server must answer, never die
            reply["error"] = {"code": -32000, "message": f"Verdell is not reachable: {type(exc).__name__}"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
