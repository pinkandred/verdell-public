"""The Godot 2D Gameplay Engineer at work: contract → inspect → envelope → playtest → tune → accept → handoff.

Godot does the running; members edit scenes and scripts with their file tools and the Godot MCP bridge. This service
owns what makes gameplay work *verifiable*: the recorded Playability Contract, static checks, the computed envelope,
reproducible playtests with measured results and running-game evidence filed as artifacts, one-cause tuning runs,
accepted values, and a handoff that leads with evidence and is refused without it.

Storage (``verdell.db``): ``app_gameplay_work`` (one piece of gameplay work: specialist and version, backing member,
model, contract, accepted values, handoff) and ``app_gameplay_runs`` (each playtest: sequence, fps, rendered, change,
metrics, contract evaluation, evidence artifacts).
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from ...artifacts.models import ArtifactContract
from ...ids import new_id
from ...storage import Database
from . import ID, IDENTITY, NAME, VERSION, handbook_section, handbook_sections, handbook_text
from .contract import PlayabilityContract, draft, evaluate
from .envelope import envelope as compute_envelope, gap_verdict
from ..registry import craft, crafts
from . import requirements
from .library import FEEL, MECHANICS, RECIPES, combine_feel, diagnose, feel_words, mechanics_in
from .looking import (FAILED, NO, OPEN as LOOK_OPEN, PASSED, UNCERTAIN, YES, agreement_strip, collision_agreement,
                      normalise, questions_for, verdict_of)
from .playtest import (PlaytestError, SEQUENCES, analyze, assemble_video, evidence_board, framerate_drift, reimport,
                       run_probe, sequence, validate_playtest_request)
from .project_checks import inspect_project, stale_imports

log = logging.getLogger("verdell.gameplay")

_SCHEMA_VERSION = 3
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_gameplay_work (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          specialist TEXT NOT NULL,
          specialist_version TEXT NOT NULL,
          model_json TEXT NOT NULL,
          title TEXT NOT NULL,
          contract_json TEXT NOT NULL,
          recipes_json TEXT NOT NULL,
          accepted_json TEXT NOT NULL,
          status TEXT NOT NULL,
          handoff_json TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_gameplay_work_project_idx ON app_gameplay_work(project_id, updated_at);
        CREATE TABLE IF NOT EXISTS app_gameplay_runs (
          id TEXT PRIMARY KEY,
          work_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          label TEXT NOT NULL,
          sequence TEXT NOT NULL,
          config_json TEXT NOT NULL,
          fps_json TEXT NOT NULL,
          rendered INTEGER NOT NULL,
          change_json TEXT NOT NULL,
          tunables_json TEXT NOT NULL,
          metrics_json TEXT NOT NULL,
          evaluation_json TEXT NOT NULL,
          evidence_json TEXT NOT NULL,
          errors_json TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_gameplay_runs_work_idx ON app_gameplay_runs(work_id, created_at)
    """),
    (2, """
        ALTER TABLE app_gameplay_work ADD COLUMN visual_json TEXT NOT NULL DEFAULT '{}';
        ALTER TABLE app_gameplay_work ADD COLUMN cross_handoffs_json TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE app_gameplay_work ADD COLUMN superseded_by TEXT NOT NULL DEFAULT '';
        ALTER TABLE app_gameplay_work ADD COLUMN closed_reason TEXT NOT NULL DEFAULT ''
    """),
    (3, """
        ALTER TABLE app_gameplay_work ADD COLUMN requirements_json TEXT NOT NULL DEFAULT '{}'
    """),
)

OPEN, HANDED_OFF, BLOCKED = "open", "handed_off", "blocked"
#: A line of work that was replaced, or abandoned, during a run. Its runs and evidence stay; it stops being current.
SUPERSEDED, ABANDONED = "superseded", "abandoned"
AWAITING_CRAFT = "awaiting_craft"
#: Cross-craft handoff lifecycle, in Verdell's usual shape: proposed (recorded, not routable yet) → queued (it is a
#: work piece someone owns) → active (that piece is running) → resolved | rejected | misrouted | superseded.
PROPOSED, QUEUED, ACTIVE_HANDOFF, RESOLVED, REJECTED, MISROUTED, SUPERSEDED_HANDOFF = (
    "proposed", "queued", "active", "resolved", "rejected", "misrouted", "superseded")
#: Statuses that still want someone's attention.
OPEN_HANDOFF = (PROPOSED, QUEUED, ACTIVE_HANDOFF)
OPEN_STATES = (OPEN,)


