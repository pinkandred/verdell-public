"""In-process Verdell on the real Hermes runtime with simulation providers.

Hermes reads HERMES_HOME process-wide, so every app in this test process shares one Verdell-managed
Hermes home. Each test still gets its own Verdell data directory (database, content, workspaces).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from verdell.app import VerdellApp

# Crystallization never reaches Google or the web from a test; tests that exercise looking pass a stand-in browser.
os.environ.setdefault("VERDELL_DISABLE_DISCOVERY", "1")

HERMES_HOME = Path(tempfile.mkdtemp(prefix="verdell-int-hermes-"))

for key in [k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN")) or k.startswith(("OPENAI", "ANTHROPIC", "OPENROUTER"))]:
    os.environ.pop(key, None)


@pytest.fixture()
def app(tmp_path) -> VerdellApp:
    return VerdellApp(tmp_path / "verdell", hermes_home=HERMES_HOME).start_runtime()


def hermes_transcript(app: VerdellApp, session_id: str) -> list[dict]:
    return app.backend.transcript(session_id)
