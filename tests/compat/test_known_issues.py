"""Sentinels for documented upstream Hermes issues (docs/HERMES_COMPATIBILITY.md).

A sentinel that starts failing after a Hermes update means upstream behaviour changed: update the
notes, and delete any Verdell workaround the change makes unnecessary.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROBE = Path(__file__).parent / "probes" / "hook_race.py"


def _race(tmp_path, mode: str) -> dict:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "TZ": "UTC", "PYTHONUTF8": "1"}
    proc = subprocess.run([sys.executable, str(PROBE), str(tmp_path), mode], capture_output=True, text=True,
                          timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.known_upstream_issue
@pytest.mark.xfail(strict=True, reason="H-003: concurrent calls of one pre_tool_call callback fail closed under the default bounded runner")
def test_h003_default_hook_runner_has_no_spurious_blocks(tmp_path):
    assert _race(tmp_path, "default")["blocked"] == []


def test_h003_inline_hook_runner_has_no_spurious_blocks(tmp_path):
    assert _race(tmp_path, "0")["blocked"] == []


@pytest.mark.known_upstream_issue
def test_h001_is_not_run_here():
    """H-001 (unbounded memory in tests/tools/test_local_env_blocklist.py) is a Hermes test-suite bug.
    It is documented, not exercised: running it unconstrained exhausted this workstation's memory."""
    notes = (Path(__file__).resolve().parents[2] / "docs" / "HERMES_COMPATIBILITY.md").read_text()
    assert "H-001" in notes and "read1" in notes