class GameplayEngineer:
    name = NAME

    def _godot_root(self, binding) -> str:
        return _workspace_godot(binding) or self.app.godot.project_path(_real(binding.project_id))

    def __init__(self, app, db: Database) -> None:
        self.app = app
        self._db = db
        db.migrate("gameplay", _SCHEMA_VERSION, _MIGRATIONS)

    # ── knowledge ────────────────────────────────────────────────────────────
    def handbook(self, section: str = "") -> dict:
        if section:
            found = handbook_section(section)
            if found is None:
                raise ValueError(f"no handbook section {section!r}; sections: {', '.join(handbook_sections())}")
            return {"section": found[0], "text": found[1]}
        return {"specialist": NAME, "version": VERSION, "identity": IDENTITY, "sections": list(handbook_sections()),
                "text": handbook_text()}

    def recipe(self, name: str = "") -> dict:
        if not name:
            return {"recipes": [{"id": r.id, "name": r.name, "when": r.when} for r in RECIPES.values()]}
        wanted = name.strip().lower()
        found = RECIPES.get(wanted) or next((r for r in RECIPES.values() if wanted in r.name.lower()
                                             or r.name.lower().startswith(wanted + ".")), None)
        if found is None:
            raise ValueError(f"no recipe {name!r}; recipes: {', '.join(RECIPES)}")
        return {"id": found.id, "name": found.name, "when": found.when, "steps": list(found.steps),
                "checks": list(found.checks), "evidence": list(found.evidence), "pitfalls": list(found.pitfalls)}

    def vocabulary(self, words: list[str] | str) -> dict:
        names = feel_words(words) if isinstance(words, str) else [w for w in words if w in FEEL] or \
            feel_words(" ".join(words))
        combined = combine_feel(names)
        return {"words": {w: {"means": FEEL[w].means, "hypotheses": FEEL[w].hypotheses, "also": list(FEEL[w].also),
                              "risk": FEEL[w].risk} for w in names},
                "combined_ranges": combined["ranges"], "conflicts": combined["conflicts"],
                "note": "Starting hypotheses in player-relative units (ch = collision height). Test them; do not treat "
                        "them as truths.", "known_words": list(FEEL)}

    def diagnose(self, symptom: str) -> dict:
        found = diagnose(symptom)
        return {"symptom": symptom, "matches": [{"failure": f.symptom, "likely_causes": list(f.causes),
                                                 "diagnose": list(f.diagnose), "repair": list(f.repair)} for f in found]
                or "no catalogued failure matches; describe what the player sees and when"}

    # ── work records ─────────────────────────────────────────────────────────
    def current(self, binding, title: str = "") -> dict | None:
        project_id = _real(binding.project_id)
        if title:
            row = self._db.read_one("SELECT * FROM app_gameplay_work WHERE project_id = ? AND title = ? AND status != ? "
                                    "ORDER BY updated_at DESC LIMIT 1", (project_id, title, SUPERSEDED))
        else:
            row = self._db.read_one("SELECT * FROM app_gameplay_work WHERE execution_id = ? ORDER BY updated_at DESC "
                                    "LIMIT 1", (binding.execution_id,)) or \
                self._db.read_one("SELECT * FROM app_gameplay_work WHERE project_id = ? AND status = ? "
                                  "ORDER BY updated_at DESC LIMIT 1", (project_id, OPEN))
        return _work(row) if row else None

    def work(self, work_id: str) -> dict | None:
        row = self._db.read_one("SELECT * FROM app_gameplay_work WHERE id = ?", (work_id,))
        return _work(row) if row else None

    # ── for another craft receiving a routed handoff ────────────────────────
    def find_handoff_by_piece(self, piece_id: str) -> dict | None:
        """The full structured cross-craft handoff behind a Workbench piece — not just its flattened description.

        Whoever is backed by the target craft starts work with this, not with the piece's plain-text summary: the
        exact geometry, the acceptance criteria, and the evidence that showed the defect.
        """
        if not piece_id:
            return None
        for row in self._db.read("SELECT id FROM app_gameplay_work WHERE cross_handoffs_json LIKE ?",
                                 (f"%{piece_id}%",)):
            work = self.work(row["id"])
            for entry in work["cross_handoffs"]:
                if entry.get("piece_id") == piece_id:
                    return {**entry, "work": work["title"]}
        return None

    def collision_agreement_for(self, binding, title: str) -> dict:
        """Painted-edge vs collision agreement on the most recent rendered capture of a named line of gameplay work
        — for another craft (the Environment Gameplay Artist) checking art against the same room's collision truth,
        without re-deriving the overlay math."""
        work = self._require_work(binding, title)
        return self._agreement(binding, work)

    def _require_work(self, binding, title: str = "") -> dict:
        found = self.current(binding, title)
        if found is None:
            raise LookupError("no gameplay work yet: start with action contract (intent, feel, mechanics)")
        return found

    def contract(self, binding, args: dict) -> dict:
        intent = str(args.get("intent") or "").strip()
        existing = self.current(binding, str(args.get("work") or ""))
        if not intent:
            if existing is None:
                raise ValueError("give the intent (the approved words) to draft a Playability Contract")
            contract = PlayabilityContract.from_dict(existing["contract"])
            return {"work": existing["title"], "contract": contract.as_dict(), "text": contract.text(),
                    "requirements": requirements.describe(existing["requirements"])}
        title = str(args.get("title") or args.get("work") or (existing or {}).get("title") or "Gameplay work").strip()
        # The same piece of work carried on, not a twin: a contract for a title this project already has continues
        # that record — with its runs, its evidence, its looking review and anything it handed to another craft — and
        # reopens it if it had been handed back.
        same = existing if (existing is not None and existing["title"] == title
                            and existing["status"] not in (SUPERSEDED, ABANDONED)) else None
        asked = [m for m in _list(args.get("mechanics"))] or mechanics_in(intent)
        change: dict = {}
        if same is not None:
            inherited = same["requirements"] or requirements.from_mechanics(
                PlayabilityContract.from_dict(same["contract"]).mechanics, source="an earlier contract")
            record, change = requirements.effective(
                inherited, asked, retire=_list(args.get("retire")), reason=str(args.get("retire_reason") or ""),
                by=binding.member_id, needs_approval=self._retirement_needs_chris(binding, same, _list(args.get("retire"))),
                source=f"the contract of {time.strftime('%d %b %Y')}")
            mechanics = requirements.active(record)
        else:
            mechanics = [m for m in asked if m in MECHANICS] or asked
            record = requirements.from_mechanics(mechanics, by=binding.member_id)
        overrides = {**self._inherited_overrides(same), **(args.get("overrides") or {})}
        contract = draft(title=title, intent=intent, mechanics=mechanics,
                         feel=_list(args.get("feel")), overrides=overrides,
                         regions=args.get("regions") or (same or {}).get("contract", {}).get("regions") or {},
                         decision_point=str(args.get("decision_point") or ""),
                         expectations=_list(args.get("expectations")), success=_list(args.get("success")),
                         failure_conditions=_list(args.get("failure_conditions")), drop=_list(args.get("drop")))
        now = time.time()
        route = getattr(binding, "route_snapshot", {}) or {}
        model = {"provider": route.get("provider", "") if isinstance(route, dict) else "",
                 "model": getattr(binding, "actual_model", "") or (route.get("model", "") if isinstance(route, dict) else "")}
        recipes = _list(args.get("recipes"))
        with self._db.transaction() as conn:
            if same is not None:
                conn.execute("UPDATE app_gameplay_work SET contract_json = ?, recipes_json = ?, status = ?, "
                             "requirements_json = ?, updated_at = ? WHERE id = ?",
                             (json.dumps(contract.as_dict()), json.dumps(sorted(set(same["recipes"] + recipes))),
                              OPEN, json.dumps(record), now, same["id"]))
                work_id = same["id"]
            else:
                work_id = new_id("gameplay")
                # A run that starts a different line of work leaves no open record behind: the old one is superseded,
                # with everything it measured and captured kept.
                conn.execute("UPDATE app_gameplay_work SET status = ?, closed_reason = ?, superseded_by = ?, "
                             "updated_at = ? WHERE execution_id = ? AND status = ?",
                             (SUPERSEDED, f"replaced by “{title}” in the same run", work_id, now,
                              binding.execution_id, OPEN))
                conn.execute("INSERT INTO app_gameplay_work VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                             "?, ?, ?, ?, ?)",
                             (work_id, _real(binding.project_id), binding.member_id, binding.execution_id, ID, VERSION,
                              json.dumps(model), title, json.dumps(contract.as_dict()), json.dumps(recipes), "{}", OPEN,
                              "{}", now, now, "{}", "[]", "", "", json.dumps(record)))
        result = {"work": title, "work_id": work_id, "contract": contract.as_dict(), "text": contract.text(),
                  "requirements": requirements.describe(record),
                  "next": "inspect the project and compute the envelope before changing anything"}
        if same is not None:
            result["continued"] = {"runs": len(self.runs(work_id)),
                                   "open_cross_handoffs": [c["target_craft"] for c in same["cross_handoffs"]
                                                           if c.get("status") in OPEN_HANDOFF],
                                   **change,
                                   "note": "Carrying on the work of this name, with everything it already recorded. "
                                           "Requirements it established stay in force unless you retire them "
                                           "explicitly (`retire`, `retire_reason`)."}
            if change.get("retirement_needs_chris"):
                self._ask_about_retirement(binding, work_id, title, change["retirement_needs_chris"],
                                           str(args.get("retire_reason") or ""))
                result["continued"]["note"] += (" Chris has been asked about retiring "
                                                + ", ".join(change["retirement_needs_chris"])
                                                + "; until he answers they are still checked.")
        return result

    def _inherited_overrides(self, same: dict | None) -> dict:
        """Ranges an earlier contract set for this work by hand, so a thinner continuation does not loosen them."""
        if not same:
            return {}
        return {key: spec["range"] for key, spec in (same["contract"].get("measures") or {}).items()
                if spec.get("range") and spec.get("why") == "set for this task"}

    def _retirement_needs_chris(self, binding, work: dict, retire: list[str]) -> bool:
        """Retiring a check on work already handed back materially changes what was approved: under an autonomy that
        confirms starts, Chris decides."""
        if not retire:
            return False
        if not (work.get("handoff") or (work.get("accepted") or {}).get("values")):
            return False
        try:
            return bool(self.app.work.autonomy(_real(binding.project_id)).confirm_starts)
        except Exception:
            return False

    def _ask_about_retirement(self, binding, work_id: str, title: str, mechanics: list[str], reason: str) -> None:
        from ... import attention as att
        labels = ", ".join(MECHANICS.get(m, {}).get("label", m) for m in mechanics)
        self.app.attention.raise_item(
            kind=att.DECISION, needs_user=True, project_id=_real(binding.project_id),
            execution_id=binding.execution_id, dedupe_key=f"gameplay-retire:{work_id}:{','.join(mechanics)}",
            title=f"Stop checking {labels} on “{title}”?",
            detail=(f"{self.app.work.name_of(binding.member_id)} asks to retire {labels} from the validation of "
                    f"“{title}”, which has already been handed back. Reason: {reason or '(none given)'}. Until you "
                    "answer it stays checked."),
            payload={"gameplay_retire": {"work_id": work_id, "mechanics": mechanics, "reason": reason}})

    def retirement_decided(self, item, approve: bool, author: str) -> str:
        """Chris's answer to a proposed retirement."""
        payload = (item.payload or {}).get("gameplay_retire") or {}
        work = self.work(str(payload.get("work_id") or ""))
        if work is None:
            return "That work is gone."
        record = work["requirements"]
        for name in payload.get("mechanics") or []:
            try:
                record = requirements.approve_retirement(record, name, approved=approve, by=author)
            except LookupError:
                continue
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET requirements_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(record), time.time(), work["id"]))
        labels = ", ".join(MECHANICS.get(m, {}).get("label", m) for m in payload.get("mechanics") or [])
        return (f"{labels} will no longer be checked on “{work['title']}”." if approve
                else f"{labels} stays part of what “{work['title']}” is checked for.")

    def requirements_of(self, work: dict) -> dict:
        """The requirements in force, falling back to the contract for work recorded before they were kept."""
        return work["requirements"] or requirements.from_mechanics(
            PlayabilityContract.from_dict(work["contract"]).mechanics, source="its contract")

    def effective_mechanics(self, work: dict) -> list[str]:
        return requirements.active(self.requirements_of(work))

    # ── looking before running ───────────────────────────────────────────────
    def project_root(self, binding) -> Path:
        path = self._godot_root(binding)
        if not path:
            raise LookupError("this project has no Godot project; Chris connects one in the project's settings")
        return Path(path)

    def inspect(self, binding, args: dict) -> dict:
        root = self.project_root(binding)
        expected = _list(args.get("actions")) or None
        result = inspect_project(root, expected_actions=expected)
        work = self.current(binding)
        if work is not None:
            self._note_recipe(work["id"], "inspect")
        return result

    def envelope(self, binding, args: dict) -> dict:
        tunables = args.get("tunables")
        root = None
        if not tunables:
            root = self.project_root(binding)
            scripts = inspect_project(root)["tunables"]
            wanted = str(args.get("script") or "")
            chosen = scripts.get(wanted) if wanted else next((v for k, v in scripts.items()
                                                              if any(n in v for n in ("jump_velocity", "gravity", "run_speed"))), {})
            tunables = chosen or {}
        env = compute_envelope(tunables, player_height=float(args.get("player_height") or 0),
                               player_width=float(args.get("player_width") or 0), roles=args.get("roles") or None)
        if args.get("gap"):
            env["gap"] = gap_verdict(float(args["gap"]), env, player_width=0.0)
        work = self.current(binding)
        if work is not None:
            contract = PlayabilityContract.from_dict(work["contract"])
            env["contract"] = evaluate(contract, _observed(env, {}))
        return env

    # ── playtests ────────────────────────────────────────────────────────────
    def playtest(self, binding, args: dict) -> dict:
        work = self._require_work(binding, str(args.get("work") or ""))
        root = self.project_root(binding)
        contract = PlayabilityContract.from_dict(work["contract"])
        actions = args.get("actions") or {}
        fps_list, name = validate_playtest_request(args)
        if name:
            step_lists = sequence(name, args.get("params") or {}, actions=actions)
        else:
            step_lists = [list(args["steps"])]
        base = {"scene": str(args.get("scene") or ""), "player": str(args.get("player") or ""),
                "watch": args.get("watch") or {}}
        base = {k: v for k, v in base.items() if v}
        # The rate the game ships at is the one reported, rendered and judged; the others only check drift.
        fps_list.sort(key=lambda f: (f != 60, f))
        wants_frames = any(s.get("shot") for steps in step_lists for s in steps)
        render = bool(args.get("render", wants_frames))
        regions = args.get("regions") or contract.regions or None
        label = str(args.get("label") or name or "playtest")
        run_id = new_id("playrun")
        out_root = Path(self.app.data_dir) / "gameplay" / work["id"] / run_id
        # A capture of stale art is a picture of a game nobody is playing: bring the project's imports up to date first.
        stale = stale_imports(root)
        if stale:
            reimport(root)
            stale = [s for s in stale_imports(root)]
        runs, by_fps, errors = [], {}, []
        for index, steps in enumerate(step_lists):
            for fps in fps_list:
                primary = fps == fps_list[0]
                out = out_root / (f"{index:02d}-{fps}hz" if len(step_lists) > 1 or len(fps_list) > 1 else "run")
                config = {**base, "steps": steps}
                if render and primary and args.get("video"):
                    config["video_every"] = 2
                try:
                    telemetry = run_probe(root, config, out, render=render and primary, fps=fps,
                                          timeout=float(args.get("timeout") or 180))
                except PlaytestError as exc:
                    raise PlaytestError(f"{label}: {exc}") from exc
                metrics = analyze(telemetry, actions=actions, regions=regions,
                                  reset_watch=_list(args.get("reset_watch")) or None)
                errors += [e for e in telemetry.get("errors", []) if e not in errors]
                runs.append({"index": index, "fps": fps, "telemetry": telemetry, "metrics": metrics, "out": out})
                if index == 0:
                    by_fps[fps] = metrics
        primary = runs[0]
        metrics = dict(primary["metrics"])
        if len(fps_list) > 1:
            metrics.update(framerate_drift(by_fps))
        if name == "gap_sweep":
            metrics.update(_sweep(runs, args.get("params") or {}))
        inventory = primary["telemetry"].get("inventory") or {}
        env = compute_envelope(inventory.get("tunables") or {}, player_height=metrics.get("player_height_px") or 0,
                               player_width=metrics.get("player_width_px") or 0)
        evaluation = evaluate(contract, _observed(env, metrics))
        evidence = self._file_evidence(binding, work, label, runs, metrics, regions, render=render,
                                       video=bool(args.get("video")))
        change = args.get("change") or {}
        if isinstance(change, str):
            change = {"cause": change}
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_gameplay_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, work["id"], binding.execution_id, label, name or "steps",
                          json.dumps({**base, "params": args.get("params") or {}, "steps": step_lists if not name else []}),
                          json.dumps(fps_list), 1 if evidence.get("rendered") else 0, json.dumps(change),
                          json.dumps(inventory.get("tunables") or {}), json.dumps(_compact(metrics)),
                          json.dumps(evaluation), json.dumps(evidence), json.dumps(errors), now))
            conn.execute("UPDATE app_gameplay_work SET updated_at = ? WHERE id = ?", (now, work["id"]))
        self._note_recipe(work["id"], name or "custom playtest")
        return {"run": label, "run_id": run_id, "sequence": name or "steps", "fps": fps_list,
                **({"stale_imports": stale} if stale else {}),
                "rendered": evidence.get("rendered", False), "render_unavailable": evidence.get("render_unavailable", False),
                "metrics": _summary(metrics), "contract": {"counts": evaluation["counts"], "failed": evaluation["failed"],
                                                           "judge": [r["label"] for r in evaluation["rows"]
                                                                     if r["status"] == "judge"]},
                "script_errors": errors[:8], "evidence": evidence.get("artifacts", []),
                "look": [a["id"] for a in evidence.get("artifacts", []) if a.get("media_type") == "image/png"][:4],
                "note": "Measured mechanics, not feel. Look at the frames before judging readability."}

    def _file_evidence(self, binding, work: dict, label: str, runs: list[dict], metrics: dict, regions, *,
                       render: bool, video: bool) -> dict:
        primary = runs[0]
        telemetry = primary["telemetry"]
        evidence: dict = {"rendered": bool(telemetry.get("rendered")),
                          "render_unavailable": bool(telemetry.get("render_unavailable")), "artifacts": [],
                          "telemetry_path": telemetry.get("telemetry_path", ""),
                          "shots": dict(telemetry.get("shots") or {})}
        shots = telemetry.get("shots") or {}
        board_source = shots.get("board") or next(iter(shots.values()), "")
        for shot_name, path in shots.items():
            if not Path(path).is_file():
                continue
            artifact = self._file(binding, Path(path).read_bytes(), title=f"{work['title']} — {label}: {shot_name}",
                                  media_type="image/png", kind="image", role="screenshot")
            evidence["artifacts"].append({"id": artifact.id, "role": "screenshot", "name": shot_name,
                                          "media_type": "image/png"})
        if board_source and Path(board_source).is_file():
            try:
                board = evidence_board(board_source, telemetry, metrics, regions=regions, title=f"{work['title']} — {label}")
                artifact = self._file(binding, board, title=f"{work['title']} — {label} (evidence board)",
                                      media_type="image/png", kind="image", role="evidence_board")
                evidence["artifacts"].insert(0, {"id": artifact.id, "role": "evidence_board", "media_type": "image/png"})
            except Exception:
                log.exception("could not draw the evidence board for %s", label)
        if video and telemetry.get("video_frames"):
            clip = assemble_video(primary["out"], fps=int(metrics.get("physics_fps") or 60) / 2)
            if clip is not None:
                artifact = self._file(binding, clip.read_bytes(), title=f"{work['title']} — {label} (capture)",
                                      media_type="video/mp4", kind="video", role="capture")
                evidence["artifacts"].append({"id": artifact.id, "role": "capture", "media_type": "video/mp4"})
        return evidence

    def _file(self, binding, data: bytes, *, title: str, media_type: str, kind: str, role: str):
        route = getattr(binding, "route_snapshot", {}) or {}
        artifact = self.app.ledger.record(
            data=data, kind=kind, title=title[:200], media_type=media_type,
            provenance={"project_id": _real(binding.project_id), "member_id": binding.member_id,
                        "execution_id": binding.execution_id,
                        "hermes_session_id": getattr(binding, "session_id", "") or "",
                        "segment_seq": getattr(binding, "segment_seq", 0) or 0, "route": route,
                        "executed_tool": "verdell_gameplay",
                        "contract": getattr(binding, "contract", None) or ArtifactContract(
                            purpose=f"gameplay {role.replace('_', ' ')}", media_type=media_type),
                        "extra": {"actual_model": getattr(binding, "actual_model", "") or "", "craft": ID,
                                  "craft_version": VERSION, "evidence": role}})
        created = getattr(binding, "created_artifact_ids", None)
        if isinstance(created, list):
            created.append(artifact.id)
        return artifact

    def runs(self, work_id: str) -> list[dict]:
        return [_run(r) for r in self._db.read("SELECT * FROM app_gameplay_runs WHERE work_id = ? ORDER BY created_at",
                                               (work_id,))]

    def compare(self, binding, args: dict) -> dict:
        work = self._require_work(binding, str(args.get("work") or ""))
        runs = {r["label"]: r for r in self.runs(work["id"])}
        by_id = {r["id"]: r for r in runs.values()}
        names = _list(args.get("runs"))
        if len(names) != 2:
            raise ValueError("compare needs two runs (labels or run ids); runs so far: " + ", ".join(runs))
        before, after = (by_id.get(n) or runs.get(n) for n in names)
        if before is None or after is None:
            raise LookupError("unknown run; runs so far: " + ", ".join(runs))
        keys = sorted(set(before["metrics"]) | set(after["metrics"]))
        rows = {k: [before["metrics"].get(k), after["metrics"].get(k)] for k in keys
                if isinstance(before["metrics"].get(k, after["metrics"].get(k)), (int, float))
                and before["metrics"].get(k) != after["metrics"].get(k)}
        tunables = {}
        flat_before, flat_after = _flat(before["tunables"]), _flat(after["tunables"])
        for key in sorted(set(flat_before) | set(flat_after)):
            if flat_before.get(key) != flat_after.get(key):
                tunables[key] = [flat_before.get(key), flat_after.get(key)]
        return {"before": before["label"], "after": after["label"], "changed_tunables": tunables,
                "change_recorded": after["change"], "metrics_changed": rows,
                "contract_failures": [len(before["evaluation"].get("failed", [])), len(after["evaluation"].get("failed", []))],
                "one_cause": len(tunables) <= 1 or bool(after["change"].get("justification"))}

    # ── looking at the evidence ──────────────────────────────────────────────
    def evidence_of(self, work_id: str) -> list[dict]:
        """Captured frames worth looking at, newest first: every board, and one frame per capture name."""
        seen, out = set(), []
        for run in reversed(self.runs(work_id)):
            if not run["rendered"]:
                continue
            for item in run["evidence"].get("artifacts", []):
                key = item.get("name") or item.get("role")
                if item.get("role") not in ("evidence_board", "screenshot") or key in seen:
                    continue
                seen.add(key)
                out.append({**item, "run": run["label"], "run_id": run["id"]})
        return out

    def looking(self, binding, args: dict) -> dict:
        """The checklist for this work's mechanics, the captures to answer it from, and what the picture says about
        the collision. The specialist looks with verdell_look, then records with visual_verdict."""
        work = self._require_work(binding, str(args.get("work") or ""))
        contract = PlayabilityContract.from_dict(work["contract"])
        mechanics = self.effective_mechanics(work)
        evidence = self.evidence_of(work["id"])
        if not evidence:
            raise LookupError("no captured frames to look at: run a playtest with shot steps and render first "
                              "(a headless run captures nothing)")
        questions = [{"id": q.id, "question": q.text, "look_at": q.wants, "fixed_by": q.owner}
                     for q in questions_for(mechanics)]
        stale = stale_imports(self.project_root(binding))
        agreement = self._agreement(binding, work)
        hints = [hint for capture in agreement.get("captures", []) for hint in capture.get("hints", [])]
        if hints:
            with self._db.transaction() as conn:
                conn.execute("UPDATE app_gameplay_work SET visual_json = ? WHERE id = ?",
                             (json.dumps({**(work["visual"] or {}), "hints": hints, "hints_at": time.time()}),
                              work["id"]))
        return {"work": work["title"], "mechanics": [MECHANICS[m]["label"] for m in mechanics if m in MECHANICS],
                "requirements": requirements.describe(self.requirements_of(work)),
                "intent": contract.intent, "questions": questions, "evidence": evidence,
                "collision_agreement": agreement,
                **({"stale_imports": stale, "warning": "The project's imported assets no longer match their sources: "
                    "what you captured is not the art the project holds. Run a playtest again (it reimports first) and "
                    "look at the new frames."} if stale else {}),
                "how": "Look at these artifacts with verdell_look (ids or titles; up to four at a time), then record "
                       "every question with verdell_gameplay action visual_verdict: answer yes/no/uncertain, a short "
                       "reason, and the artifact you read it from. Do not answer from the code or from what the scene "
                       "is supposed to look like — answer from the frames. Uncertain is honest: say what further "
                       "capture or human play would settle it.",
                "gate": "A required question answered no stops this work being review-ready. If the cause belongs to "
                        "another craft (art, animation), record it with action cross_handoff — geometry, evidence and "
                        "owner — instead of repainting it yourself."}

    def _agreement(self, binding, work: dict) -> dict:
        """Measure the painted edges against the collision on the most recent captures, and file a strip to look at."""
        for run in reversed(self.runs(work["id"])):
            if not run["rendered"]:
                continue
            telemetry_path = Path(run["evidence"].get("telemetry_path") or "")
            if not telemetry_path.is_file():
                continue
            telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
            recorded = telemetry.get("shots") or run["evidence"].get("shots") or {}
            shots = {name: path for name, path in recorded.items() if Path(path).is_file()}
            if not shots:
                continue
            measured, strips = [], []
            for name, path in list(shots.items())[:4]:
                found = collision_agreement(path, telemetry)
                if not found.get("measured"):
                    continue
                measured.append({"capture": name, "at": found.get("at"), "surfaces": found["surfaces"],
                                 "voids": found["voids"], "hints": found["hints"]})
                if found["hints"] and len(strips) < 2:
                    try:
                        strip = agreement_strip(path, telemetry)
                    except Exception:
                        log.exception("could not draw the agreement strip for %s", name)
                        continue
                    artifact = self._file(binding, strip, title=f"{work['title']} — {name}: collision agreement",
                                          media_type="image/png", kind="image", role="agreement_strip")
                    strips.append({"id": artifact.id, "capture": name})
            if measured:
                return {"measured": True, "run": run["label"], "captures": measured, "strips": strips,
                        "note": "Brightness steps near each collision edge: a hint for your looking, never a verdict. "
                                "Look at the strips."}
        return {"measured": False, "why": "no captured frame could be measured"}

    def visual_verdict(self, binding, args: dict) -> dict:
        """Record the looking: every question, yes/no/uncertain, why, and the frame it was read from."""
        work = self._require_work(binding, str(args.get("work") or ""))
        contract = PlayabilityContract.from_dict(work["contract"])
        required = {q.id: q for q in questions_for(self.effective_mechanics(work))}
        evidence = {item["id"]: item for item in self.evidence_of(work["id"])}
        if not evidence:
            raise LookupError("look at captured frames before recording a visual verdict")
        stale = stale_imports(self.project_root(binding))
        if stale:
            raise ValueError("the game drew stale art in these captures (" + ", ".join(s["source"] for s in stale[:4])
                             + "): reimport by running a playtest again, capture the frames, and look at those. "
                               "Judging a picture the project no longer holds tells no one anything.")
        raw = args.get("answers") or {}
        if isinstance(raw, list):
            raw = {str(item.get("id") or item.get("question") or ""): item for item in raw}
        answers, problems = {}, []
        for key, question in required.items():
            given = raw.get(key)
            if given is None:
                problems.append(f"{key}: unanswered ({question.text})")
                continue
            if not isinstance(given, dict):
                given = {"answer": given}
            answer = normalise(given.get("answer"))
            reason = " ".join(str(given.get("reason") or given.get("why") or "").split())
            ref = str(given.get("evidence") or given.get("artifact") or "").strip()
            if not answer:
                problems.append(f"{key}: answer must be yes, no or uncertain")
                continue
            if len(reason) < 10:
                problems.append(f"{key}: say briefly what you saw (`reason`)")
                continue
            if ref not in evidence:
                problems.append(f"{key}: `evidence` must be one of the captures you looked at: "
                                + ", ".join(list(evidence)[:6]))
                continue
            answers[key] = {"question": question.text, "answer": answer, "reason": reason, "evidence": ref,
                            "capture": evidence[ref].get("name") or evidence[ref].get("role"),
                            # The question suggests who fixes a no; the person looking decides it, because the same
                            # symptom can be a collision shape (ours) or a painting (someone else's).
                            "fixed_by": str(given.get("fixed_by") or question.owner).strip().lower() or question.owner}
        hints = (work["visual"] or {}).get("hints") or []
        edges = answers.get("edges_agree") or {}
        addressed = " ".join(str((raw.get("edges_agree") or {}).get("hints_addressed") or "").split()) \
            if isinstance(raw.get("edges_agree"), dict) else ""
        if hints and edges.get("answer") == YES and len(addressed) < 20:
            problems.append("the measurement disagrees with a yes on edges_agree — " + "; ".join(hints[:3])
                            + ". Look again: answer no or uncertain, or say in `hints_addressed` why the measurement is "
                              "wrong here")
        if problems:
            raise ValueError("the looking review is not complete: " + "; ".join(problems[:8]))
        if addressed:
            answers["edges_agree"]["hints_addressed"] = addressed
        verdict = verdict_of(answers)
        record = {"verdict": verdict, "answers": answers, "hints": hints, "notes": str(args.get("notes") or ""),
                  "by": binding.member_id, "model": getattr(binding, "actual_model", "") or "",
                  "at": time.time(), "evidence_seen": sorted({a["evidence"] for a in answers.values()}),
                  "extra_answers": {k: v for k, v in raw.items() if k not in required}}
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET visual_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(record), time.time(), work["id"]))
        failed = [k for k, a in answers.items() if a["answer"] == NO]
        uncertain = [k for k, a in answers.items() if a["answer"] == UNCERTAIN]
        result = {"work": work["title"], "visual_verdict": verdict, "failed": failed, "uncertain": uncertain,
                  "recorded": len(answers)}
        if failed:
            owners = {answers[k]["fixed_by"] for k in failed}
            result["next"] = ("This work is not review-ready. "
                              + ("Fix what is yours and capture it again. " if "gameplay" in owners else "")
                              + ("Record a cross_handoff for the craft that owns it (geometry, evidence, owner); the "
                                 "handoff then says what it is waiting on." if owners - {"gameplay"} else ""))
        elif uncertain:
            result["next"] = ("Uncertain is honest. Capture what would settle it, or carry it into the handoff as a "
                              "human judgement item (needs_human_play).")
        return result

    # ── work that belongs to another craft ───────────────────────────────────
    def cross_handoff(self, binding, args: dict) -> dict:
        """A defect this craft found but does not own: what is wrong, where exactly, what must become true, the
        evidence, and the craft that owns the fix — by its stable id, never a person's name.

        Verdell resolves which member embodies that craft in this project and turns the handoff into a work piece they
        own. With nobody backed by it, the handoff stays ``proposed`` and says so. ``resolve`` closes one that no
        longer applies — it was fixed, or it turned out to be ours; nothing is deleted.
        """
        work = self._require_work(binding, str(args.get("work") or ""))
        if str(args.get("resolve") or "").strip():
            return self._settle_handoff(binding, work, args)
        target = str(args.get("target_craft") or args.get("craft") or "").strip()
        issue = " ".join(str(args.get("issue") or "").split())
        outcome = " ".join(str(args.get("requested_outcome") or "").split())
        if not target or len(issue) < 20 or len(outcome) < 10:
            raise ValueError("a cross-craft handoff needs `target_craft` (a stable craft id: "
                             + ", ".join(c for c in crafts() if c != ID) + "), `issue` (what is wrong, in play terms) "
                             "and `requested_outcome` (what you are asking for)")
        if target == ID:
            raise ValueError("that is this craft's own work: fix it and capture it again")
        geometry = args.get("geometry") or {}
        acceptance = _list(args.get("acceptance")) or _list(args.get("needed"))
        if not isinstance(geometry, dict) or not geometry or not acceptance:
            raise ValueError("`geometry` (the exact bounds the fix must match, e.g. {\"route\": \"x 560→840, top "
                             "y=504\"}) and `acceptance` (what must become true before this is done) are what make it "
                             "actionable for another craft")
        evidence = [e for e in _list(args.get("evidence")) if e]
        known = {item["id"] for item in self.evidence_of(work["id"])}
        unknown = [e for e in evidence if e not in known]
        if not evidence or unknown:
            raise ValueError("`evidence`: the captured artifact ids that show it"
                             + (f" (not captures of this work: {unknown})" if unknown else ""))
        signature = _signature(target, issue, geometry)
        twin = next((c for c in work["cross_handoffs"]
                     if c.get("signature") == signature and c.get("status") in OPEN_HANDOFF), None)
        if twin is not None:
            return {"work": work["title"], "already_open": twin["id"], "status": twin["status"],
                    "target_craft": twin["target_craft"], "piece": twin.get("piece_id", ""),
                    "note": "This is already open for that craft; it was not recorded twice."}
        try:
            craft_name = craft(target).name
        except LookupError:
            craft_name = target
        entry = {
            "id": new_id("handoff"), "source_craft": ID, "source_craft_version": VERSION, "target_craft": target,
            "target_craft_name": craft_name, "craft": craft_name,  # `craft` is what older records and the UI read
            "issue": issue, "requested_outcome": outcome, "geometry": geometry, "acceptance": acceptance,
            "evidence": evidence, "signature": signature, "blocks_review": bool(args.get("blocks_review", True)),
            "provenance": {"work_id": work["id"], "work": work["title"], "member_id": work["member_id"],
                           "member": self.app.work.name_of(work["member_id"]) if work["member_id"] else "",
                           "execution_id": binding.execution_id, "run": str(args.get("run") or "")},
            "status": PROPOSED, "piece_id": "", "routed_to": "", "at": time.time(), "history": [],
        }
        entry = self._route(entry, _real(binding.project_id))
        self._save_handoffs(work["id"], work["cross_handoffs"] + [entry])
        return {"work": work["title"], "handoff": entry["id"], "target_craft": target, "status": entry["status"],
                **({"piece": entry["piece_id"], "owner": entry["routed_to_name"]} if entry.get("piece_id") else {}),
                **({"pending": entry["pending_reason"]} if entry.get("pending_reason") else {}),
                "note": ("It is now work in the Workshop, owned by the member backed by that craft."
                         if entry["piece_id"] else
                         "Recorded and waiting: Verdell will route it as soon as this project has someone backed by "
                         "that craft. Do not fix it yourself.")}

    def _route(self, entry: dict, project_id: str) -> dict:
        """Resolve the target craft to the project's member backed by it, and make the handoff their work piece."""
        target = entry["target_craft"]
        try:
            wanted = craft(target)
        except LookupError:
            return {**entry, "status": PROPOSED,
                    "pending_reason": f"no craft with the id {target!r} exists in this build"}
        backed = [m for m in self.app.crafts.members(target, project_id)]
        in_project = {m.id for m in self.app.members.list_project(project_id)} if project_id else set()
        candidates = [m for m in backed if not in_project or m in in_project]
        if not candidates:
            return {**entry, "status": PROPOSED,
                    "pending_reason": f"nobody in this project is backed by the {wanted.name}"
                                      + ("" if wanted.built else " (the craft itself is declared, not built yet)")
                                      + "; back a member with it and this becomes their work"}
        if len(candidates) > 1:
            return {**entry, "status": PROPOSED,
                    "pending_reason": f"more than one member is backed by the {wanted.name} here ("
                                      + ", ".join(self.app.work.name_of(m) for m in candidates) + "); Chris chooses"}
        member_id = candidates[0]
        objective = self.app.workbench.current_objective(project_id) if project_id else None
        if objective is None:
            return {**entry, "status": PROPOSED, "routed_to": member_id,
                    "routed_to_name": self.app.work.name_of(member_id),
                    "pending_reason": "this project has no current objective to add the work to"}
        try:
            piece = self.app.workbench.add_piece(
                objective_id=objective.id, title=entry["requested_outcome"][:120], owner_id=member_id,
                description=_piece_description(entry), artifact_expectation="; ".join(entry["acceptance"])[:240])
        except Exception as exc:
            log.exception("could not make a work piece for handoff %s", entry["id"])
            return {**entry, "status": PROPOSED, "pending_reason": f"the work piece could not be made ({exc})"}
        return {**entry, "status": QUEUED, "piece_id": piece.id, "routed_to": member_id,
                "routed_to_name": self.app.work.name_of(member_id), "routed_at": time.time(), "pending_reason": "",
                "history": entry.get("history", []) + [{"at": time.time(), "to": entry["target_craft"],
                                                        "member": member_id, "piece": piece.id, "status": QUEUED}]}

    def route_pending(self, project_id: str, target_craft: str = "") -> list[dict]:
        """Try the handoffs that had nobody to go to — after a member is backed with the craft they need."""
        routed = []
        for row in self._db.read("SELECT id FROM app_gameplay_work WHERE project_id = ? AND status != ?",
                                 (project_id, SUPERSEDED)):
            work = self.work(row["id"])
            entries, changed = [], False
            for entry in work["cross_handoffs"]:
                if entry.get("status") == PROPOSED and (not target_craft or entry.get("target_craft") == target_craft):
                    updated = self._route(entry, project_id)
                    if updated.get("piece_id"):
                        routed.append({"handoff": updated["id"], "work": work["title"], "piece": updated["piece_id"],
                                       "owner": updated["routed_to_name"], "target_craft": updated["target_craft"],
                                       "outcome": updated["requested_outcome"]})
                        changed = True
                    entry = updated
                entries.append(entry)
            if changed:
                self._save_handoffs(work["id"], entries)
        return routed

    def _settle_handoff(self, binding, work: dict, args: dict) -> dict:
        """Close a handoff: done, or misrouted (it was ours after all), or refused. The record keeps that it was sent."""
        wanted = str(args.get("resolve") or "").strip()
        reason = " ".join(str(args.get("reason") or "").split())
        state = str(args.get("state") or RESOLVED)
        if state not in (RESOLVED, MISROUTED, REJECTED, SUPERSEDED_HANDOFF):
            raise ValueError(f"state must be one of {RESOLVED}, {MISROUTED}, {REJECTED}, {SUPERSEDED_HANDOFF}")
        if len(reason) < 10:
            raise ValueError("say what happened (`reason`): a handoff that was sent is part of the record either way")
        entries, found = [], None
        for entry in work["cross_handoffs"]:
            if found is None and entry.get("status") in OPEN_HANDOFF and wanted in (
                    entry.get("id"), entry.get("target_craft"), entry.get("craft"), entry.get("target_craft_name")):
                found = {**entry, "status": state, "resolution": reason, "resolved_at": time.time(),
                         "resolved_by": binding.member_id, "final_owner": str(args.get("final_owner") or
                                                                              (ID if state == MISROUTED else entry.get("target_craft"))),
                         "history": entry.get("history", []) + [{"at": time.time(), "status": state, "reason": reason}]}
                entry = found
            entries.append(entry)
        if found is None:
            raise LookupError("no open cross-craft handoff matches " + wanted)
        if found.get("piece_id"):
            try:
                self.app.workbench.update_piece(found["piece_id"], status="complete" if state == RESOLVED else "blocked",
                                                result=f"{state}: {reason}"[:600])
            except Exception:
                log.info("the work piece for handoff %s could not be updated", found["id"])
        self._save_handoffs(work["id"], entries)
        return {"work": work["title"], "resolved": found["id"], "state": state, "final_owner": found["final_owner"],
                "reason": reason, "still_open": [e["target_craft"] for e in entries if e.get("status") in OPEN_HANDOFF]}

    def piece_finished(self, piece_id: str, status: str) -> None:
        """A routed handoff tracks the Workbench piece it became.

        Completing the piece is not enough when the receiving craft has its own acceptance gate
        (Environment Gameplay Artist): that craft resolves the origin through evaluated acceptance, not through
        the piece turning complete. Other crafts still close here when the piece finishes.
        """
        if not piece_id:
            return
        for row in self._db.read("SELECT id FROM app_gameplay_work WHERE cross_handoffs_json LIKE ?",
                                 (f"%{piece_id}%",)):
            work = self.work(row["id"])
            entries, changed = [], False
            for entry in work["cross_handoffs"]:
                if entry.get("piece_id") == piece_id and entry.get("status") in (QUEUED, ACTIVE_HANDOFF):
                    if status == "complete" and entry.get("target_craft") == "environment_gameplay_artist":
                        entry = {**entry, "status": ACTIVE_HANDOFF,
                                 "history": entry.get("history", []) + [
                                     {"at": time.time(), "status": ACTIVE_HANDOFF, "piece_status": status,
                                      "note": "piece finished; originating handoff waits on the Environment "
                                              "Gameplay Artist's acceptance gate"}]}
                    else:
                        state = RESOLVED if status == "complete" else ACTIVE_HANDOFF
                        entry = {**entry, "status": state,
                                 "resolution": f"the work piece {status}" if state == RESOLVED else entry.get("resolution", ""),
                                 "history": entry.get("history", []) + [{"at": time.time(), "status": state,
                                                                         "piece_status": status}]}
                    changed = True
                entries.append(entry)
            if changed:
                self._save_handoffs(work["id"], entries)

    def _save_handoffs(self, work_id: str, entries: list[dict]) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET cross_handoffs_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(entries), time.time(), work_id))

    def close(self, binding, args: dict) -> dict:
        """Close a line of work that was abandoned or replaced. Nothing is deleted: its runs and evidence stay."""
        work = self._require_work(binding, str(args.get("work") or ""))
        reason = " ".join(str(args.get("reason") or "").split())
        state = str(args.get("state") or ABANDONED)
        if state not in (ABANDONED, SUPERSEDED):
            raise ValueError(f"state must be {ABANDONED} or {SUPERSEDED}")
        if len(reason) < 8:
            raise ValueError("say why (`reason`): the record keeps it")
        self._close(work["id"], state, reason=reason, superseded_by=str(args.get("superseded_by") or ""))
        return {"work": work["title"], "status": state, "reason": reason}

    def _close(self, work_id: str, state: str, *, reason: str, superseded_by: str = "") -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET status = ?, closed_reason = ?, superseded_by = ?, updated_at = ? "
                         "WHERE id = ? AND status = ?", (state, reason, superseded_by, time.time(), work_id, OPEN))

    def close_execution(self, execution_id: str) -> int:
        """When a run ends, a line of work it opened and never played is closed rather than left open for ever."""
        closed = 0
        for row in self._db.read("SELECT id FROM app_gameplay_work WHERE execution_id = ? AND status = ?",
                                 (execution_id, OPEN)):
            if not self.runs(row["id"]):
                self._close(row["id"], ABANDONED, reason="the run ended before any playtest")
                closed += 1
        return closed

    # ── finishing ────────────────────────────────────────────────────────────
    def project_tunables(self, binding) -> dict:
        """Every exported tunable the project holds right now, by plain name (later scripts win on a clash)."""
        try:
            scripts = inspect_project(self.project_root(binding))["tunables"]
        except LookupError:
            return {}
        return {name: value for values in scripts.values() for name, value in values.items()}

    def value_drift(self, binding, accepted: dict) -> list[dict]:
        """Accepted values that are not what the project holds. An accepted value nothing in the project is named
        after (a gap width, an observed metric) is not compared."""
        current = self.project_tunables(binding)
        drift = []
        for key, value in (accepted or {}).items():
            name = str(key).split(".")[-1]
            if name not in current or not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            if abs(float(current[name]) - float(value)) > 1e-6:
                drift.append({"tunable": name, "accepted": value, "in_project": current[name]})
        return drift

    def accept(self, binding, args: dict) -> dict:
        work = self._require_work(binding, str(args.get("work") or ""))
        values = args.get("values") or {}
        if not isinstance(values, dict) or not values:
            raise ValueError("values: the accepted tunables, e.g. {\"gravity\": 1450, \"coyote_time\": 0.1}")
        accepted = {**work["accepted"], "values": {**(work["accepted"].get("values") or {}), **values},
                    "reason": str(args.get("reason") or work["accepted"].get("reason") or ""), "at": time.time()}
        drift = self.value_drift(binding, accepted["values"])
        accepted["drift"] = drift
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET accepted_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(accepted), time.time(), work["id"]))
        result = {"work": work["title"], "accepted": accepted}
        if drift:
            result["drift"] = drift
            result["next"] = ("These accepted values are not what the project holds. Put the project back to the "
                              "accepted values, or accept what you actually left and say why; a handoff whose accepted "
                              "values disagree with the project is refused.")
        return result

    def handoff(self, binding, args: dict) -> dict:
        work = self._require_work(binding, str(args.get("work") or ""))
        runs = self.runs(work["id"])
        blocked = str(args.get("blocked") or "").strip()
        rendered = [r for r in runs if r["rendered"] and any(a.get("role") in ("screenshot", "evidence_board")
                                                             for a in r["evidence"].get("artifacts", []))]
        problems = []
        if not runs:
            problems.append("no playtest has run")
        if not rendered and not blocked:
            problems.append("no rendered running-game evidence (a playtest with shot steps and render); playable work is "
                            "not complete without it — or hand off with blocked and the reason")
        latest = runs[-1] if runs else None
        unsafe = [r["label"] for r in runs[-3:] if r["metrics"].get("surface_on_inside_player")
                  or r["metrics"].get("surface_off_under_player")]
        if not str(args.get("summary") or "").strip():
            problems.append("summary: what the mechanic now does, in play terms")
        visual = work["visual"] or {}
        latest_rendered = max((r["created_at"] for r in runs if r["rendered"]), default=0)
        cross = [c for c in work["cross_handoffs"] if c.get("blocks_review") and c.get("status") in OPEN_HANDOFF]
        if rendered and not visual.get("answers") and not blocked:
            problems.append("the captured evidence has not been looked at: action looking, then visual_verdict")
        elif visual.get("answers") and latest_rendered and visual.get("at", 0) < latest_rendered and not blocked:
            problems.append("the visual verdict is older than the latest captured run: look again at what you captured "
                            "last, then record visual_verdict")
        failed_looks = [(k, a) for k, a in (visual.get("answers") or {}).items() if a["answer"] == NO]
        mine = [k for k, a in failed_looks if a["fixed_by"] == "gameplay"]
        theirs = [k for k, a in failed_looks if a["fixed_by"] != "gameplay"]
        if mine:
            problems.append("the looking review says no to " + ", ".join(mine) + ": that is this craft's to fix. Fix it "
                            "and capture it again")
        if theirs and not cross:
            problems.append("the looking review says no to " + ", ".join(theirs) + ", which another craft owns: record "
                            "a cross_handoff (craft, issue, geometry, evidence) so it is handed over, not ignored")
        drift = self.value_drift(binding, (work["accepted"].get("values") or {}))
        if drift:
            problems.append("the accepted values are not what the project holds ("
                            + "; ".join(f"{d['tunable']}: accepted {d['accepted']}, project has {d['in_project']}"
                                        for d in drift[:6])
                            + "). Put the project back, or accept the values you actually left")
        if problems:
            raise ValueError("handoff refused: " + "; ".join(problems))
        contract = PlayabilityContract.from_dict(work["contract"])
        evaluation = latest["evaluation"] if latest else {}
        combined = self._combined_status(contract, runs)
        evidence = []
        for run in reversed(runs):
            for artifact in run["evidence"].get("artifacts", []):
                if artifact.get("role") in ("evidence_board", "screenshot", "capture") and artifact["id"] not in \
                        (e["id"] for e in evidence):
                    evidence.append({**artifact, "run": run["label"]})
        root = self._godot_root(binding)
        waiting = bool(theirs and cross)
        handoff = {
            "status": BLOCKED if blocked and not rendered else (AWAITING_CRAFT if waiting else HANDED_OFF),
            "review_ready": not waiting and not blocked,
            "blocked": blocked if blocked and not rendered else "",
            "summary": str(args.get("summary")),
            "evidence": evidence[:12],
            "play": {"project": root, "scene": str(args.get("scene") or ""), "controls": str(args.get("controls") or ""),
                     "how": str(args.get("how_to_play") or "Open the project in Godot and run the scene.")},
            "contract": {"text": contract.text(), "status": combined},
            "visual_review": visual,
            "cross_handoffs": work["cross_handoffs"],
            "telemetry": {r["label"]: _summary(r["metrics"]) for r in runs[-6:]},
            "accepted": {**work["accepted"], "verified_against_project": True},
            "mechanic_state": str(args.get("mechanic_state") or ""),
            "changed": _list(args.get("changed")),
            "known_limitations": _list(args.get("known_limitations")),
            "needs_human_play": _list(args.get("needs_human_play")) or [r["label"] for r in combined if r["status"] == "judge"],
            "safe_for_art": _list(args.get("safe_for_art")),
            "provisional": _list(args.get("provisional")),
            "assets": _list(args.get("assets")),
            "implementation": _list(args.get("implementation")),
            "unsafe_runs": unsafe,
            "specialist": {"id": ID, "name": NAME, "version": VERSION},
            "member": self.app.work.name_of(work["member_id"]) if work["member_id"] else "",
            "model": work["model"],
            "recipes": work["recipes"],
            "runs": [{"label": r["label"], "sequence": r["sequence"], "fps": r["fps"], "rendered": r["rendered"],
                      "change": r["change"], "failed": [f["measure"] for f in r["evaluation"].get("failed", [])]}
                     for r in runs],
            "at": time.time(),
        }
        report = _handoff_markdown(work["title"], handoff)
        artifact = self._file(binding, report.encode("utf-8"), title=f"{work['title']} — gameplay handoff",
                              media_type="text/markdown", kind="document", role="handoff")
        handoff["artifact_id"] = artifact.id
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_gameplay_work SET status = ?, handoff_json = ?, updated_at = ? WHERE id = ?",
                         (handoff["status"], json.dumps(handoff), time.time(), work["id"]))
        return {"work": work["title"], "status": handoff["status"], "review_ready": handoff["review_ready"],
                "visual_verdict": visual.get("verdict", ""),
                "cross_handoffs": [{"craft": c["craft"], "issue": c["issue"]} for c in work["cross_handoffs"]],
                "handoff_artifact": artifact.id,
                "evidence_first": [e["id"] for e in evidence[:6]], "contract_status": _counts(combined),
                "needs_human_play": handoff["needs_human_play"],
                "report": "Report the result as a playable outcome: lead with the evidence artifacts and how to play it; "
                          "code is implementation detail."}

    def _combined_status(self, contract: PlayabilityContract, runs: list[dict]) -> list[dict]:
        """Each contract measure's latest measured status across all runs (a sweep, a crossing and a fall each
        measure different things)."""
        rows = {key: {"measure": key, "label": spec.get("label", key), "status": "judge" if spec.get("source") == "judgement"
                      else "unmeasured", "range": spec.get("range")} for key, spec in contract.measures.items()}
        for run in runs:
            for row in run["evaluation"].get("rows", []):
                if row["status"] in ("pass", "fail", "recorded") and row["measure"] in rows:
                    rows[row["measure"]] = {**row, "run": run["label"]}
        return list(rows.values())

    def _note_recipe(self, work_id: str, name: str) -> None:
        row = self._db.read_one("SELECT recipes_json FROM app_gameplay_work WHERE id = ?", (work_id,))
        if row is None:
            return
        used = json.loads(row["recipes_json"])
        if name not in used:
            used.append(name)
            with self._db.transaction() as conn:
                conn.execute("UPDATE app_gameplay_work SET recipes_json = ? WHERE id = ?", (json.dumps(used), work_id))

    # ── views ────────────────────────────────────────────────────────────────
    def project_view(self, project_id: str) -> list[dict]:
        """What Workshop shows: current contract, key accepted values, test status, review evidence."""
        out = []
        for row in self._db.read("SELECT * FROM app_gameplay_work WHERE project_id = ? AND status != ? "
                                 "ORDER BY updated_at DESC LIMIT 4", (project_id, SUPERSEDED)):
            work = _work(row)
            runs = self.runs(work["id"])
            contract = PlayabilityContract.from_dict(work["contract"])
            combined = self._combined_status(contract, runs)
            evidence = (work["handoff"].get("evidence") or [a for r in reversed(runs)
                                                            for a in r["evidence"].get("artifacts", [])
                                                            if a.get("media_type") == "image/png"])[:4]
            visual = work["visual"] or {}
            out.append({"id": work["id"], "title": work["title"], "status": work["status"],
                        "visual": {"verdict": visual.get("verdict", ""),
                                   "failed": [a["question"] for a in (visual.get("answers") or {}).values()
                                              if a["answer"] == NO],
                                   "uncertain": [a["question"] for a in (visual.get("answers") or {}).values()
                                                 if a["answer"] == UNCERTAIN]},
                        "cross_handoffs": [{"craft": c.get("target_craft_name") or c.get("craft", ""),
                                            "craft_id": c.get("target_craft", ""), "issue": c["issue"],
                                            "outcome": c.get("requested_outcome", ""),
                                            "status": c.get("status", PROPOSED), "owner": c.get("routed_to_name", ""),
                                            "pending": c.get("pending_reason", ""), "piece_id": c.get("piece_id", ""),
                                            "evidence": c.get("evidence", [])[:3]}
                                           for c in work["cross_handoffs"] if c.get("status") in OPEN_HANDOFF],
                        "closed_reason": work["closed_reason"],
                        "member": self.app.work.name_of(work["member_id"]) if work["member_id"] else "",
                        "specialist": NAME, "intent": contract.intent, "feel": contract.feel,
                        "mechanics": [MECHANICS[m]["label"] for m in contract.mechanics if m in MECHANICS],
                        "tests": {**_counts(combined), "runs": len(runs),
                                  "rendered": sum(1 for r in runs if r["rendered"])},
                        "failing": [r["label"] for r in combined if r["status"] == "fail"],
                        "accepted": (work["accepted"].get("values") or {}),
                        "evidence": [e["id"] for e in evidence], "updated_at": work["updated_at"]})
        return out


