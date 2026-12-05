"""Scripted provider behaviours for the compatibility suite (decided from request content only)."""

from __future__ import annotations

import json

from verdell.proof.simulation import message_text, text, tool_call


def all_text(request: dict) -> str:
    parts = []
    for m in request.get("messages", []):
        parts.append(message_text(m))
        parts += [json.dumps(tc) for tc in m.get("tool_calls") or []]
    return "\n".join(parts)


def tool_rows(request: dict) -> list[str]:
    return [message_text(m) for m in request.get("messages", []) if m.get("role") == "tool"]


def last_role(request: dict) -> str:
    messages = request.get("messages", [])
    return messages[-1].get("role", "") if messages else ""


def iris(request: dict) -> dict:
    t = all_text(request)
    if not request.get("tools") and "COMPAT" not in t:
        return text("title")
    if "COMPAT-STEER-RUN" in t:
        if last_role(request) == "user" and "COMPAT-STEER: use" not in t:
            return tool_call("read_file", {"path": "brief.txt"}, "steer_read")
        return text("steered design done")
    if "COMPAT-DELEGATE-LONG" in t:
        if not tool_rows(request):
            return tool_call("delegate_task", {"goal": "CHILD-LONG: an extremely long survey"}, "deleg_long")
        return text("parent done")
    if "COMPAT-DELEGATE" in t:
        if not tool_rows(request):
            return tool_call("delegate_task", {"goal": "CHILD-GOAL: critique the sketch"}, "deleg_1")
        return text("parent received handle")
    if "COMPAT-RESUME" in t:
        return text("resumed with history" if "COMPAT-ARTIFACT" in t else "NO HISTORY")
    if "COMPAT-ECHO" in t:
        return tool_call("compat_echo", {"text": "hello"}, "echo_1") if not tool_rows(request) else text("echoed")
    if "COMPAT-IRIS" in t:
        if not tool_rows(request):
            return tool_call("write_file", {"path": "sketch.md", "content": "COMPAT-ARTIFACT moth\n"}, "iris_write")
        return text("iris wrote the sketch")
    return text("unscripted")


def milo(request: dict) -> dict:
    t = all_text(request)
    if "CHILD-LONG" in t:
        return text(" ".join(["survey"] * 40), stream_delay=0.4)
    if "CHILD-GOAL" in t:
        return text("CHILD-CRITIQUE: wings need a clearer silhouette")
    if not request.get("tools") and "COMPAT" not in t:
        return text("title")
    if "COMPAT-RO" in t:
        n = len(tool_rows(request))
        if n == 0:
            return tool_call("read_file", {"path": "ref.txt"}, "ro_read")
        if n == 1:
            return tool_call("write_file", {"path": "ro_out.md", "content": "no"}, "ro_write")
        return text("read-only respected")
    if "COMPAT-MILO" in t:
        n = len(tool_rows(request))
        if n == 0:
            return tool_call("write_file", {"path": "milo.md", "content": "blocked"}, "milo_write")
        if n == 1:
            return tool_call("terminal", {"command": "echo nope > shell.txt"}, "milo_term")
        return text("milo accepted restrictions")
    return text("unscripted")


def slow(request: dict) -> dict:
    t = all_text(request)
    if not request.get("tools") and "COMPAT" not in t:
        return text("title")
    if "COMPAT-HUMAN: moon" in t:
        return text("moon description complete")
    return text("COMPAT " + " ".join(["lorem"] * 40), stream_delay=0.3)
