#!/usr/bin/env python3
"""A stand-in for ``claude -p``: it uses Verdell's real MCP shim and permission hook, and speaks stream-json."""

import json
import os
import shlex
import subprocess
import sys
import time

argv = sys.argv[1:]


def value(flag):
    return argv[argv.index(flag) + 1]


def say(event):
    print(json.dumps(event), flush=True)


message = json.loads(sys.stdin.readline())["message"]["content"][-1]["text"]
server = json.load(open(value("--mcp-config")))["mcpServers"]["verdell"]
hook = shlex.split(json.load(open(value("--settings")))["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
session = value("--resume") if "--resume" in argv else value("--session-id")
shim = subprocess.Popen([server["command"], *server["args"]], env={**os.environ, **server["env"]}, text=True,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)
calls = iter(range(1, 100))


def mcp(method, params):
    shim.stdin.write(json.dumps({"jsonrpc": "2.0", "id": next(calls), "method": method, "params": params}) + "\n")
    shim.stdin.flush()
    return json.loads(shim.stdout.readline())["result"]


def gate(tool, args):
    done = subprocess.run(hook, input=json.dumps({"tool_name": tool, "tool_input": args}), capture_output=True,
                          text=True, check=True)
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"]


def use(call_id, name, args):
    if "NOHOOK" not in message:
        assert gate(name, args) == "allow"  # the real program asks its hook before every tool
    say({"type": "assistant", "session_id": session,
         "message": {"content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}]}})
    say({"type": "user", "session_id": session,
         "message": {"content": [{"type": "tool_result", "tool_use_id": call_id}]}})


say({"type": "system", "subtype": "init", "session_id": session, "model": value("--model"), "tools": []})
if "SLEEP" in message:
    time.sleep(60)
mcp("initialize", {})
report = {"tools": [t["name"] for t in mcp("tools/list", {})["tools"]]}
if report["tools"]:
    report["canon"] = mcp("tools/call", {"name": "verdell_canon", "arguments": {"action": "list"}})["content"][0]["text"]
    use("t1", "mcp__verdell__verdell_canon", {"action": "list"})
    report["ungranted"] = mcp("tools/call", {"name": "verdell_work", "arguments": {"action": "status"}})["isError"]
report["gate"] = {
    "inside": gate("Write", {"file_path": os.path.join(os.getcwd(), "ok.txt")}),
    "outside": gate("Write", {"file_path": "/etc/verdell-should-not"}),
    "shell": gate("Bash", {"command": "ls"}),
    "unknown": gate("SomethingNew", {}),
}
report["api_key_visible"] = "ANTHROPIC_API_KEY" in os.environ
report["resumed"] = "--resume" in argv
shim.stdin.close()
say({"type": "result", "subtype": "success", "session_id": session, "result": json.dumps(report), "num_turns": 1,
     "usage": {"input_tokens": 100, "output_tokens": 20}})