# ── helpers ──────────────────────────────────────────────────────────────────
def _workspace_godot(binding) -> str:
    """The Godot project this run works in: its own workspace when that is a Godot project (a LAB isolated copy), so
    the craft's checks and playtests see the work being done, not the real folder."""
    from pathlib import Path
    workspace = Path(str(getattr(binding, "workspace", "") or ""))
    return str(workspace) if workspace.parts and (workspace / "project.godot").is_file() else ""


def _real(project_id: str) -> str:
    return "" if (project_id or "").startswith("chat:") else (project_id or "")


def _list(value) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [v for v in value if v not in (None, "")]
    return [value]


def _flat(tunables: dict) -> dict:
    flat = {}
    for node, values in (tunables or {}).items():
        if isinstance(values, dict):
            flat.update({f"{node}.{k}": v for k, v in values.items()})
        else:
            flat[node] = values
    return flat


#: metric keys in contract units → where they come from
_UNIT_KEYS = ("run_speed", "accel_time", "stop_time", "stop_distance", "turn_time", "input_latency", "ground_flicker",
              "jump_height", "min_jump_height", "time_to_apex", "fall_ratio", "airtime", "jump_reach", "framerate_drift",
              "gap_crossable_without_route", "crossing_margin", "destination_visible", "camera_motion_in_jump",
              "fall_recovery_time", "reset_clean", "cancel_clean", "surface_on_inside_player", "surface_off_under_player",
              "activation_time", "control_lock")


