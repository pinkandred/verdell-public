"""Verdell's own agent tools: thin handlers that turn an agent's request into a Verdell decision.

These are not a second tool framework. Hermes registers and runs them like any plugin tool; each handler
only calls the Verdell service that owns the meaning (work, schedules, Canon, references).
Generic operations (files, terminal, web, browser, MCP, delegation, skills) are Hermes tools.
"""

from __future__ import annotations

from typing import Callable

from .artifacts.capture import TOOL_SCHEMAS as ARTIFACT_TOOL_SCHEMAS
from .collective import Capability


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False}}


_S = {"type": "string"}

STUDIO_TOOL_SCHEMAS = {
    "verdell_materials": _schema(
        "verdell_materials",
        "The project's materials: every file the project holds (what Chris brought — images, video, audio, PDFs, "
        "HTML, archives, 3D models, project files — what agents made, Show Me evidence). `list` (optional `role`: "
        "reference, source, deliverable, evidence, generated, working, asset; `family`: image, video, audio, "
        "document, web, archive, model, code, data, text) and `find` (`query`, e.g. \"the reference image Chris gave "
        "yesterday\") return names and ids. `read` returns a material's details and, for text, its content. `bring` "
        "gives you a read-only copy to open with your own tools (its path is yours only; call it by name to Chris). "
        "`place` copies a material into the project you are working in at `destination` (only when this task may "
        "change files; `replace` to update an existing file). Images and video: look with verdell_look and the id. "
        "To make a new version, write the file and file it with verdell_artifact_submit (derived_from the original). "
        "An HTML page or SVG is never opened in your browser or run: read its source with `read`, and for a picture "
        "use `render` (a sandboxed renderer: scripts and network off unless Chris trusted it), then verdell_look.",
        {"action": {"type": "string", "enum": ["list", "find", "read", "bring", "place", "render"]},
         "material": {**_S, "description": "Material id or name (read, bring, place)."},
         "query": {**_S, "description": "What you are looking for (find, list)."},
         "role": _S, "family": _S,
         "destination": {**_S, "description": "Project-relative path (or res:// path) for place."},
         "replace": {"type": "boolean"}},
        ["action"]),
    "verdell_work": _schema(
        "verdell_work",
        "Direct real work in Verdell. Use it to start longer background work (for yourself or a Collective member) "
        "that keeps running while the conversation continues; to see what is running or recently finished; to add "
        "guidance to or stop running work; to run a Workshop work piece; to add a work piece; to let the Collective "
        "carry the current objective forward on its own (hand_over on) or take it back (hand_over off); and to record "
        "Chris's review of finished work when he tells you to. Quick things you can do yourself right now do not need "
        "this tool.",
        {"action": {"type": "string", "enum": ["start", "status", "guide", "stop", "run_piece", "add_piece",
                                               "hand_over", "review"]},
         "title": {**_S, "description": "Short name for the work (start/add_piece)."},
         "instructions": {**_S, "description": "Self-contained instructions (start) or the guidance text (guide)."},
         "member": {**_S, "description": "Collective member name to do the work; empty or 'Verdell' for yourself."},
         "work": {**_S, "description": "Which running or recent work (its title) for guide/stop."},
         "piece": {**_S, "description": "Work piece title for run_piece."},
         "description": {**_S, "description": "Work piece description (add_piece)."},
         "expectation": {**_S, "description": "What the work piece should produce (add_piece)."},
         "on": {"type": "boolean", "description": "hand_over: true lets the Collective continue on its own."},
         "artifact": {**_S, "description": "Artifact id or title (review)."},
         "decision": {"type": "string", "enum": ["accept", "revise", "reject"]},
         "note": {**_S, "description": "Review note or revision request."}},
        ["action"]),
    "verdell_schedule": _schema(
        "verdell_schedule",
        "Schedule work for later or on a repeating basis, and inspect, change, pause, resume, run or delete "
        "schedules. Use it whenever Chris asks for something at a time ('every morning at 8', 'every Friday', "
        "'tomorrow', 'in two hours', 'every day until...'). `when` uses one of: a duration for a one-off delay "
        "('30m', '2h', '1d'), 'every <interval>' ('every 2h'), 'every <weekday|day> <time>' ('every monday 9am', "
        "'every day 8am'), a 5-field cron expression ('0 8 * * *'), or an ISO timestamp ('2026-09-15T09:00:00'). "
        "Always also pass `when_text`, the schedule in Chris's own words. `instructions` must be self-contained: "
        "the scheduled run starts fresh.",
        {"action": {"type": "string", "enum": ["create", "list", "update", "pause", "resume", "delete", "run_now"]},
         "title": {**_S, "description": "Short name, e.g. 'Morning repo health report'."},
         "instructions": {**_S, "description": "What to do each time it runs, fully self-contained."},
         "when": {**_S, "description": "Machine schedule (see description)."},
         "when_text": {**_S, "description": "The schedule as Chris said it."},
         "member": {**_S, "description": "Collective member to do it; empty for Verdell."},
         "repeat": {"type": "integer", "description": "Stop after this many runs (optional)."},
         "once": {"type": "boolean", "description": "True for a one-time run ('in 2 minutes', 'tomorrow', 'tonight', "
                                                   "'remind me later'). Then `when` is a delay like '2m' or an ISO time, "
                                                   "never 'every ...'."},
         "schedule": {**_S, "description": "Which schedule (its title) for update/pause/resume/delete/run_now."},
         "project": {**_S, "description": "Project title if this belongs to a project; empty otherwise."}},
        ["action"]),
    "verdell_canon": _schema(
        "verdell_canon",
        "Read or shape a project's Canon: accepted project truth the work must stay true to. `list` reads it. "
        "`propose` suggests a new entry for Chris to decide. `record` writes an accepted entry and is only for when "
        "Chris explicitly says something is Canon. `retire` removes an entry Chris says no longer holds.",
        {"action": {"type": "string", "enum": ["list", "propose", "record", "retire"]},
         "title": _S, "content": _S,
         "category": {"type": "string", "enum": ["World & Lore", "Visual", "Characters", "Narrative", "Technical",
                                                 "Audio", "Direction", "Other"]},
         "source_artifact": {**_S, "description": "Artifact this entry comes from, if any."},
         "entry": {**_S, "description": "Entry title for retire."}},
        ["action"]),
    "verdell_handbook": _schema(
        "verdell_handbook",
        "Read Verdell's craft handbooks: how a kind of work is done well here. With no `craft`, lists them. With a "
        "`craft`, lists its sections; add `section` (number or name) to read one.",
        {"craft": {**_S, "description": "Craft id."}, "section": {**_S, "description": "Section number or name."}},
        []),
    "verdell_needs_you": _schema(
        "verdell_needs_you",
        "Put one question in front of Chris when the work truly cannot continue without him: a taste or story call, "
        "or permission only he can give. Say what you need decided and your recommendation. Technical choices are not "
        "his; make them yourself.",
        {"title": {**_S, "description": "The question in one line."},
         "detail": {**_S, "description": "What it affects, the options and your recommendation."}},
        ["title", "detail"]),
    "verdell_reference_add": _schema(
        "verdell_reference_add",
        "File a reference found during research (an example, a visual reference, a prior work, a source) into the "
        "project with its provenance. Pass the source URL and who made it when known. If you downloaded the image "
        "or file into the workspace, pass `path` so the bytes are kept. Set prime=true only for an essential "
        "creative anchor.",
        {"title": _S, "url": {**_S, "description": "Where it was found."}, "source": {**_S, "description": "Site or publisher."},
         "creator": _S, "licence": _S, "note": {**_S, "description": "Why it matters to this work."},
         "kind": {"type": "string", "enum": ["web", "image", "video", "document", "example", "tool", "other"]},
         "path": {**_S, "description": "Workspace file holding the downloaded reference, if any."},
         "prime": {"type": "boolean"}},
        ["title", "note"]),
    "verdell_look": _schema(
        "verdell_look",
        "Look at images: artifacts (id or title; a video shows six frames spread across it, in order), image files in your workspace or "
        "approved folders, or a screenshot a tool returned as MEDIA:<path> (for example a Godot game screenshot). "
        "Use it before judging, comparing or revising visual work. Up to four at once, e.g. to compare versions.",
        {"look_at": {"type": "array", "items": _S, "description": "Artifact ids/titles, file paths or MEDIA paths."},
         "question": {**_S, "description": "What you want to judge or compare."}},
        ["look_at"]),
    "verdell_godot": _schema(
        "verdell_godot",
        "The project's Godot project. `status` shows its folder, whether the editor is open and whether the Godot "
        "tools are connected. `open` opens the editor for this project (off Chris's screen when possible) so the "
        "Godot tools work; `close` closes an editor Verdell opened. `import` copies an artifact into the Godot "
        "project (default res://assets/verdell/…, or `destination`) and returns its res:// path, plus frame layout "
        "for sprite sheets; then rescan it in the editor. Build scenes and scripts with your file tools and the "
        "Godot tools.",
        {"action": {"type": "string", "enum": ["status", "open", "close", "import"]},
         "artifact": {**_S, "description": "Artifact id or title to import."},
         "destination": {**_S, "description": "res:// path or project-relative path for the imported file."},
         "replace": {"type": "boolean", "description": "Update a file Verdell imported earlier at the same path."}},
        ["action"]),
    "verdell_gameplay": _schema(
        "verdell_gameplay",
        "Work as the Godot 2D Gameplay Engineer: make the game play the way the approved direction says, with evidence. "
        "`handbook` (optional `section`), `recipe` (optional `name`: controller, traversal, sprite_integration, "
        "temporary_surface, tune_jump, feels_bad), `vocabulary` (feel `words` → provisional mechanical ranges), "
        "`diagnose` (a `symptom` → causes, diagnosis, repair). `contract` drafts and records the Playability Contract "
        "from `intent` (the approved words), `feel`, `mechanics`, `regions` (world rects that must be visible together) "
        "and `overrides`; without intent it shows the current one. `inspect` checks the Godot project statically "
        "(`actions` expected). `envelope` computes jump height, apex time, reach (with coyote travel), accel/stop/turn "
        "from the tunables (optional `gap`, `player_height`, `player_width`). `playtest` runs the real scene with "
        "reproducible input — a `sequence` (run_stop_turn, jumps, gap_sweep, fall_recovery, activate_cross, "
        "cancel_activation, activate_while_entering, reset_mid_mechanic) with `params`, or your own `steps` — and "
        "measures it; `watch` records mechanic state ({label: 'Node/Path:property'}); steps with `shot` capture running-"
        "game frames (filed with an evidence board); `fps` [30,60,120] checks frame-rate independence; `video` files a "
        "short capture; `change` names the one cause this run tests. `compare` two `runs`. `accept` records accepted "
        "`values` with a `reason`. `handoff` packages the result (evidence first) and is refused without rendered "
        "running-game evidence, without a looking review of the frames you captured last, or with a visual no that is "
        "neither fixed nor handed over — unless `blocked` says why. `looking` gives the visual checklist for this "
        "work's mechanics, the captured frames to answer it from, and what the picture says about the collision "
        "(painted edges against collision spans, with a strip to look at): look at those artifacts with "
        "verdell_look, then `visual_verdict` records every question as yes/no/uncertain with a short `reason`, the "
        "`evidence` artifact you read it from, and — for a no — `fixed_by` (gameplay, art, animation…). Where the "
        "measurement disagrees with a yes on edges_agree, answer no/uncertain or say in `hints_addressed` why the "
        "measurement is wrong here. `cross_handoff` hands another craft's "
        "defect over by stable craft id (`target_craft`, `issue`, `requested_outcome`, `geometry`, `acceptance`, "
        "`evidence`): Verdell routes it to the project member backed by that craft as a Workshop piece, or keeps it "
        "pending and says why nobody can take it; the same defect is never recorded twice. `cross_handoff` with "
        "`resolve` closes one (`state` resolved | misrouted | rejected, `reason`, `final_owner`), keeping the record "
        "that it was sent. `route` retries pending handoffs. `close` ends a line of work that was abandoned or "
        "replaced (`state`, `reason`) without deleting its runs. A continuation contract keeps every requirement the "
        "work already had: to stop checking one, name it in `retire` with a `retire_reason`.",
        {"action": {"type": "string", "enum": ["handbook", "recipe", "vocabulary", "diagnose", "contract", "inspect",
                                               "envelope", "playtest", "compare", "looking", "visual_verdict",
                                               "cross_handoff", "route", "accept", "close", "handoff"]},
         "section": _S, "name": _S, "symptom": _S,
         "words": {"type": "array", "items": _S},
         "work": {**_S, "description": "Title of the gameplay work (defaults to this run's)."},
         "title": {**_S, "description": "contract: a short title for the work."},
         "intent": {**_S, "description": "contract: the approved intent in its own words."},
         "feel": {"type": "array", "items": _S}, "mechanics": {"type": "array", "items": _S},
         "regions": {"type": "object", "description": "{name: [x, y, w, h]} world rects that must be visible together at "
                                                      "the decision point."},
         "decision_point": _S,
         "overrides": {"type": "object", "description": "{measure: [lo, hi] | value} ranges this task fixes."},
         "expectations": {"type": "array", "items": _S}, "drop": {"type": "array", "items": _S},
         "actions": {"description": "inspect: expected input action names (array); playtest: {left, right, jump} names "
                                    "when they differ from move_left/move_right/jump (object)."},
         "tunables": {"type": "object"}, "script": _S, "gap": {"type": "number"},
         "player_height": {"type": "number"}, "player_width": {"type": "number"},
         "sequence": _S, "params": {"type": "object"},
         "steps": {"type": "array", "items": {"type": "object"}},
         "scene": {**_S, "description": "res:// scene to play (default: the main scene)."},
         "player": {**_S, "description": "Path of the player CharacterBody2D from the scene root (default: the first)."},
         "watch": {"type": "object"}, "reset_watch": {"type": "array", "items": _S},
         "fps": {"type": "array", "items": {"type": "integer"}},
         "render": {"type": "boolean"}, "video": {"type": "boolean"}, "label": _S, "timeout": {"type": "number"},
         "change": {"description": "The one cause this run tests: {property, from, to, cause} or text."},
         "runs": {"type": "array", "items": _S},
         "values": {"type": "object"}, "reason": _S,
         "answers": {"description": "visual_verdict: {question id: {answer: yes|no|uncertain, reason, evidence, "
                                    "fixed_by, hints_addressed}}."},
         "notes": _S,
         "target_craft": {**_S, "description": "cross_handoff: the stable craft id that owns the fix (e.g. "
                                              "environment_gameplay_artist). Never a person's name: Verdell resolves "
                                              "which member is backed by that craft in this project."},
         "requested_outcome": {**_S, "description": "cross_handoff: what you are asking for, as the work piece's name "
                                                    "(e.g. 'Align the ravine's painted edge with its collision')."},
         "acceptance": {"type": "array", "items": _S, "description": "cross_handoff: what must become true before it "
                                                                     "is done."},
         "retire": {"type": "array", "items": _S, "description": "contract: mechanics this work no longer needs "
                                                                 "checked; omission alone never retires one."},
         "retire_reason": {**_S, "description": "contract: why those mechanics no longer apply."},
         "craft": {**_S, "description": "cross_handoff: the older name for target_craft."},
         "member": {**_S, "description": "cross_handoff: the Collective member who owns it, when known."},
         "issue": {**_S, "description": "cross_handoff: what is wrong, in play terms."},
         "geometry": {"type": "object", "description": "cross_handoff: the exact bounds the fix must match."},
         "needed": {"type": "array", "items": _S, "description": "cross_handoff: what must change."},
         "evidence": {"type": "array", "items": _S, "description": "cross_handoff: captured artifact ids that show it."},
         "blocks_review": {"type": "boolean"},
         "resolve": {**_S, "description": "cross_handoff: close one that no longer applies (its id, craft or member), "
                                          "with `reason`."},
         "state": {"type": "string", "enum": ["abandoned", "superseded", "resolved", "misrouted", "rejected"],
                   "description": "close: how a line of work ended. cross_handoff resolve: how the handoff ended — "
                                  "resolved, misrouted (it was ours after all), rejected."},
         "final_owner": {**_S, "description": "cross_handoff resolve: the craft id that turned out to own it."},
         "superseded_by": _S,
         "summary": _S, "controls": _S, "how_to_play": _S, "mechanic_state": _S, "blocked": _S,
         "changed": {"type": "array", "items": _S}, "known_limitations": {"type": "array", "items": _S},
         "needs_human_play": {"type": "array", "items": _S}, "safe_for_art": {"type": "array", "items": _S},
         "provisional": {"type": "array", "items": _S}, "assets": {"type": "array", "items": _S},
         "implementation": {"type": "array", "items": _S}, "recipes": {"type": "array", "items": _S}},
        ["action"]),
    "verdell_artifact_versions": _schema(
        "verdell_artifact_versions",
        "The versions of a piece of creative work: every take and revision in order (version 1, 2, …) with how each "
        "was made and whether Chris accepted it. Use it to resolve 'version two', 'the first one', 'the latest', "
        "and to see what changed between takes.",
        {"artifact": {**_S, "description": "Any version's artifact id or title."}},
        ["artifact"]),
}

