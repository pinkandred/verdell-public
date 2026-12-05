"""Hermes runtime behaviours Verdell relies on (promoted from the 2026-09-13 smoke evidence, S1–S7)."""

from __future__ import annotations

import json
import threading
import time

import pytest

from .conftest import PROBE_LOG, make_agent
from .scripts import tool_rows


def _run_threads(*targets):
    threads = [threading.Thread(target=t) for t in targets]
    [t.start() for t in threads]
    [t.join(120) for t in threads]


def _toolset(name: str, tools: list[str]) -> str:
    import toolsets
    toolsets.create_custom_toolset(name, name, tools=tools)
    return name


def test_concurrent_executions_keep_routes_toolsets_workspaces_and_transcripts_apart(providers, session_db, tmp_path, policy):
    """S1: two agents at once, each on its own provider/model, own structural toolset, own cwd."""
    from tools.terminal_tool import clear_task_env_overrides, register_task_env_overrides
    iris_ws, milo_ws = tmp_path / "iris", tmp_path / "milo"
    iris_ws.mkdir(), milo_ws.mkdir()
    register_task_env_overrides("t-iris", {"cwd": str(iris_ws)})
    register_task_env_overrides("t-milo", {"cwd": str(milo_ws)})
    policy({"t-milo": {"deny": ["write_file"]}})
    providers["iris"].requests.clear(), providers["milo"].requests.clear()
    providers["iris"].windows.clear(), providers["milo"].windows.clear()
    iris = make_agent(providers["iris"], "iris-model", [_toolset("c-iris", ["read_file", "write_file"])], session_db, "c-s1-iris")
    milo = make_agent(providers["milo"], "milo-model", [_toolset("c-milo", ["read_file", "write_file"])], session_db, "c-s1-milo")
    out = {}
    _run_threads(lambda: out.update(iris=iris.run_conversation("COMPAT-IRIS sketch", task_id="t-iris")),
                 lambda: out.update(milo=milo.run_conversation("COMPAT-MILO try", task_id="t-milo")))
    clear_task_env_overrides("t-iris"), clear_task_env_overrides("t-milo")
    assert out["iris"]["completed"] and out["milo"]["completed"]
    assert {r.get("model") for r in providers["iris"].chat_requests()} == {"iris-model"}
    assert {r.get("model") for r in providers["milo"].chat_requests()} == {"milo-model"}
    assert any(a0 < b1 and b0 < a1 for a0, a1 in providers["iris"].windows for b0, b1 in providers["milo"].windows)
    first_iris = next(r for r in providers["iris"].chat_requests() if r.get("tools"))
    assert sorted(t["function"]["name"] for t in first_iris["tools"]) == ["read_file", "write_file"]
    assert (iris_ws / "sketch.md").read_text().startswith("COMPAT-ARTIFACT")
    milo_rows = [c for r in providers["milo"].chat_requests() for c in tool_rows(r)]
    assert any("COMPAT-POLICY: write_file denied for t-milo" in c for c in milo_rows)
    assert any("terminal" in c and "does not exist" in c for c in milo_rows)
    assert not (milo_ws / "milo.md").exists() and not (milo_ws / "shell.txt").exists()
    for sid, model in (("c-s1-iris", "iris-model"), ("c-s1-milo", "milo-model")):
        roles = [m["role"] for m in session_db.get_messages(sid)]
        assert roles[0] == "user" and "tool" in roles and roles[-1] == "assistant"
        assert session_db.get_session(sid)["model"] == model
    iris.close(), milo.close()


def test_inline_pre_tool_call_hook_has_no_spurious_blocks_under_concurrency(policy):
    """The H-003 workaround Verdell depends on (hook_callback_timeout: 0)."""
    from hermes_cli.plugins import _dispatch_pre_tool_call_hooks
    policy({"t-a": {"slow_hook": True}, "t-b": {"slow_hook": True}})
    results = {}
    _run_threads(lambda: results.update(a=_dispatch_pre_tool_call_hooks("read_file", {"path": "x"}, task_id="t-a", session_id="s")),
                 lambda: results.update(b=_dispatch_pre_tool_call_hooks("read_file", {"path": "x"}, task_id="t-b", session_id="s")))
    assert results == {"a": (None, None), "b": (None, None)}


