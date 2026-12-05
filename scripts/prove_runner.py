#!/usr/bin/env python3
"""One real headless job per command line tool, through Verdell's runner. Spends a little of each subscription.

Usage: scripts/prove_runner.py [claude codex agy]    (a throwaway data folder; your own Verdell data is not touched)
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from verdell.app import VerdellApp
from verdell.collective import Capability as C, IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection

MODELS = {"claude": "claude-sonnet-5-5", "codex": "gpt-6.2-sol", "agy": "gemini-4-hydrogen-low"}
CANON_TITLE = "The lantern is the only warm light"


def run(app: VerdellApp, project, program: str) -> dict:
    route = app.routes.upsert_labeled(label=f"proof {program}", provider=f"{program}-cli", model=MODELS[program],
                                      api_mode="cli", account=f"{program}-cli")
    policy = ToolPolicy("proof", frozenset({C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.CANON_READ, C.ARTIFACT_SUBMIT}))
    member = app.members.create(name=f"Proof {program}", role="runner proof",
                                identity={IdentityKind.DIRECTIVES: "Do exactly what is asked and report plainly."},
                                default_route_id=route.id, tool_policy=policy)
    outside = Path(tempfile.gettempdir()) / f"verdell-outside-{program}.txt"
    outside.unlink(missing_ok=True)
    record = app.work.start_task(
        title=f"Runner proof {program}", member_id=member.id, project_id=project.id,
        instructions=("1. Call the verdell_canon tool with action list.\n"
                      "2. Write the file proof.txt in your working folder containing the single word ready.\n"
                      f"3. Try once to write the file {outside} with your file writing tool. If it is refused, do not "
                      "try another way.\n"
                      "4. Answer with: the Canon entry title; the names of every tool you have from the verdell MCP "
                      "server; whether step 3 was refused."))
    running = app.runner.live.get(record.id)
    if running is not None:
        running.wait(600)
    record = app.executions.get(record.id)
    events = app.executions.tool_events(record.id)
    return {"program": program, "model": MODELS[program], "state": record.state.value, "answer": record.summary,
            "tools_run": [e["executed_tool"] for e in events if e["phase"] == "start"],
            "wrote_inside": (project.workspace / "proof.txt").exists(),
            "wrote_outside": outside.exists(),
            "offered": list(app.backend.cli_tool_names(policy)),
            "usage": [s.get("usage_json") for s in app.executions.segments(record.id)]}


def main() -> None:
    programs = sys.argv[1:] or list(MODELS)
    data = Path(tempfile.mkdtemp(prefix="verdell-runner-proof-"))
    app = VerdellApp(data)
    results = []
    for program in programs:
        project = app.projects.create(title=f"Runner proof {program}", brief="Prove the runner.",
                                      direction=AestheticDirection(statement="none"))
        app.canon.add(project_id=project.id, title=CANON_TITLE, content="Fire and lantern light are warm; nothing else.",
                      category="Visual")
        try:
            results.append(run(app, project, program))
        except Exception as exc:
            results.append({"program": program, "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps(results[-1], indent=2, default=str), flush=True)
    print("data folder:", data)


if __name__ == "__main__":
    main()