def _observed(env: dict, metrics: dict) -> dict:
    """Values in contract units: measured first, then the envelope (distances in ch), then tunables."""
    observed: dict = {}
    px, ch = env.get("px", {}), env.get("ch", {})
    for key in ("accel_time", "stop_time", "turn_time", "time_to_apex", "fall_ratio", "airtime", "air_control",
                "coyote_time", "jump_buffer"):
        if key in px:
            observed[key] = px[key]
    for key in ("jump_height", "jump_reach", "stop_distance", "run_speed", "activation_range"):
        if key in ch:
            observed[key] = ch[key]
    for key in _UNIT_KEYS:
        if key in metrics and metrics[key] is not None:
            observed[key] = metrics[key]
    return observed


def _sweep(runs: list[dict], params: dict) -> dict:
    """Which takeoffs crossed. A crossing lands on the far side of the gap (``far_x``) or on ``far_body``."""
    far_x = params.get("far_x")
    far_body = str(params.get("far_body") or "")
    direction = int(params.get("direction", 1)) or 1
    offsets = [float(o) for o in params.get("offsets", (-40, -20, -10, 0, 5, 10, 15, 20, 25, 30))]
    table = []
    for run in runs:
        if run["fps"] != runs[0]["fps"]:
            continue
        jumps = run["metrics"].get("jumps") or []
        jump = jumps[-1] if jumps else {}
        landed = jump.get("landed_at")
        crossed = bool(landed) and (
            (far_body and jump.get("landed_on") == far_body)
            or (far_x is not None and (landed[0] - float(far_x)) * direction >= 0))
        table.append({"offset": offsets[run["index"]] if run["index"] < len(offsets) else run["index"],
                      "takeoff_x": jump.get("takeoff", [None])[0], "landed_at": landed, "landed_on": jump.get("landed_on", ""),
                      "fell": bool(jump.get("fell") or not landed), "crossed": crossed})
    crossed = [row for row in table if row["crossed"]]
    result = {"sweep": table, "gap_crossable_without_route": 1 if crossed else 0}
    if crossed and far_x is not None:
        result["crossing_margin_px"] = round(max((r["landed_at"][0] - float(far_x)) * direction for r in crossed), 1)
    return result