def test_plugin_tool_handler_receives_task_and_session_ids(providers, session_db):
    """Verdell binds artifact tool calls to executions through these kwargs."""
    PROBE_LOG.unlink(missing_ok=True)
    agent = make_agent(providers["iris"], "iris-model", [_toolset("c-echo", ["compat_echo"])], session_db, "c-echo-session")
    started = []
    agent.tool_start_callback = lambda call_id, name, args, *rest: started.append((call_id, name))
    result = agent.run_conversation("COMPAT-ECHO please", task_id="t-echo")
    agent.close()
    assert result["completed"]
    call = json.loads(PROBE_LOG.read_text().splitlines()[-1])
    assert (call["task_id"], call["session_id"]) == ("t-echo", "c-echo-session")
    assert ("echo_1", "compat_echo") in started
    first = next(r for r in providers["iris"].chat_requests() if "COMPAT-ECHO" in json.dumps(r) and r.get("tools"))
    assert [t["function"]["name"] for t in first["tools"]] == ["compat_echo"], "plugin tool must be presented directly"


def test_resume_from_session_db_carries_history_without_duplication(providers, session_db, tmp_path):
    """S2."""
    from tools.terminal_tool import register_task_env_overrides
    register_task_env_overrides("t-res", {"cwd": str(tmp_path)})
    first = make_agent(providers["iris"], "iris-model", [_toolset("c-res", ["write_file"])], session_db, "c-resume")
    assert first.run_conversation("COMPAT-IRIS sketch", task_id="t-res")["completed"]
    first.close()
    before = len(session_db.get_messages("c-resume"))
    second = make_agent(providers["iris"], "iris-model", [_toolset("c-res", ["write_file"])], session_db, "c-resume")
    result = second.run_conversation("COMPAT-RESUME continue", task_id="t-res",
                                     conversation_history=session_db.get_messages_as_conversation("c-resume"))
    second.close()
    assert result["final_response"] == "resumed with history"
    assert len(session_db.get_messages("c-resume")) == before + 2


def test_hard_interrupt_stops_generation_and_session_resumes(providers, session_db):
    """S4: control-plane stop mid-stream, then continue the same session."""
    agent = make_agent(providers["slow"], "slow-model", [_toolset("c-none", ["read_file"])], session_db, "c-interrupt")
    box = {}
    thread = threading.Thread(target=lambda: box.update(r=agent.run_conversation("COMPAT long text", task_id="t-int")))
    started = time.monotonic()
    thread.start()
    time.sleep(1.5)
    agent.hard_interrupt(tool_reason="verdell control: test")
    thread.join(30)
    assert not thread.is_alive() and time.monotonic() - started < 8
    assert box["r"]["interrupted"]
    agent.clear_interrupt()
    result = agent.run_conversation("COMPAT-HUMAN: moon", task_id="t-int",
                                    conversation_history=session_db.get_messages_as_conversation("c-interrupt"))
    agent.close()
    assert result["completed"] and result["final_response"] == "moon description complete"


def test_steer_is_delivered_as_a_user_row_after_the_tool_result(providers, session_db, tmp_path, policy):
    """S5: data-plane direction reaches a running execution without stopping it."""
    import sys
    from tools.terminal_tool import register_task_env_overrides
    (tmp_path / "brief.txt").write_text("COMPAT brief")
    register_task_env_overrides("t-steer", {"cwd": str(tmp_path)})
    policy({"t-steer": {"steer_on": "read_file"}})
    agent = make_agent(providers["iris"], "iris-model", [_toolset("c-read", ["read_file"])], session_db, "c-steer")
    probe = next(m for name, m in sys.modules.items() if name.endswith("compat_probe"))
    probe.STEER_TARGETS["t-steer"] = agent
    result = agent.run_conversation("COMPAT-STEER-RUN read then design", task_id="t-steer")
    agent.close()
    assert result["completed"]
    rows = session_db.get_messages("c-steer")
    index = next(i for i, r in enumerate(rows) if "COMPAT-STEER: use the blue palette" in str(r["content"]))
    assert rows[index]["role"] == "user" and rows[index - 1]["role"] == "tool"


