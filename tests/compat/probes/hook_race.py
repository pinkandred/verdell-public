"""H-003 probe, run in its own process: two concurrent allow-all pre_tool_call calls under a chosen config.

Usage: python hook_race.py <workdir> <hook_callback_timeout|default>   → prints one JSON line.
"""

import json
import os
import pathlib
import sys
import textwrap
import threading

work = pathlib.Path(sys.argv[1])
mode = sys.argv[2]
home = work / "hermes"
plugin = home / "plugins" / "slowpolicy"
plugin.mkdir(parents=True, exist_ok=True)
os.environ["HERMES_HOME"] = str(home)
timeout_line = "" if mode == "default" else f"  hook_callback_timeout: {mode}\n"
(home / "config.yaml").write_text("plugins:\n  enabled: [slowpolicy]\n" + timeout_line +
                                  "security:\n  allow_lazy_installs: false\n")
(plugin / "plugin.yaml").write_text("name: slowpolicy\nversion: 0.0.1\nhooks:\n  - pre_tool_call\n")
(plugin / "__init__.py").write_text(textwrap.dedent("""
    import time
    def _pre(tool_name=None, task_id=None, **kw):
        time.sleep(0.3)
        return None
    def register(ctx):
        ctx.register_hook("pre_tool_call", _pre)
"""))

import model_tools  # noqa: E402,F401
from hermes_cli.plugins import _dispatch_pre_tool_call_hooks  # noqa: E402

out = {}


def call(tag):
    block, _ = _dispatch_pre_tool_call_hooks("read_file", {"path": "x"}, task_id=f"exec-{tag}", session_id=f"s-{tag}")
    out[tag] = block


threads = [threading.Thread(target=call, args=(t,)) for t in ("a", "b")]
[t.start() for t in threads]
[t.join() for t in threads]
print(json.dumps({"blocked": sorted(k for k, v in out.items() if v), "messages": out}))