def _summary(metrics: dict) -> dict:
    keep = ("jump_height_px", "jump_height", "min_jump_height_px", "time_to_apex", "fall_ratio", "airtime",
            "jump_reach_px", "run_speed_px", "accel_time", "stop_time", "stop_distance_px", "turn_time", "input_latency",
            "ground_flicker", "ground_flicker_at", "fall_recovery_time", "surface_on_inside_player",
            "surface_off_under_player", "surface_off_while_airborne_above", "reset_clean", "reset_clean_detail",
            "cancel_clean", "cancel_clean_detail", "destination_visible", "framing", "camera_motion_in_jump",
            "framerate_drift", "by_fps", "gap_crossable_without_route", "crossing_margin_px", "sweep", "timeline",
            "falls", "unsafe_events", "script_errors")
    out = {k: metrics[k] for k in keep if k in metrics}
    if metrics.get("jumps"):
        out["jumps"] = [{k: j[k] for k in ("takeoff", "height_px", "time_to_apex", "airtime", "distance_px", "landed_on",
                                           "fell", "held_to_apex") if k in j} for j in metrics["jumps"][:8]]
    return out


def _compact(metrics: dict) -> dict:
    return {k: v for k, v in _summary(metrics).items()} | {k: metrics[k] for k in _UNIT_KEYS if k in metrics}


