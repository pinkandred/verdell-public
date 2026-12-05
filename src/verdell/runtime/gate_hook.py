"""The pre-tool-use hook ``claude`` and ``agy`` run before every tool: it asks Verdell and fails closed.

Usage: ``gate_hook.py claude|agy`` with the hook payload on stdin. Standard library only.
"""

from __future__ import annotations

import json
import sys
import urllib.request


def main(argv: list[str]) -> None:
    style, gateway, token = argv[1], argv[2], argv[3]
    try:
        payload = json.loads(sys.stdin.read())
        if style == "claude":
            tool, args = payload.get("tool_name") or "", payload.get("tool_input") or {}
        else:
            call = payload.get("toolCall") or {}
            tool, args = call.get("name") or "", call.get("args") or {}
        request = urllib.request.Request(
            gateway + "/gate", data=json.dumps({"tool": tool, "args": args}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=20) as response:
            refused = json.loads(response.read().decode()).get("refused") or ""
    except Exception as exc:  # no answer from Verdell is a refusal, never a pass
        refused = f"Verdell could not check this tool call ({type(exc).__name__})."
    if style == "claude":
        output = {"hookEventName": "PreToolUse", "permissionDecision": "deny" if refused else "allow"}
        if refused:
            output["permissionDecisionReason"] = refused
        print(json.dumps({"hookSpecificOutput": output}))
    else:
        print(json.dumps({"decision": "deny", "reason": refused} if refused else {"decision": "allow"}))


if __name__ == "__main__":
    main(sys.argv)