STUDIO_TOOL_SCHEMAS["verdell_studio_craft"] = _schema(
    "verdell_studio_craft",
    "Your game craft's handbook and checks, run by Verdell. `handbook` (optional `section`). Level work: "
    "`editor_status`, `editor_open`, `editor_close`; `level_check` (`route` waypoints [x,y,z] in cm, `cameras` names, "
    "`table` name-or-tag to height in cm) reads the open level without changing it; `licence_check` (`camera`) before "
    "its shot goes to any generator; `paintover_gate` (`cameras`, `note`) asks the director and stops you. "
    "`clip_check` (`path` to a video). `asset_check` (`path` to a concept "
    "image, `artifact` its filed id, `sources`). `prompt_check` (`prompt`, `kind` scene|character|prop|creature, "
    "`sources`). Results are kept and shown to the reviewer.",
    {"action": {"type": "string", "enum": ["handbook", "editor_status", "editor_open", "editor_close", "level_check",
                                           "licence_check", "paintover_gate", "clip_check",
                                           "asset_check", "prompt_check"]},
     "section": _S, "path": _S, "camera": _S, "note": _S, "prompt": _S, "kind": _S, "artifact": _S,
     "cameras": {"type": "array", "items": _S}, "sources": {"type": "array", "items": _S},
     "route": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
     "table": {"type": "object"}},
    ["action"])