def _counts(rows: list[dict]) -> dict:
    return {s: sum(1 for r in rows if r["status"] == s) for s in ("pass", "fail", "unmeasured", "judge")}


def _work(row) -> dict:
    return {"id": row["id"], "project_id": row["project_id"], "member_id": row["member_id"],
            "execution_id": row["execution_id"], "specialist": row["specialist"], "version": row["specialist_version"],
            "model": json.loads(row["model_json"]), "title": row["title"], "contract": json.loads(row["contract_json"]),
            "recipes": json.loads(row["recipes_json"]), "accepted": json.loads(row["accepted_json"]),
            "status": row["status"], "handoff": json.loads(row["handoff_json"]), "created_at": row["created_at"],
            "updated_at": row["updated_at"], "visual": json.loads(row["visual_json"] or "{}"),
            "cross_handoffs": json.loads(row["cross_handoffs_json"] or "[]"),
            "superseded_by": row["superseded_by"], "closed_reason": row["closed_reason"],
            "requirements": json.loads(row["requirements_json"] or "{}")}


def _run(row) -> dict:
    return {"id": row["id"], "work_id": row["work_id"], "label": row["label"], "sequence": row["sequence"],
            "config": json.loads(row["config_json"]), "fps": json.loads(row["fps_json"]), "rendered": bool(row["rendered"]),
            "change": json.loads(row["change_json"]), "tunables": json.loads(row["tunables_json"]),
            "metrics": json.loads(row["metrics_json"]), "evaluation": json.loads(row["evaluation_json"]),
            "evidence": json.loads(row["evidence_json"]), "errors": json.loads(row["errors_json"]),
            "created_at": row["created_at"]}


