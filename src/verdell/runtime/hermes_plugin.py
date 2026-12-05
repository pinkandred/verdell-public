"""Verdell's Hermes plugin entry point.

Hermes discovers this through its public plugin seam and calls :func:`register` with a plugin
context. It uses only that context (no Hermes imports). It registers:

* the Verdell tools (artifacts, work direction, schedules, Canon, references, crafts): thin handlers
  that route to the Verdell services owning the execution that called them;
* one fast, side-effect-free ``pre_tool_call`` gate for workspace confinement and consequential commands;
* a ``subagent_start`` observer so temporary helper agents inherit their parent execution's gate.

Permissions are structural first: a member only sees the tools its grant's toolset contains. Hooks run
inline (``plugins.hook_callback_timeout: 0``) because concurrent bounded hook calls can fail closed
spuriously (documented upstream issue H-003).
"""

from __future__ import annotations

from ..studio_tools import ALL_TOOL_SCHEMAS
from .bridge import BRIDGE

TOOLSET = "verdell_artifacts"


def register(ctx) -> None:
    for name, schema in ALL_TOOL_SCHEMAS.items():
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=_handler(name),
                          description=schema["description"], emoji="🗂")
    ctx.register_hook("pre_tool_call", _pre_tool_call)
    ctx.register_hook("subagent_start", _subagent_start)


def _handler(name: str):
    def handle(args, **kwargs):
        return BRIDGE.dispatch(name, args, task_id=kwargs.get("task_id"), session_id=kwargs.get("session_id"))
    handle.__name__ = f"verdell_{name}"
    return handle


def _pre_tool_call(tool_name=None, args=None, task_id=None, session_id=None, **_kwargs):
    refusal = BRIDGE.check_tool_call(tool_name or "", args if isinstance(args, dict) else {}, task_id=task_id,
                                     session_id=session_id)
    return {"action": "block", "message": refusal} if refusal else None


def _subagent_start(parent_session_id=None, child_session_id=None, **_kwargs):
    BRIDGE.alias_session(child_session_id, parent_session_id)