def test_tool_start_callback_reports_the_executed_tool_after_repair(providers, session_db, tmp_path):
    """H-004 and S7: grants are structural; provenance must use the executed name the callback reports."""
    import toolsets
    from tools.terminal_tool import register_task_env_overrides
    (tmp_path / "ref.txt").write_text("COMPAT reference")
    register_task_env_overrides("t-ro", {"cwd": str(tmp_path)})
    toolsets.create_custom_toolset("c-readonly", "ro", tools=["read_file", "search_files"])
    agent = make_agent(providers["milo"], "milo-model", ["c-readonly"], session_db, "c-readonly-session")
    started = []
    agent.tool_start_callback = lambda call_id, name, args, *rest: started.append(name)
    result = agent.run_conversation("COMPAT-RO read then write", task_id="t-ro")
    agent.close()
    executed = [r["tool_name"] for r in session_db.get_messages("c-readonly-session") if r["role"] == "tool"]
    assert result["completed"]
    assert "write_file" not in executed and "write_file" not in started and not (tmp_path / "ro_out.md").exists()
    assert started == [n for n in executed if n]


def test_top_level_delegation_is_async_and_routed_by_delegation_config(providers, session_db):
    """H-005 contract: handle now, batch-shaped completion event on the shared queue, durable ledger record."""
    from tools.async_delegation import get_durable_delegation
    from tools.process_registry import process_registry
    providers["iris"].requests.clear()
    parent = make_agent(providers["iris"], "iris-model", [_toolset("c-deleg", ["delegate_task"])], session_db, "c-deleg")
    assert parent.run_conversation("COMPAT-DELEGATE please", task_id="t-deleg")["completed"]
    handle = next(json.loads(c) for r in providers["iris"].chat_requests() for c in tool_rows(r) if "delegation_id" in c)
    assert (handle["status"], handle["mode"]) == ("dispatched", "background")
    event, deadline = None, time.monotonic() + 30
    while event is None and time.monotonic() < deadline:
        try:
            candidate = process_registry.completion_queue.get(timeout=0.5)
        except Exception:
            continue
        if candidate.get("delegation_id") == handle["delegation_id"]:
            event = candidate
    assert event and event["type"] == "async_delegation" and event["status"] == "completed"
    assert any("CHILD-CRITIQUE" in str(r.get("summary")) for r in event.get("results") or [])
    assert event["model"] == "milo-model" or any(r.get("model") == "milo-model" for r in event.get("results") or [])
    assert get_durable_delegation(handle["delegation_id"])
    parent.close()


def test_background_child_is_cancelled_by_subagent_interrupt_not_parent_interrupt(providers, session_db):
    """S6."""
    from tools.delegate_tool_registry import interrupt_subagent, list_active_subagents
    parent = make_agent(providers["iris"], "iris-model", [_toolset("c-deleg", ["delegate_task"])], session_db, "c-cancel")
    assert parent.run_conversation("COMPAT-DELEGATE-LONG please", task_id="t-cancel")["completed"]
    deadline = time.monotonic() + 20
    while not list_active_subagents() and time.monotonic() < deadline:
        time.sleep(0.1)
    children = list_active_subagents()
    assert children
    parent.interrupt("stop")
    time.sleep(1.0)
    assert list_active_subagents(), "parent interrupt after its turn ended does not reach a background child"
    parent.clear_interrupt()
    assert all(interrupt_subagent(c["subagent_id"]) for c in children)
    deadline = time.monotonic() + 10
    while list_active_subagents() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not list_active_subagents()
    parent.close()