def _handoff_markdown(title: str, h: dict) -> str:
    lines = [f"# {title} — gameplay handoff", "",
             f"**{h['status'].replace('_', ' ').title()}**"
             + ("" if h.get("review_ready") else " · not review-ready")
             + f" · {h['specialist']['name']} {h['specialist']['version']}"
             + (f" · backing {h['member']}" if h.get("member") else ""), ""]
    if h.get("blocked"):
        lines += [f"> Blocked: {h['blocked']}", ""]
    lines += ["## Result", "", h["summary"], ""]
    lines += ["## Review evidence (running game)", ""]
    lines += [f"- artifact `{e['id']}` — {e.get('role', '').replace('_', ' ')}"
              + (f" “{e['name']}”" if e.get("name") else "") + f" ({e.get('run', '')})" for e in h["evidence"]] or \
        ["- none captured"]
    play = h["play"]
    lines += ["", "## Play it", "", f"- Project: `{play['project']}`" + (f" · scene `{play['scene']}`" if play["scene"] else ""),
              f"- {play['how']}"] + ([f"- Controls: {play['controls']}"] if play["controls"] else [])
    visual = h.get("visual_review") or {}
    if visual.get("answers"):
        lines += ["", f"## Looking review — {visual['verdict']}", ""]
        for answer in visual["answers"].values():
            mark = {"yes": "yes", "no": "**no**", "uncertain": "uncertain"}[answer["answer"]]
            lines.append(f"- {mark} — {answer['question']} _{answer['reason']}_ (from “{answer['capture']}”, "
                         f"`{answer['evidence']}`)")
        if visual.get("notes"):
            lines += ["", visual["notes"]]
    for entry in h.get("cross_handoffs") or []:
        owner = entry.get("routed_to_name") or entry.get("member") or ""
        lines += ["", f"## Handed to {entry.get('target_craft_name') or entry.get('craft', 'another craft')}"
                  + (f" — {owner}" if owner else "") + f" ({entry.get('status', 'proposed')})", ""]
        if entry.get("requested_outcome"):
            lines.append(f"**{entry['requested_outcome']}**")
            lines.append("")
        lines.append(entry["issue"])
        if entry.get("geometry"):
            lines += ["", "Where exactly:"] + [f"- {k}: {v}" for k, v in entry["geometry"].items()]
        for label, key in (("Done when", "acceptance"), ("What is needed", "needed")):
            if entry.get(key):
                lines += ["", f"{label}:"] + [f"- {n}" for n in entry[key]]
        if entry.get("pending_reason"):
            lines += ["", f"Waiting: {entry['pending_reason']}"]
        if entry.get("resolution"):
            lines += ["", f"Closed as {entry['status']}: {entry['resolution']}"]
        lines += ["", "Evidence: " + ", ".join(f"`{e}`" for e in entry["evidence"])]
    lines += ["", "## Playability Contract", "", "```", h["contract"]["text"], "```", ""]
    lines += [f"- {r['label']}: **{r['status']}**" + (f" (observed {r['observed']})" if "observed" in r else "")
              for r in h["contract"]["status"]]
    if h["accepted"].get("values"):
        lines += ["", "## Accepted values", "", "_Checked against the project's exported tunables at handoff._", ""]
        lines += [f"- `{k}` = {v}" for k, v in h["accepted"]["values"].items()]
        if h["accepted"].get("reason"):
            lines += ["", h["accepted"]["reason"]]
    lines += ["", "## Telemetry", ""]
    for label, metrics in h["telemetry"].items():
        shown = {k: v for k, v in metrics.items() if not isinstance(v, (list, dict))}
        lines.append(f"- **{label}**: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in shown.items()))
    for heading, key in (("Mechanic state", "mechanic_state"), ("Changed", "changed"),
                         ("Known limitations", "known_limitations"), ("Needs a human play", "needs_human_play"),
                         ("Safe for final art and animation to rely on", "safe_for_art"), ("Still provisional", "provisional"),
                         ("Imported assets", "assets"), ("Implementation details", "implementation")):
        value = h.get(key)
        if value:
            lines += ["", f"## {heading}", ""] + ([f"- {v}" for v in value] if isinstance(value, list) else [value])
    lines += ["", "## Test runs", ""] + [f"- {r['label']} ({r['sequence']}, {r['fps']} Hz"
                                         + (", rendered" if r["rendered"] else "") + ")"
                                         + (f" — change: {r['change']}" if r["change"] else "")
                                         + (f" — failed: {', '.join(r['failed'])}" if r["failed"] else "")
                                         for r in h["runs"]]
    return "\n".join(lines) + "\n"


def _signature(target: str, issue: str, geometry: dict) -> str:
    """What makes two handoffs the same request: the craft, the shape of the place, and the gist of the complaint."""
    words = " ".join(sorted(set(re.findall(r"[a-z]{4,}", issue.lower()))))[:160]
    where = ";".join(f"{k}={geometry[k]}" for k in sorted(geometry))[:200]
    return f"{target}|{where}|{words}"


def _piece_description(entry: dict) -> str:
    """One paragraph, because a work piece's description is stored as one: what is wrong, who found it and how, where
    exactly, and the captures that show it."""
    found = entry["provenance"]["member"] or NAME
    return (f"{entry['issue']}. Found by {found} while verifying “{entry['provenance']['work']}” as the {NAME}. "
            f"Where exactly: " + "; ".join(f"{k} {v}" for k, v in entry["geometry"].items())
            + ". Shown by the running-game captures " + ", ".join(entry["evidence"]) + ".")
