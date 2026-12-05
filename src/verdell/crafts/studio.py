"""The tool behind the four game crafts: handbooks, checks run by code, and who has the Unreal editor.

A check's result is kept with the execution that asked for it, so the review sees what Verdell measured rather than
what a member says was measured.
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import access, attention as att
from . import handbook as _handbook
from .animation.checks import clip_checks
from .asset_3d.checks import asset_checks
from .concept_art.checks import prompt_checks
from .unreal_level.checks import level_checks, licensing_guard

TOOL = "verdell_studio_craft"
#: craft id to its package folder.
PACKAGES = {"unreal_level_builder": "unreal_level", "asset_3d_preparer": "asset_3d", "mocap_animator": "animation",
            "concept_artist": "concept_art"}
COLLECTOR = Path(__file__).with_name("unreal_level") / "collector.py"


class StudioCrafts:
    def __init__(self, app) -> None:
        self.app = app

    # ── what was measured ────────────────────────────────────────────────────
    def results(self, execution_id: str) -> list[dict]:
        return list(self.app.settings.get(f"checks:{execution_id}") or [])

    def report(self, execution_id: str) -> str:
        """The checks Verdell ran for one execution, as a reviewer reads them."""
        lines = []
        for run in self.results(execution_id):
            lines.append(f"{run['action']} of {run['subject']}:")
            lines += [f"- {'PASS' if r['ok'] else 'FAIL'} {r['check']}: {r['found']}" for r in run["results"]]
        return "\n".join(lines)

    def caveats(self, member_id: str, project_id: str) -> tuple[str, ...]:
        """What every grade of this craft's work has to say."""
        return ()

    def _keep(self, binding, action: str, subject: str, results: list[dict]) -> dict:
        runs = self.results(binding.execution_id)
        runs.append({"action": action, "subject": subject, "results": results})
        self.app.settings.put(f"checks:{binding.execution_id}", runs[-20:])
        return {"passed": all(r["ok"] for r in results), "results": results}

    def _file(self, binding, path: str) -> Path:
        """A file the member names, only inside what it may read."""
        decision = access.check_path(path, workspace=binding.workspace,
                                     roots=self.app.work.access.roots(binding.project_id), write=False,
                                     read_outside=False)
        if not path or not decision.allowed:
            raise PermissionError(decision.reason or "name a file inside your workspace")
        raw = Path(path).expanduser()
        target = raw if raw.is_absolute() else Path(binding.workspace) / raw
        if not target.is_file():
            raise ValueError(f"no file at {path}")
        return target

    def _nogen(self, project_id: str) -> list[str]:
        return list(self.app.unreal.settings(project_id).get("nogen_paths") or [])

    def _crafted(self, binding):
        backing = self.app.crafts.backing(binding.member_id, binding.project_id)
        if backing is None or backing.id not in PACKAGES:
            raise PermissionError("this work is not backed by one of the game crafts")
        return backing

    # ── the tool ─────────────────────────────────────────────────────────────
    def handle(self, binding, args: dict) -> dict:
        backing = self._crafted(binding)
        action = str(args.get("action") or "handbook")
        project_id = binding.project_id
        if action == "handbook":
            query = str(args.get("section") or "")
            text = backing.handbook()
            if not query:
                return {"craft": backing.name, "sections": list(_handbook.sections(text)), "handbook": text}
            found = _handbook.section(text, query)
            if found is None:
                raise ValueError(f"no section {query!r}")
            return {"section": found[0], "text": found[1]}
        if action == "editor_status":
            return self.app.unreal.status(project_id)
        if action == "editor_open":
            return self.app.unreal.open(project_id, purpose=f"{backing.name}: {binding.execution_id}",
                                        unattended=True)
        if action == "editor_close":
            return self.app.unreal.close(project_id)
        if action == "level_check":
            return self._level(binding, args)
        if action == "licence_check":
            snapshot = self._snapshot(binding.execution_id)
            camera = str(args.get("camera") or "")
            return self._keep(binding, action, camera, [licensing_guard(snapshot, camera, self._nogen(project_id))])
        if action == "paintover_gate":
            return self._paintover(binding, args)
        if action == "clip_check":
            path = self._file(binding, str(args.get("path") or ""))
            return self._keep(binding, action, path.name, clip_checks(path))
        if action == "asset_check":
            path = self._file(binding, str(args.get("path") or ""))
            return self._keep(binding, action, path.name, asset_checks(
                image=path, sources=args.get("sources") or (), nogen_paths=self._nogen(project_id),
                concept_grade=self._verdell_grade(str(args.get("artifact") or ""))))
        if action == "prompt_check":
            prompt = str(args.get("prompt") or "")
            return self._keep(binding, action, prompt[:60], prompt_checks(
                prompt, kind=str(args.get("kind") or "scene"), sources=args.get("sources") or (),
                nogen_paths=self._nogen(project_id),
                characters=self.app.unreal.settings(project_id).get("characters") or {}))
        raise ValueError(f"unknown action {action!r}")

    def _verdell_grade(self, artifact_id: str) -> str:
        """The letter Verdell gave a concept. A member cannot state its own."""
        if not artifact_id:
            return ""
        for decision in reversed(self.app.review.decisions(artifact_id)):
            if str(decision.reviewer) == "system:verdell":
                return str(((decision.evidence or {}).get("grade") or {}).get("letter") or "")
        return ""

    def _snapshot_path(self, execution_id: str) -> Path:
        return self.app.data_dir / "level_snapshots" / f"{execution_id}.json"

    def _snapshot(self, execution_id: str) -> dict:
        try:
            return json.loads(self._snapshot_path(execution_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("run level_check first: the licensing guard reads what it saw") from None

    def collect(self, project_id: str, out: Path, *, route=(), cameras=()) -> dict:
        """Read the open level into a snapshot. Changes and saves nothing."""
        unreal = self.app.unreal
        if not unreal.port_open(unreal.port(project_id)):
            raise ValueError("the editor is not open: editor_open first")
        holder = unreal.owner(project_id).get("owner")
        if holder not in (None, "verdell"):
            raise PermissionError(f"{holder} has the editor; wait for it to finish")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.unlink(missing_ok=True)
        arguments = {"route": [list(map(float, p)) for p in route], "cameras": [str(c) for c in cameras],
                     "out": str(out)}
        unreal.touch()
        said = unreal.mcp(project_id).python(f"ARGS = {arguments!r}\n" + COLLECTOR.read_text(encoding="utf-8"))
        if not out.is_file():
            raise ValueError(f"the editor did not write the snapshot: {said[:600]}")
        return json.loads(out.read_text(encoding="utf-8"))

    def _level(self, binding, args: dict) -> dict:
        cameras = [str(c) for c in args.get("cameras") or []]
        snapshot = self.collect(binding.project_id, self._snapshot_path(binding.execution_id),
                                route=args.get("route") or (), cameras=cameras)
        return self._keep(binding, "level_check", snapshot.get("level", "the level"),
                          level_checks(snapshot, table=args.get("table") or {}, cameras=cameras))

    def _paintover(self, binding, args: dict) -> dict:
        """The gate: shots that passed the guard go to the director, and nothing further happens without them."""
        cameras = [str(c) for c in args.get("cameras") or []]
        if not cameras:
            raise ValueError("name the cameras whose shots are ready")
        passed = {run["subject"] for run in self.results(binding.execution_id)
                  if run["action"] == "licence_check" and all(r["ok"] for r in run["results"])}
        unchecked = [c for c in cameras if c not in passed]
        if unchecked:
            raise PermissionError(f"the licensing guard has not passed for: {', '.join(unchecked)}")
        item = self.app.attention.raise_item(
            kind=att.DECISION, needs_user=True, project_id=binding.project_id, execution_id=binding.execution_id,
            title="Keyframe paintovers: go or change?",
            detail=str(args.get("note") or "")[:1200] + f"\nShots: {', '.join(cameras)}. Nothing past the paintover "
                                                        "gate happens without your go.",
            dedupe_key=f"paintover:{binding.execution_id}")
        return {"asked": item.title, "stop": "Stop here and hand over what you have. Wait for the director."}