ALL_TOOL_SCHEMAS = {**ARTIFACT_TOOL_SCHEMAS, **STUDIO_TOOL_SCHEMAS}


class StudioTools:
    """Handlers for :data:`STUDIO_TOOL_SCHEMAS`. Every call is bound to the execution that made it."""

    def __init__(self, app) -> None:
        self.app = app

    def handler(self, tool_name: str) -> Callable:
        if tool_name in ARTIFACT_TOOL_SCHEMAS:
            return self.app.artifact_tools.handler(tool_name)
        return {"verdell_materials": self.materials, "verdell_work": self.work, "verdell_schedule": self.schedule, "verdell_canon": self.canon,
                "verdell_reference_add": self.reference_add, "verdell_handbook": self.handbook,
                "verdell_needs_you": self.needs_you, "verdell_look": self.look, "verdell_gameplay": self.gameplay,
                "verdell_studio_craft": self.studio_craft,
                "verdell_godot": self.godot, "verdell_artifact_versions": self.versions}[tool_name]

    # ── work ─────────────────────────────────────────────────────────────────
    def work(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.WORK_DIRECT)
        work = self.app.work
        action = str(args.get("action") or "")
        author = _author(binding)
        project_id = _real_project(binding.project_id)
        if action == "start":
            title = str(args.get("title") or "").strip() or "Background work"
            instructions = str(args.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("instructions are required")
            member_id = work.member_id_for(str(args.get("member") or ""), project_id)
            record = work.start_task(title=title, instructions=instructions, member_id=member_id,
                                     project_id=project_id, conversation_id=work.conversation_of(binding),
                                     author=author)
            return {"started": True, "title": record.title, "who": work.name_of(record.member_id),
                    "note": "It runs in the background. Its result will be reported when it finishes."}
        if action == "status":
            return {"active": work.active(project_id or None), "recent": work.recent(project_id or None, limit=8)}
        if action in ("guide", "stop"):
            record = work.find_work(str(args.get("work") or args.get("title") or ""), project_id)
            if action == "guide":
                text = str(args.get("instructions") or args.get("note") or "").strip()
                if not text:
                    raise ValueError("guidance text is required")
                return work.guide(record.id, text, author)
            return work.stop(record.id, author)
        if action == "run_piece":
            piece = work.find_piece(project_id, str(args.get("piece") or args.get("title") or ""))
            record = work.run_piece(piece.id, author=author)
            return {"started": True, "piece": piece.title, "who": work.name_of(record.member_id)}
        if action == "add_piece":
            piece = work.add_piece(project_id, title=str(args.get("title") or ""),
                                   description=str(args.get("description") or args.get("instructions") or ""),
                                   owner=str(args.get("member") or ""), expectation=str(args.get("expectation") or ""))
            return {"added": piece.title, "owner": work.name_of(piece.owner_id)}
        if action == "hand_over":
            return work.hand_over(project_id, bool(args.get("on", True)), author)
        if action == "review":
            return work.review_artifact(project_id, str(args.get("artifact") or ""), str(args.get("decision") or ""),
                                        str(args.get("note") or ""), author)
        raise ValueError(f"unknown action {action!r}")

    # ── schedules ────────────────────────────────────────────────────────────
    def schedule(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.SCHEDULE)
        schedules = self.app.schedules
        action = str(args.get("action") or "")
        project_id = _real_project(binding.project_id)
        if args.get("project"):
            project_id = self.app.work.project_id_for(str(args["project"])) or project_id
        if action == "create":
            member_id = self.app.work.member_id_for(str(args.get("member") or ""), project_id)
            view = schedules.create(title=str(args.get("title") or ""), instructions=str(args.get("instructions") or ""),
                                    when=str(args.get("when") or ""), when_text=str(args.get("when_text") or ""),
                                    member_id=member_id, project_id=project_id, repeat=args.get("repeat"),
                                    once=bool(args.get("once")), created_by=_author(binding),
                                    conversation_id=self.app.work.conversation_of(binding))
            return {"created": view}
        if action == "list":
            return {"schedules": schedules.list()}
        target = schedules.find(str(args.get("schedule") or args.get("title") or ""))
        if action == "update":
            return {"updated": schedules.update(target.id, title=args.get("title"), instructions=args.get("instructions"),
                                                when=args.get("when"), when_text=args.get("when_text"))}
        if action == "pause":
            return {"paused": schedules.pause(target.id)}
        if action == "resume":
            return {"resumed": schedules.resume(target.id)}
        if action == "delete":
            schedules.delete(target.id)
            return {"deleted": target.title}
        if action == "run_now":
            return {"triggered": schedules.run_now(target.id)}
        raise ValueError(f"unknown action {action!r}")

    # ── canon ────────────────────────────────────────────────────────────────
    def handbook(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        from .crafts.registry import crafts
        found = {key: value for key, value in crafts().items() if value.handbook_path is not None}
        wanted = str(args.get("craft") or "").strip()
        if not wanted:
            return {"handbooks": [{"craft": key, "name": value.name} for key, value in found.items()]}
        if wanted not in found:
            raise LookupError(f"no handbook for craft {wanted!r}")
        section = str(args.get("section") or "").strip()
        if not section:
            return {"craft": wanted, "sections": list(found[wanted].sections())}
        match = found[wanted].section(section)
        if match is None:
            raise LookupError(f"no section {section!r}")
        return {"craft": wanted, "section": match[0], "text": match[1]}

    def needs_you(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        title = " ".join(str(args.get("title") or "").split())
        detail = str(args.get("detail") or "").strip()
        if not title or not detail:
            raise ValueError("a question needs a title and the detail Chris decides from")
        name = self.app.work.name_of(binding.member_id)
        item = self.app.attention.raise_item(
            kind="decision", title=title, detail=f"{name} asks: {detail}", needs_user=True,
            project_id=_real_project(binding.project_id), execution_id=binding.execution_id,
            dedupe_key=f"member-ask:{binding.execution_id}:{title.casefold()}",
            payload={"from_member": binding.member_id})
        return {"asked": item.title, "note": "Continue with what does not depend on the answer."}

    def canon(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        action = str(args.get("action") or "list")
        project_id = _real_project(binding.project_id)
        if not project_id:
            raise ValueError("Canon belongs to a project; there is no project in this conversation")
        store = self.app.canon
        if action == "list":
            _require(binding, Capability.CANON_READ)
            return {"canon": [e.as_product() for e in store.list(project_id)],
                    "proposed": [e.as_product() for e in store.list(project_id, "proposed")]}
        if action == "record":
            _require(binding, Capability.CANON_RECORD)
            entry = store.add(project_id=project_id, title=str(args.get("title") or ""),
                              content=str(args.get("content") or ""), category=str(args.get("category") or "Other"),
                              source_artifact_id=str(args.get("source_artifact") or ""),
                              proposed_by=_author(binding), decided_by=f"{_author(binding)} via Verdell")
            self.app.attention.record_outcome(kind="canon", title=f"Canon: {entry.title}", summary=entry.content,
                                              project_id=project_id, member_id=binding.member_id,
                                              execution_id=binding.execution_id)
            return {"recorded": entry.title}
        if action == "propose":
            _require(binding, Capability.CANON_PROPOSE)
            entry = store.add(project_id=project_id, title=str(args.get("title") or ""),
                              content=str(args.get("content") or ""), category=str(args.get("category") or "Other"),
                              status="proposed", source_artifact_id=str(args.get("source_artifact") or ""),
                              proposed_by=f"member:{binding.member_id}")
            name = self.app.work.name_of(binding.member_id)
            self.app.attention.raise_item(kind="canon", title=f"Make Canon: {entry.title}", needs_user=True,
                                          detail=f"{name} proposes: {entry.content}", project_id=project_id,
                                          dedupe_key=f"canon:{entry.id}", execution_id=binding.execution_id,
                                          payload={"canon_id": entry.id})
            return {"proposed": entry.title, "note": "Chris decides whether it becomes Canon."}
        if action == "retire":
            _require(binding, Capability.CANON_RECORD)
            wanted = str(args.get("entry") or args.get("title") or "").casefold()
            match = next((e for e in store.list(project_id) if e.title.casefold() == wanted), None)
            if match is None:
                raise LookupError(f"no Canon entry titled {args.get('entry')!r}")
            store.retire(match.id)
            return {"retired": match.title}
        raise ValueError(f"unknown action {action!r}")

    # ── references ───────────────────────────────────────────────────────────
    def reference_add(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.REFERENCE_ADD)
        return self.app.work.add_reference(binding, args, executed_tool=executed_tool, session_id=session_id)

    # ── seeing ───────────────────────────────────────────────────────────────
    def look(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.VISION)
        refs = args.get("look_at") or []
        if isinstance(refs, str):
            refs = [refs]
        return self.app.look.look(binding, refs=list(refs), question=str(args.get("question") or ""))

    # ── gameplay craft ───────────────────────────────────────────────────────
    def gameplay(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.GAMEPLAY_CRAFT)
        engineer = self.app.gameplay
        action = str(args.get("action") or "handbook")
        if action == "handbook":
            return engineer.handbook(str(args.get("section") or ""))
        if action == "recipe":
            return engineer.recipe(str(args.get("name") or ""))
        if action == "vocabulary":
            return engineer.vocabulary(args.get("words") or str(args.get("intent") or ""))
        if action == "diagnose":
            return engineer.diagnose(str(args.get("symptom") or ""))
        if action == "route":
            return {"routed": engineer.route_pending(_real_project(binding.project_id),
                                                     str(args.get("target_craft") or ""))}
        if action in ("contract", "inspect", "envelope", "playtest", "compare", "looking", "visual_verdict",
                      "cross_handoff", "accept", "close", "handoff"):
            return getattr(engineer, action)(binding, args)
        raise ValueError(f"unknown action {action!r}")

    # ── the game crafts ──────────────────────────────────────────────────────
    def studio_craft(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.STUDIO_CRAFT)
        return self.app.studio_crafts.handle(binding, args)

    # ── Godot ────────────────────────────────────────────────────────────────
    def godot(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.GODOT)
        godot = self.app.godot
        project_id = _real_project(binding.project_id)
        action = str(args.get("action") or "status")
        if action == "status":
            return godot.status(project_id)
        if action == "open":
            return godot.open(project_id)
        if action == "close":
            return godot.close()
        if action == "import":
            if self.app.lab.owns(binding.execution_id):
                # LAB works in its own (often isolated) copy with its own grant; the Godot import writes the real
                # project, so LAB places material with verdell_materials instead.
                raise PermissionError("In LAB, put material into the project with verdell_materials `place`.")
            if project_id:
                ref = str(args.get("artifact") or "")
                self.app.materials.check(binding, self.app.work._find_artifact(project_id, ref).id)
            return godot.import_artifact(binding, project_id=project_id, artifact_ref=str(args.get("artifact") or ""),
                                         destination=str(args.get("destination") or ""),
                                         replace=bool(args.get("replace")))
        raise ValueError(f"unknown action {action!r}")

    # ── project materials ────────────────────────────────────────────────────
    def materials(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.ARTIFACT_READ)
        materials = self.app.materials
        if not _real_project(binding.project_id):
            raise ValueError("Materials belong to a project; there is none in this work.")
        action = str(args.get("action") or "list")
        ref = str(args.get("material") or "")
        if action in ("list", "find"):
            return {"materials": materials.list_for_agent(binding, query=str(args.get("query") or ""),
                                                          role=str(args.get("role") or ""),
                                                          family=str(args.get("family") or ""))}
        if action == "read":
            return materials.read_for_agent(binding, ref)
        if action == "bring":
            return materials.bring(binding, ref)
        if action == "render":
            return materials.render(binding, ref)
        if action == "place":
            return materials.place(binding, ref, str(args.get("destination") or ""), replace=bool(args.get("replace")))
        raise ValueError(f"unknown action {action!r}")

    # ── versions ─────────────────────────────────────────────────────────────
    def versions(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        _require(binding, Capability.ARTIFACT_READ)
        artifact = self.app.work._find_artifact(_real_project(binding.project_id), str(args.get("artifact") or ""))
        return {"versions": self.app.work.versions(artifact.id)}


def _require(binding, capability: Capability) -> None:
    if not binding.tool_policy.allows(capability):
        raise PermissionError(f"this work is not granted {capability.value}")


def _author(binding) -> str:
    return getattr(binding, "author", "") or "human:chris"


def _real_project(project_id: str) -> str:
    return project_id if (project_id or "").startswith("prj_") else ""
