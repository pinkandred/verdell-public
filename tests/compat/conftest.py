"""Verdell ⇄ Hermes compatibility suite: the gate for moving the Hermes pin.

This is the only test package allowed to import Hermes directly. It exercises the upstream seams the
Verdell adapter depends on, against scripted local providers (no inference, no credentials).

The Hermes home is built here, before Hermes is imported, because Hermes reads ``HERMES_HOME``
process-wide. It uses the same Hermes settings Verdell's managed config uses (asserted by
``test_seams.py::test_compat_config_carries_verdell_managed_settings``), plus a probe plugin and a
delegation route that only these tests need.
"""

from __future__ import annotations

import json
import os
import tempfile
import textwrap
from pathlib import Path

import pytest

from verdell.proof.simulation import ScriptedProvider

from . import scripts

WORK = Path(tempfile.mkdtemp(prefix="verdell-compat-"))
HERMES_HOME = WORK / "hermes"
POLICY_FILE = WORK / "policy.json"
PROBE_LOG = WORK / "probe_calls.jsonl"

PROVIDERS = {
    "iris": ScriptedProvider("iris-model", scripts.iris, delay=0.6),
    "milo": ScriptedProvider("milo-model", scripts.milo, delay=0.6),
    "slow": ScriptedProvider("slow-model", scripts.slow),
}

VERDELL_SETTINGS = """plugins:
  enabled: [compat_probe]
  hook_callback_timeout: 0
security:
  allow_lazy_installs: false
tools:
  tool_search:
    enabled: "off"
"""

PROBE_PLUGIN = f'''
import json, pathlib, threading, time
POLICY = pathlib.Path({str(POLICY_FILE)!r})
LOG = pathlib.Path({str(PROBE_LOG)!r})
STEER_TARGETS = {{}}
_lock = threading.Lock()

def _pre(tool_name=None, args=None, task_id=None, session_id=None, **kw):
    policy = json.loads(POLICY.read_text()) if POLICY.exists() else {{}}
    rule = policy.get(task_id or "", {{}})
    if rule.get("slow_hook"):
        time.sleep(0.3)
    if tool_name in rule.get("deny", []):
        return {{"action": "block", "message": f"COMPAT-POLICY: {{tool_name}} denied for {{task_id}}"}}
    if rule.get("steer_on") == tool_name and task_id in STEER_TARGETS:
        STEER_TARGETS[task_id].steer("COMPAT-STEER: use the blue palette")
    return None

def _echo(args, **kwargs):
    with _lock, LOG.open("a") as fh:
        fh.write(json.dumps({{"args": args, "kwargs": sorted(kwargs), "task_id": kwargs.get("task_id"),
                             "session_id": kwargs.get("session_id")}}) + "\\n")
    return json.dumps({{"echo": args.get("text", "")}})

def register(ctx):
    ctx.register_hook("pre_tool_call", _pre)
    ctx.register_tool(name="compat_echo", toolset="compat_probe", handler=_echo,
                      schema={{"name": "compat_echo", "description": "echo", "parameters": {{"type": "object",
                              "properties": {{"text": {{"type": "string"}}}}, "required": ["text"]}}}})
'''


def _build_home() -> None:
    plugin = HERMES_HOME / "plugins" / "compat_probe"
    plugin.mkdir(parents=True, exist_ok=True)
    (plugin / "plugin.yaml").write_text("name: compat_probe\nversion: 0.0.1\nhooks:\n  - pre_tool_call\n")
    (plugin / "__init__.py").write_text(PROBE_PLUGIN)
    (HERMES_HOME / "config.yaml").write_text(VERDELL_SETTINGS + textwrap.dedent(f"""
        delegation:
          provider: custom
          base_url: {PROVIDERS['milo'].base_url}
          api_key: sim-key-milo
          model: milo-model
          max_iterations: 8
        """))


_build_home()
for key in [k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN")) or k.startswith(("OPENAI", "ANTHROPIC", "OPENROUTER"))]:
    os.environ.pop(key, None)
os.environ["HERMES_HOME"] = str(HERMES_HOME)

import model_tools  # noqa: E402,F401  (plugin discovery)
from hermes_state import SessionDB  # noqa: E402


@pytest.fixture(scope="session")
def session_db():
    return SessionDB(db_path=HERMES_HOME / "state.db")


@pytest.fixture(scope="session")
def providers():
    return PROVIDERS


@pytest.fixture()
def workspace(tmp_path):
    return tmp_path


@pytest.fixture()
def policy():
    def set_policy(rules: dict) -> None:
        POLICY_FILE.write_text(json.dumps(rules))
    yield set_policy
    POLICY_FILE.write_text("{}")


def make_agent(provider: ScriptedProvider, model: str, toolsets, session_db, session_id: str, **kwargs):
    from run_agent import AIAgent
    return AIAgent(base_url=provider.base_url, api_key=f"sim-key-{model}", provider="custom", model=model,
                   enabled_toolsets=list(toolsets), quiet_mode=True, skip_context_files=True, skip_memory=True,
                   skip_background_review=True, save_trajectories=False, max_iterations=10,
                   session_db=session_db, session_id=session_id, **kwargs)
