"""The work service: Verdell decides what work means; Hermes does the work.

Every kind of real work in Verdell goes through here and becomes a Hermes execution:

* a turn with Verdell at the front door (with or without a project),
* a direct conversation with a Collective member,
* a Workshop work piece,
* background work Chris (or Verdell, on his behalf) started,
* a run fired by a schedule.

For each, this service resolves *who* works (a persistent Collective identity or Verdell), *on which model*
(the route resolver, no silent fallback), *with what context* (identity, project, Canon, references,
objective, piece), *with which runtime capabilities* (grants narrowed by autonomy), *where* (workspace and
approved folders), and then hands one :class:`~verdell.orchestration.LaunchPlan` to the runner. Hermes runs
the agent loop, the tools, the helpers and the session.

When work finishes, this service applies Verdell meaning: capture the result and meaningful outputs, update
the piece, record the outcome, continue the objective if Chris handed it over, and walk the autonomy ladder
(RETRY → VARY → HANDOFF → STOPPED) on failure. Chris is asked only for real decisions.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from . import attention as att
from .access import READ, WRITE, WorkspaceAccess, effective_policy
from .artifacts.capture import is_text_media, media_type_for
from .artifacts.ledger import MARK_DELIVERABLE, MARK_PRIME, MARK_REFERENCE
from .artifacts.models import ArtifactContract, RelationKind
from .autonomy import (HANDOFF, NEEDS_YOU, RETRY, VARY, AutonomyPolicy, classify_failure, next_step,
                       resolve as resolve_autonomy)
from .collective import Capability, CollectiveMember, MemberNotFound
from .executions import Author, DirectionKind, ExecutionRecord, ExecutionState, WorkKind
from .presence import launch_origin
from .identity import VERDELL_ID, VERDELL_NAME, verdell_system_prompt
from .orchestration import PROCESS_OWNER, ExecutionOutcome, LaunchPlan, RunningExecution
from .review import Decision
from .routing import RouteUnavailable
from .workbench import (OBJECTIVE_COMPLETE, PIECE_ACTIVE, PIECE_BLOCKED, PIECE_COMPLETE, PIECE_NEEDS_YOU,
                        PIECE_QUEUED, WorkbenchInvalid)

log = logging.getLogger("verdell.work")

CHAT_KINDS = (WorkKind.CONVERSATION.value, WorkKind.MEMBER_CHAT.value)
BACKGROUND_KINDS = (WorkKind.PIECE.value, WorkKind.TASK.value, WorkKind.SCHEDULED.value)
VISIBLE_KINDS = CHAT_KINDS + BACKGROUND_KINDS + (WorkKind.OBJECTIVE.value, WorkKind.COUNCIL.value)
_MEANINGFUL_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".md", ".txt", ".pdf", ".json", ".csv",
                        ".tscn", ".tres", ".gd", ".gdshader", ".glb", ".gltf", ".wav", ".ogg", ".mp3", ".mp4",
                        ".webm", ".html", ".py", ".ts", ".tsx", ".js", ".yaml", ".yml", ".toml"}
#: How long a production request waits for the specialist before the requester carries on.
_SCRATCH = re.compile(r"(^|/)(\.|tmp|temp|scratch|cache|__pycache__|node_modules)", re.I)


class WorkRefused(RuntimeError):
    """A start Verdell policy will not make right now (with a reason a person can read)."""


class WorkService:
    #: How long a conversation request waits for a reply before the turn continues in the background.
    QUICK_WAIT = 25.0
    #: How many times runtime helper completions may resume one finished execution.
    MAX_RUNTIME_WAKES = 3

    def __init__(self, app) -> None:
        self.app = app
        self.access = WorkspaceAccess(app.settings)
        self._lock = threading.RLock()
        #: Pieces whose launch has been decided (under ``_lock``) but not yet made (outside it).
        self._starting: set[str] = set()
        self._timers: list[threading.Timer] = []
        app.runner.on_finished(self._finished)

    # ── names & lookup ───────────────────────────────────────────────────────
    def name_of(self, member_id: str) -> str:
        if not member_id or member_id == VERDELL_ID:
            return VERDELL_NAME
        try:
            return self.app.members.get(member_id).name
        except MemberNotFound:
            return "A Collective member"

    def project_title(self, project_id: str) -> str:
        if not (project_id or "").startswith("prj_"):
            return ""
        try:
            return self.app.projects.get(project_id).title
        except LookupError:
            return ""

    def member_id_for(self, name: str, project_id: str = "") -> str:
        wanted = " ".join((name or "").split()).casefold()
        if not wanted or wanted in ("verdell", "you", "yourself", "me"):
            return VERDELL_ID
        pool = self.app.members.list_project(project_id) if project_id else []
        pool = pool + [m for m in self.app.members.list() if m not in pool]
        for member in pool:
            if member.name.casefold() == wanted or member.id == name:
                return member.id
        for member in pool:
            if member.name.split()[0].casefold() == wanted.split()[0]:
                return member.id
        raise LookupError(f"there is no Collective member called {name!r}")

    def project_id_for(self, title: str) -> str:
        wanted = " ".join((title or "").split()).casefold()
        for project in self.app.projects.list():
            if project.id == title or project.title.casefold() == wanted:
                return project.id
        return ""

    def conversation_of(self, binding) -> str:
        try:
            return self.app.executions.get(binding.execution_id).conversation_id
        except LookupError:
            return ""

    def find_work(self, name: str, project_id: str = "") -> ExecutionRecord:
        wanted = " ".join((name or "").split()).casefold()
        candidates = [r for r in self.app.executions.list_recent(kinds=BACKGROUND_KINDS + CHAT_KINDS, limit=80)
                      if not project_id or r.project_id in (project_id, "")]
        running = [r for r in candidates if r.state is ExecutionState.RUNNING]
        for pool in (running, candidates):
            for record in pool:
                label = (record.title or "").casefold()
                if record.id == name or (wanted and (label == wanted or wanted in label)):
                    return record
        if not wanted and len(running) == 1:
            return running[0]
        raise LookupError(f"no work called {name!r}")

    def find_piece(self, project_id: str, name: str):
        objective = self.app.workbench.current_objective(project_id) if project_id else None
        if objective is None:
            raise LookupError("this project has no current objective")
        wanted = " ".join((name or "").split()).casefold()
        pieces = self.app.workbench.list_pieces(objective.id)
        for piece in pieces:
            if piece.id == name or piece.title.casefold() == wanted:
                return piece
        partial = [p for p in pieces if wanted and wanted in p.title.casefold()]
        if len(partial) == 1:
            return partial[0]
        raise LookupError(f"no work piece called {name!r}")

    # ── policy ───────────────────────────────────────────────────────────────
    def autonomy(self, project_id: str = "", work_profile: str = "") -> AutonomyPolicy:
        return resolve_autonomy(self.app.settings, project_id=project_id if (project_id or "").startswith("prj_")
                                else "", work_profile=work_profile)

    def roots(self, project_id: str = ""):
        return self.access.roots(project_id if (project_id or "").startswith("prj_") else "")

    def environment(self) -> dict:
        env = self.app.settings.get("execution:environment") or {}
        if isinstance(env, dict) and env.get("backend") == "docker" and env.get("image"):
            return {"env_type": "docker", "docker_image": str(env["image"])}
        return {}

    def approved_commands(self, execution_id: str) -> set[str]:
        approved = set()
        for row in self.app.db.read("SELECT payload_json, response FROM app_attention WHERE execution_id = ? AND "
                                    "kind = ? AND status = ?", (execution_id, att.APPROVAL, att.RESOLVED)):
            if row["response"] == "approve":
                import json
                command = json.loads(row["payload_json"] or "{}").get("command")
                if command:
                    approved.add(command)
        return approved

    def _policy(self, member: CollectiveMember | None, autonomy: AutonomyPolicy, project_id: str, *,
                background: bool):
        backing = self.app.crafts.backing(member.id, _real(project_id)) if member is not None else None
        return effective_policy(member, autonomy,
                                mcp_servers=self.app.product_settings.mcp_grants(project_id), background=background,
                                crafts=frozenset({backing.id}) if backing is not None else frozenset())

    def _subscription(self, member, project_id: str) -> str:
        """Which signed-in program this member's work would be charged to; empty when it cannot be told."""
        try:
            return self.app.route_resolver.resolve(member, project_id, role="worker").route.provider
        except Exception:
            return ""

    def _spend_ok(self, autonomy: AutonomyPolicy) -> bool:
        if autonomy.daily_spend_limit <= 0:
            return True
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        override = self.app.settings.get("budget:override") or {}
        if isinstance(override, dict) and override.get("day") == datetime.now().date().isoformat():
            return True
        spent = self.app.executions.spend_since(today)
        return spent < autonomy.daily_spend_limit

    # ── prompts ──────────────────────────────────────────────────────────────
    def _project_block(self, project, task: str = "", execution_id: str = "") -> str:
        direction = project.direction
        parts = [f"Project: {project.title}", f"Brief: {project.brief}"]
        if direction.statement:
            parts.append(f"Direction: {direction.statement}")
        if direction.palette:
            parts.append("Palette: " + ", ".join(direction.palette))
        if direction.avoid:
            parts.append("Avoid: " + "; ".join(direction.avoid))
        creative = self.app.projects.creative(project.id)
        described = {str(r.get("artifact_id") or r.get("id")) for r in creative.get("references") or []}
        anchors = [a for a in self.app.ledger.marked(project.id, MARK_PRIME) if a.id not in described]
        refs = [a for a in self.app.ledger.marked(project.id, MARK_REFERENCE) if a.id not in described][-12:]
        made = [a for a in self.app.ledger.list_project(project.id) if a.media_type.startswith(("image/", "video/"))
                and not self._is_companion(a.id)][-10:]
        materials = getattr(self.app, "materials", None)
        if materials is not None and execution_id:
            # Only what this execution may have is named to it (a private file stays Chris's).
            try:
                who = self.app.executions.get(execution_id).member_id
            except LookupError:
                who = ""
            if who:
                allowed = lambda a: materials.readable(project.id, a.id, actor=who)[0]  # noqa: E731
                anchors, refs, made = ([a for a in group if allowed(a)] for group in (anchors, refs, made))
        ref_lines = {a.id: f"- {a.title} (id {a.id}){self._anchor_why(a.id, MARK_REFERENCE)}" for a in refs}
        made_lines = {a.id: f"- {a.title} ({a.kind}, {self.version_label(a.id)}, {a.status.value}, id {a.id})"
                      for a in made}
        canon = self.app.context.canon_text(project.id, task or project.brief)
        if canon:
            parts.append("Canon (accepted project truth; stay true to it):\n" + canon)
        if creative:
            from .creative.genesis import describe_direction
            text = describe_direction(creative)
            if creative.get("brief"):
                text = f"Chris's original idea, in his words: {creative['brief']}\n\n" + text
            if text:
                parts.append("The creative direction approved with this project:\n" + text)
        if anchors:
            parts.append(("Other " if creative else "") + "Prime artifacts (creative anchors):\n" + "\n".join(
                f"- {a.title} ({a.kind}, id {a.id}){self._anchor_why(a.id, MARK_PRIME)}" for a in anchors[:12]))
        kept_refs = [ref_lines[a.id] for a in refs]
        if kept_refs:
            parts.append("References gathered so far:\n" + "\n".join(kept_refs))
        kept_made = [made_lines[a.id] for a in made]
        if kept_made:
            parts.append("Recent visual work (newest last):\n" + "\n".join(kept_made))
        brain = getattr(self.app, "brain", None)
        if brain is not None:
            # What the project knows from every system that worked on it (Canon is above, in the Collective's words).
            # References, anchors and recent visual work are listed above; materials adds the rest.
            considered = {a.id for a in anchors} | {a.id for a in refs} | {a.id for a in made} | described
            shared = brain.context_block(project.id, include_canon=False, recent=False, material_exclude=considered,
                                         task=task, execution_id=execution_id)
            if shared:
                parts.append(shared)
        objective = self.app.workbench.current_objective(project.id)
        if objective is not None:
            parts.append(f"Current objective: {objective.title}\nDesired outcome: {objective.intent}\nDone when:\n- "
                         + "\n- ".join(objective.completion_criteria))
            lines = []
            for piece in self.app.workbench.list_pieces(objective.id):
                lines.append(f"- {piece.title} — {self.name_of(piece.owner_id)}, {_piece_word(piece.status)}")
            if lines:
                parts.append("Workbench:\n" + "\n".join(lines))
        return "\n\n".join(parts)

    def _anchor_why(self, artifact_id: str, mark: str) -> str:
        """Why Chris marked an anchor, and where it was made, when that was recorded."""
        note = (self.app.ledger.marks(artifact_id).get(mark) or "").strip()
        return f" — why it matters: {note[:300]}" if note else ""

    def _where(self, workspace: Path, roots) -> str:
        lines = [f"Your workspace: {workspace}"]
        if roots:
            lines.append("Approved folders: " + "; ".join(f"{r.path} ({r.mode})" for r in roots))
        lines.append("Anything else needs Chris's approval; if a tool says so, carry on with what you can and report "
                     "what is waiting on him.")
        lines.append(f"Verdell's internals ({self.app.data_dir / 'verdell.db'}, {self.app.backend.home}, credentials) "
                     "are not part of your work; do not read or inspect them. Your tools already file and check work.")
        return "\n".join(lines)

    def _agreement(self, autonomy: AutonomyPolicy, *, background: bool) -> str:
        lines = [
            "You do real work with real tools: files, a terminal, web research, a browser, and any connected "
            "integrations you have been granted. Use them; do not merely describe what you would do.",
            "When you make something meaningful (an image, a document, a report, code, a scene, a research "
            "collection), register it with verdell_artifact_submit so Chris can see it. Do not register scratch or "
            "temporary files. You never accept your own work; Chris or Verdell review decides.",
            "Canon is project truth. Your own runtime notes are not Canon.",
            autonomy.describe(),
        ]
        if background:
            lines.append("Nobody is watching this run live. Finish with a short, plain report of what you did, what "
                         "you made, and anything that needs Chris.")
        else:
            lines.append("Answer conversationally and plainly. Do not mention internal ids, tool names, providers "
                         "or models.")
        return "\n".join(lines)

    def member_prompt(self, member: CollectiveMember, project, autonomy: AutonomyPolicy, *, workspace: Path, roots,
                      background: bool, route=None, task: str = "", execution_id: str = "") -> str:
        identity = self.app.context.member_identity(member.id)
        parts = [identity,
                 "You are a persistent member of Verdell's Collective. Stay yourself: your role, temperament and "
                 "philosophy shape how you work, whichever model voices you."]
        craft = self.craft_block(member, project.id if project is not None else "")
        if craft:
            parts.append(craft)
        if project is not None:
            parts.append(self._project_block(project, task, execution_id))
        studio = self._studio_block(project, member, route)
        if studio:
            parts.append(studio)
        parts.append(self._where(workspace, roots))
        parts.append(self._agreement(autonomy, background=background))
        return "\n\n".join(parts)

    def craft_block(self, member: CollectiveMember, project_id: str) -> str:
        """The craft backing this member here: who they are working as, and its working card. Bounded: the handbook,
        recipes and checks stay behind the craft's tool."""
        backing = self.app.crafts.backing(member.id, _real(project_id))
        if backing is None:
            return ""
        return (f"Craft: you are backed by the {backing.name} (v{backing.version}). You stay {member.name}; the craft is "
                f"what you know how to do well.\n{backing.working_card}")

    def _studio_block(self, project, member: CollectiveMember | None, route) -> str:
        """Creative production and implementation available to this identity here, in working terms."""
        project_id = project.id if project is not None else ""
        lines = []
        how = "native" if route is not None and self.app.backend.native_vision(
            route.route.provider, route.route.model) else ""
        if not how:
            try:
                how = "route" if self.app.route_resolver.resolve_role(project_id, "vision") else "none"
            except Exception:
                how = "none"
        lines.append({"native": "You can see images: verdell_look puts artifacts, files and screenshots in front of "
                                "you. Look before you judge visual work, and judge the whole result against the brief "
                                "(scale, placement, readability, fit), not only the thing you just changed.",
                      "route": "Your model cannot take images; verdell_look has the vision route describe them to "
                               "you. Say so when your judgement rests on its description.",
                      "none": "You cannot see images here (no image-capable model or vision route). Never pretend to "
                              "have looked; judge visual work only from what you can verify."}[how])
        godot_path = self.app.godot.project_path(project_id) if project is not None else ""
        if godot_path:
            lines.append(f"Godot project for this work: {godot_path}. Open the editor with verdell_godot (open) when you "
                         "need it; write scenes (.tscn) and scripts (.gd) with your file tools and use the Godot tools "
                         "to reload, inspect, run and screenshot. Bring artifacts in with verdell_godot import, then "
                         "rescan. After changing something visible, run it, take a game screenshot, look at it, and fix "
                         "what is wrong before you report. Do not restart or quit the editor, and do not launch Godot "
                         "yourself from the terminal; if the Godot tools lose the editor, verdell_godot open brings it "
                         "back.")
        return "Studio:\n- " + "\n- ".join(lines) if lines else ""

    def verdell_prompt(self, project, autonomy: AutonomyPolicy, *, workspace: Path, roots, background: bool,
                       route=None, conversation_id: str = "", task: str = "", execution_id: str = "") -> str:
        base = verdell_system_prompt(project, capable=True)
        parts = [base]
        if project is not None:
            parts.append(self._project_block(project, task, execution_id))
            lab = getattr(self.app, "lab", None)
            if lab is not None and lab.store.is_lab(project.id):
                parts.append(f"This project is also worked in LAB, on its folder {lab.store.project(project.id).folder}. "
                             "Building, running, testing and proving the software happens there; here you keep its "
                             "creative direction and Collective. When Chris wants something built or checked, say "
                             "that LAB is where it happens (he can switch with one click).")
            recent = self.app.brain.recent_block(project.id) if getattr(self.app, "brain", None) else ""
            if recent:
                parts.append(recent)
            from .application.concepting import describe_concept_for_verdell
            concept = describe_concept_for_verdell(self.app, project.id)
            if concept:
                parts.append(concept)
        elif conversation_id:
            from .application.crystallization import describe_idea_for_verdell
            idea = describe_idea_for_verdell(self.app, conversation_id)
            if idea:
                parts.append("Where this idea stands:\n" + idea)
        studio = self._studio_block(project, None, route)
        if studio:
            parts.append(studio)
        collective = self.app.members.list_project(project.id) if project is not None else self.app.members.list()
        if collective:
            parts.append("Collective members you can direct: " + "; ".join(f"{m.name} ({m.role})" for m in collective))
        parts.append(self._where(workspace, roots))
        parts.append(self._agreement(autonomy, background=background))
        # Verdell's own style and, in attention mode, what matters now. Members never receive this.
        from .steering.plan import response_shape
        from .steering.voice import verdell_style
        project_id = project.id if project is not None else ""
        adhd = self.app.interaction.effective(project_id).adhd_mode
        style = verdell_style(self.app, project_id, response=response_shape(task, adhd_mode=adhd, mode="think"))
        if style:
            parts.append(style)
        return "\n\n".join(parts)

    # ── plans ────────────────────────────────────────────────────────────────
    def plan_for(self, record: ExecutionRecord, *, message: str, author: str) -> LaunchPlan:
        project = self.app.projects.get(record.project_id) if record.project_id.startswith("prj_") else None
        member = None if record.member_id == VERDELL_ID else self.app.members.get(record.member_id)
        piece = self.app.workbench.get_piece(record.piece_id) if record.piece_id else None
        autonomy = self.autonomy(project.id if project else "", piece.autonomy_profile if piece else "")
        background = record.kind in BACKGROUND_KINDS
        # Verdell keeps one voice (the conversation route) whether it talks or works in the background.
        role = "conversation" if member is None else "worker"
        route = self.app.route_resolver.resolve(member, project.id if project else "", role=role)
        workspace = Path(record.workspace)
        roots = self.roots(project.id if project else "")
        if member is None:
            # Verdell's own studio folders (conversation scratch, work outside projects) are always its to use.
            from .access import Root
            roots = roots + (Root(self.app.data_dir / "conversations", WRITE),
                             Root(self.app.data_dir / "workspaces" / "_studio", WRITE))
        policy = self._policy(member, autonomy, project.id if project else "", background=background)
        lab = getattr(self.app, "lab", None)
        choice_note = ""
        if not (lab is not None and lab.owns(record.id)):
            # Who does the work, in Chris's words ("use Claude for this"), for any system. LAB applies its own.
            route, choice_note = self._chosen_route(record, member, project, message, route, role)
            route = self._resilient_route(record, member, project, route, role)
        if lab is not None and lab.owns(record.id) and project is not None:
            # A LAB project: its own prompt, a grant shaped by what this turn is for, the model Chris chose if he
            # chose one, and any folder the turn needs (Show Me's evidence).
            launch = lab.shape_launch(record, project, policy=policy, workspace=workspace, roots=roots,
                                      where=self._where(workspace, roots))
            prompt, policy, roots = launch.prompt, launch.policy, tuple(roots) + tuple(launch.roots)
            if launch.route_id:
                try:
                    route = self.app.route_resolver.resolve(None, project.id, override_route_id=launch.route_id,
                                                            role=role)
                except RouteUnavailable as exc:
                    # Never silently: the turn's inspect view shows the automatic route that answered instead.
                    log.warning("the model Chris chose is unavailable (%s); automatic routing answers", exc.reason)
            elif launch.role and launch.role != role:
                # The turn's plan chose another configured role route (a fast one for a small change, a deeper one
                # for architecture). Still configuration: if that route cannot run, Verdell's own route answers.
                try:
                    route = self.app.route_resolver.resolve(None, project.id, role=launch.role)
                except (RouteUnavailable, LookupError) as exc:
                    log.warning("the %s route is unavailable (%s); the standard route answers", launch.role,
                                getattr(exc, "reason", exc))
        elif member is None:
            prompt = self.verdell_prompt(project, autonomy, workspace=workspace, roots=roots, background=background,
                                         route=route, conversation_id=record.conversation_id, task=message,
                                         execution_id=record.id)
            if choice_note:
                prompt += f"\n\nChris asked for a particular model, but {choice_note}. Tell him so in one short line."
        else:
            prompt = self.member_prompt(member, project, autonomy, workspace=workspace, roots=roots,
                                        background=background, route=route, task=message, execution_id=record.id)
        materials = getattr(self.app, "materials", None)
        if materials is not None and project is not None:
            # Whatever project material this execution was handed: read-only copies it alone may open.
            given_roots, given_text = materials.deliver(record)
            if given_text:
                roots = tuple(roots) + given_roots
                prompt += "\n\n" + given_text
        contract = ArtifactContract(purpose=record.title or "work")
        reference_ids: tuple[str, ...] = ()
        if piece is not None and piece.contract_objective_id:
            try:
                contract = self.app.projects.get_objective(piece.contract_objective_id).contract
            except LookupError:
                pass
        if piece is not None:
            # What the piece worked from: the project's Prime Artifacts and what its dependencies made.
            primes = [a.id for a in self.app.ledger.marked(piece.project_id, MARK_PRIME)]
            reference_ids = tuple(dict.fromkeys(primes + [a.id for a in self._dependency_outputs(piece)]))
        return LaunchPlan(
            member_id=record.member_id, project_id=record.project_id, route=route, system_prompt=prompt,
            message=message, policy=policy, workspace=workspace, roots=roots, max_iterations=autonomy.max_iterations,
            contract=contract, palette=project.direction.palette if project else (),
            read_outside=autonomy.read_outside_workspace, consequential=autonomy.consequential_actions,
            opaque_scripts=autonomy.opaque_scripts,
            environment=self.environment(), author=author, reference_ids=reference_ids,
            provenance_extra=self._piece_provenance(record.piece_id),
            origin=launch_origin(),
        )

    def _chosen_route(self, record: ExecutionRecord, member, project, message: str, route, role: str):
        """Automatic unless Chris named a model in this message, or (for Verdell) the project has a standing choice.
        Returns the route to use and, when a named choice cannot be honoured, why."""
        from . import model_choice
        project_id = project.id if project is not None else ""
        request = model_choice.read(message or "")
        choice, note = None, ""
        if request.automatic and project_id:
            model_choice.set_standing(self.app, project_id, None)
        elif request.name:
            choice, why = model_choice.resolve(self.app, request.name)
            if choice is None:
                note = why
            elif request.standing and project_id:
                model_choice.set_standing(self.app, project_id, choice)
        elif member is None and project_id:
            # A standing project choice is Verdell's; Collective members keep the voices they were cast with.
            choice = model_choice.standing(self.app, project_id)
        if choice is None:
            return route, note
        try:
            return self.app.route_resolver.resolve(None, project_id, role=role,
                                                   override_route_id=model_choice.route_id(self.app, choice)), ""
        except (RouteUnavailable, LookupError) as exc:
            return route, f"{choice.label} is not available right now ({getattr(exc, 'reason', exc)})"

    def _resilient_route(self, record: ExecutionRecord, member, project, route, role: str):
        """A fallback this work already moved to stays until the work ends; a route known to be down is not called
        (see verdell.resilience). LAB applies its own, per turn."""
        from .resilience.service import ProviderUnavailable
        project_id = project.id if project is not None else ""
        override = self.app.settings.get(f"fallback:exec:{record.id}") or {}
        if override.get("route_id"):
            try:
                return self.app.route_resolver.resolve(member, project_id, override_route_id=override["route_id"],
                                                       role=role)
            except (RouteUnavailable, LookupError) as exc:
                log.info("the fallback for %s is unavailable (%s); planning afresh", record.id, exc)
                self.app.settings.put(f"fallback:exec:{record.id}", {})
        try:
            return self.app.resilience.preflight(record, route, role=role)
        except ProviderUnavailable as exc:
            raise WorkRefused(str(exc)) from None

    def _piece_provenance(self, piece_id: str) -> dict:
        """The work piece and objective an output serves, so a made thing can be traced back to the workbench."""
        if not piece_id:
            return {}
        try:
            piece = self.app.workbench.get_piece(piece_id)
        except LookupError:
            return {"piece_id": piece_id}
        return {"piece_id": piece.id, "objective_id": piece.objective_id}

    def _launch(self, record: ExecutionRecord, *, message: str, author: str, resume: bool) -> RunningExecution:
        self.app.executions.update_fields(record.id, attempts=record.attempts + 1)
        record = self.app.executions.get(record.id)
        self._open_editor_for(record)
        plan = self.plan_for(record, message=message, author=author)
        return self.app.runner.launch(record, plan, resume=resume)

    def _open_editor_for(self, record: ExecutionRecord) -> None:
        """A level builder's piece needs the editor open before the run starts: a member's program connects to the
        editor's tools once, at launch, so an editor opened later is out of its reach."""
        if record.kind != WorkKind.PIECE.value or not self.app.unreal.settings(record.project_id):
            return
        craft = self.app.crafts.backing(record.member_id, record.project_id)
        if craft is not None and craft.id == "unreal_level_builder":
            self.app.unreal.open(record.project_id, purpose=record.title or "work", unattended=True)

    # ── conversations ────────────────────────────────────────────────────────
    def converse(self, *, scope_key: str, member_id: str, text: str, author: str, project_id: str = "",
                 wait: float | None = None) -> dict:
        """One turn. A turn Chris sends while the previous one is still working steers it (Hermes steer)."""
        wait = self.QUICK_WAIT if wait is None else wait
        conversation = self.app.conversations.open(project_id=scope_key, member_id=member_id)
        last = self._last_chat(conversation)
        if last is not None and last.state is ExecutionState.RUNNING and last.id in self.app.runner.live:
            self.app.conversations.add_message(conversation.id, "user", text)
            self.app.runner.live[last.id].steer(text, Author.parse(author))
            return {"pending": True, "steered": True, "conversation_id": conversation.id}
        self.app.conversations.add_message(conversation.id, "user", text)
        if last is not None and last.state in (ExecutionState.COMPLETED, ExecutionState.INTERRUPTED,
                                               ExecutionState.FAILED):
            if last.kind == WorkKind.OBJECTIVE.value:
                running = self.app.runner.resume(last.id, message=text, author=Author.parse(author))
            else:
                running = self._launch(last, message=text, author=author, resume=True)
        else:
            record = self._new_chat_record(scope_key=scope_key, member_id=member_id, project_id=project_id,
                                           conversation_id=conversation.id)
            self.app.conversations.set_execution(conversation.id, record.id)
            first = text if member_id == VERDELL_ID else f"Chris: {text}"
            running = self._launch(record, message=first, author=author, resume=False)
        outcome = running.wait(wait) if wait > 0 else None
        if outcome is None:
            return {"pending": True, "conversation_id": conversation.id, "execution_id": running.execution_id}
        messages = self.app.conversations.messages(conversation.id)
        reply = next((m.content for m in reversed(messages) if m.role == "assistant"), "")
        return {"pending": False, "reply": reply, "conversation_id": conversation.id,
                "execution_id": running.execution_id, "outcome": outcome}

    def start_conversation_turn(self, *, scope_key: str, text: str, project_id: str = "",
                                role: str = "conversation") -> RunningExecution:
        conversation = self.app.conversations.open(project_id=scope_key, member_id=VERDELL_ID)
        record = self._new_chat_record(scope_key=scope_key, member_id=VERDELL_ID, project_id=project_id,
                                       conversation_id=conversation.id)
        self.app.conversations.set_execution(conversation.id, record.id)
        return self._launch(record, message=text, author="human:chris", resume=False)

    def _last_chat(self, conversation) -> ExecutionRecord | None:
        """The execution that carries this conversation. Never a work piece, task, schedule run or Council voice:
        talking to a member must not resume (or overwrite) work that member did elsewhere."""
        chat_kinds = CHAT_KINDS + (WorkKind.OBJECTIVE.value,)
        lab = getattr(self.app, "lab", None)
        # A project worked in both systems shares one conversation; LAB's executions in it are LAB's own.
        theirs = (lambda record_id: lab.owns(record_id)) if lab is not None else (lambda record_id: False)
        if conversation.execution_id:
            try:
                record = self.app.executions.get(conversation.execution_id)
                if record.kind in chat_kinds and record.member_id == conversation.member_id and not theirs(record.id):
                    return record
            except LookupError:
                pass
        records = [e for e in self.app.executions.list_project(conversation.project_id)
                   if e.member_id == conversation.member_id and e.kind in chat_kinds and not theirs(e.id)
                   and (not e.conversation_id or e.conversation_id == conversation.id)]
        return records[-1] if records else None

    def _new_chat_record(self, *, scope_key: str, member_id: str, project_id: str,
                         conversation_id: str) -> ExecutionRecord:
        project = self.app.projects.get(project_id) if project_id.startswith("prj_") else None
        if member_id == VERDELL_ID:
            workspace = project.workspace if project else self.app.data_dir / "conversations" / scope_key
            kind, title = WorkKind.CONVERSATION.value, "Conversation with Verdell"
        else:
            if project is None:
                raise WorkRefused("a member conversation belongs to a project")
            workspace, kind = project.workspace, WorkKind.MEMBER_CHAT.value
            title = f"Conversation with {self.name_of(member_id)}"
        member = None if member_id == VERDELL_ID else self.app.members.get(member_id)
        policy = self._policy(member, self.autonomy(project_id), project_id, background=False)
        return self.app.executions.create(project_id=scope_key if member_id == VERDELL_ID else project.id,
                                          member_id=member_id, objective_id="", handoff_id="",
                                          tool_policy=policy.as_dict(), workspace=str(workspace), kind=kind,
                                          title=title, conversation_id=conversation_id)

    # ── background work ──────────────────────────────────────────────────────
    def start_task(self, *, title: str, instructions: str, member_id: str = VERDELL_ID, project_id: str = "",
                   kind: str = WorkKind.TASK.value, schedule_id: str = "", conversation_id: str = "",
                   author: str = "human:chris", autonomous: bool = False, piece_id: str = "",
                   objective_id: str = "") -> ExecutionRecord:
        project_id = project_id if (project_id or "").startswith("prj_") else ""
        autonomy = self.autonomy(project_id)
        if not self._spend_ok(autonomy):
            self._budget_item(project_id)
            raise WorkRefused("today's spending limit has been reached")
        member = None if member_id == VERDELL_ID else self.app.members.get(member_id)
        project = self.app.projects.get(project_id) if project_id else None
        if project is not None:
            workspace = project.workspace
        else:
            workspace = self.app.data_dir / "workspaces" / "_studio" / _slug(title)
        policy = self._policy(member, autonomy, project_id, background=True)
        record = self.app.executions.create(project_id=project_id, member_id=member_id, objective_id=objective_id,
                                            handoff_id="", tool_policy=policy.as_dict(), workspace=str(workspace),
                                            kind=kind, title=title[:200], piece_id=piece_id, schedule_id=schedule_id,
                                            conversation_id=conversation_id, instructions=instructions)
        message = self._task_message(record)
        try:
            self._launch(record, message=message, author=author, resume=False)
        except Exception as exc:
            self._start_failed(record, exc)
            raise
        return self.app.executions.get(record.id)

    def _task_message(self, record: ExecutionRecord) -> str:
        who = "Scheduled run" if record.kind == WorkKind.SCHEDULED.value else "Work"
        parts = [f"{who}: {record.title}", record.instructions]
        if record.kind == WorkKind.SCHEDULED.value:
            parts.append(f"This run was started by a schedule at {datetime.now().strftime('%A %B %-d, %-I:%M %p')}. "
                         "Nobody is waiting live; do the work and end with the report.")
        return "\n\n".join(p for p in parts if p)

    def run_piece(self, piece_id: str, *, author: str = "human:chris", autonomous: bool = False) -> ExecutionRecord:
        """Start one work piece as its owner. Only this piece: nothing else on the workbench starts because of it.

        A piece runs when it is queued (or stopped, or waiting on a fixed setting) and every piece it depends on is
        complete. A piece already running returns its execution; a finished piece is not redone (ask for a revision
        of what it made instead); a piece whose failed attempt Verdell is about to retry is left to that retry.
        """
        self.app.review_loop.ensure_criteria(piece_id)  # may ask a model: never while holding the lock
        return self._prepare_piece(piece_id, author=author, autonomous=autonomous)()

    def _start_item(self, piece, project) -> dict:
        detail = f"{self.name_of(piece.owner_id)} is ready to begin this piece."
        criteria = self.app.review_loop.criteria(piece.id)
        if criteria:
            detail += "\nIt will be graded against:\n" + "\n".join(f"- {c}" for c in criteria)
        return {"kind": att.START, "title": f"Start “{piece.title}”?", "project_id": project.id, "detail": detail}

    def _prepare_piece(self, piece_id: str, *, author: str, autonomous: bool):
        """Everything in :meth:`run_piece` that must be atomic. Returns the launch to make once the lock is released.

        Building a worker's prompt and starting its program take time, so no launch is made while ``_lock`` is held.
        """
        with self._lock:
            workbench = self.app.workbench
            piece = workbench.get_piece(piece_id)
            project = self.app.projects.get(piece.project_id)
            objective = workbench.get_objective(piece.objective_id)
            if piece.id in self._starting:
                current = self.app.executions.get(piece.execution_id) if piece.execution_id else None
                if current is not None:
                    return lambda: current
                raise WorkRefused(f"“{piece.title}” is already starting")
            current = None
            if piece.execution_id:
                try:
                    current = self.app.executions.get(piece.execution_id)
                except LookupError:
                    current = None
            if current is not None and (current.state is ExecutionState.RUNNING or current.id in self.app.runner.live):
                return lambda: current
            if piece.status == PIECE_COMPLETE:
                raise WorkRefused(f"“{piece.title}” is already finished; ask for a revision of what it made")
            if piece.status == PIECE_ACTIVE and current is not None and \
                    time.time() - current.updated_at < self.RETRY_WINDOW:
                raise WorkRefused(f"“{piece.title}” is already being retried")
            pieces = {p.id: p for p in workbench.list_pieces(objective.id)}
            waiting = [pieces[d].title for d in piece.dependency_ids
                       if d in pieces and pieces[d].status != PIECE_COMPLETE]
            if waiting:
                raise WorkRefused(f"“{piece.title}” waits on " + ", ".join(f"“{t}”" for t in waiting))
            if not self.app.concepts.production_eligible(project.id):
                raise WorkRefused("concept direction has not been established")
            autonomy = self.autonomy(project.id, piece.autonomy_profile)
            if not self._spend_ok(autonomy):
                self._budget_item(project.id)
                raise WorkRefused("today's spending limit has been reached")
            if autonomous and autonomy.confirm_starts:
                self.app.attention.raise_item(
                    needs_user=True, dedupe_key=f"start:{piece.id}", piece_id=piece.id,
                    **self._start_item(piece, project))
                # An explicit "ask before starting" setting is Chris's.
                raise WorkRefused("autonomy asks Chris before starting work")
            member = self.app.members.get(piece.owner_id)
            subscription = self._subscription(member, project.id)
            over = self.app.usage.hold(piece, subscription) or self.app.usage.pause(piece, (subscription,), "start")
            if over:
                raise WorkRefused(over)
            self.app.attention.resolve_key(f"start:{piece.id}", "started")
            self.app.attention.resolve_key(f"blocked:{piece.id}", "restarted")
            if current is not None and current.member_id == member.id and piece.status in (PIECE_BLOCKED, PIECE_NEEDS_YOU) \
                    and current.hermes_session_id and self.app.backend.transcript(current.hermes_session_id):
                # Stopped work picks up in its own session, with what it already did, rather than starting over.
                def pick_up() -> ExecutionRecord:
                    try:
                        self.resume(current.id, "Try again. Check what is already done, pick up where the work "
                                                "stopped, and finish.", author)
                    except Exception as exc:
                        self._start_failed(current, exc)
                        raise
                    return self.app.executions.get(current.id)
                return self._launching(piece.id, pick_up)
            if not piece.contract_objective_id:
                contract = self.app.projects.add_objective(
                    project_id=project.id, title=piece.title, description=piece.description,
                    assigned_member_id=member.id,
                    contract=ArtifactContract(purpose=piece.artifact_expectation or piece.title,
                                              requirements=tuple(objective.completion_criteria)))
                piece = workbench.update_piece(piece.id, contract_objective_id=contract.id)
            policy = self._policy(member, autonomy, project.id, background=True)
            record = self.app.executions.create(
                project_id=project.id, member_id=member.id, objective_id=piece.contract_objective_id, handoff_id="",
                tool_policy=policy.as_dict(), workspace=str(project.workspace), kind=WorkKind.PIECE.value,
                title=piece.title, piece_id=piece.id)
            workbench.update_piece(piece.id, status=PIECE_ACTIVE, execution_id=record.id)

            def begin() -> ExecutionRecord:
                try:
                    self._launch(record, message=self._piece_message(piece, objective, project, record.id),
                                 author=author, resume=False)
                except Exception as exc:
                    self._start_failed(record, exc)
                    raise
                return self.app.executions.get(record.id)
            return self._launching(piece.id, begin)

    def _launching(self, piece_id: str, launch):
        """Mark a piece as starting (under the lock) and return ``launch`` wrapped to clear the mark when it is done."""
        self._starting.add(piece_id)

        def run():
            try:
                return launch()
            finally:
                with self._lock:
                    self._starting.discard(piece_id)
        return run

    #: A failed piece whose execution changed this recently is still Verdell's to retry (the ladder waits ≤ 60 s).
    RETRY_WINDOW = 90.0
    #: How much of a finished dependency's text output a piece receives inline.
    DEPENDENCY_TEXT = 4000
    DEPENDENCY_TEXT_TOTAL = 12000

    def _dependency_outputs(self, piece) -> list:
        """What the pieces this one depends on made and still stands: not rejected, superseded or a companion file,
        and only the latest take of each."""
        from .artifacts.models import ArtifactStatus
        outputs = []
        for dep_id in piece.dependency_ids:
            try:
                done = self.app.workbench.get_piece(dep_id)
            except LookupError:
                continue
            if done.status != PIECE_COMPLETE or not done.execution_id:
                continue
            for artifact in self.app.ledger.list_execution(done.execution_id):
                if artifact.kind == "reference" or artifact.status in (ArtifactStatus.REJECTED,
                                                                        ArtifactStatus.SUPERSEDED):
                    continue
                if self._is_companion(artifact.id):
                    continue
                family = self._version_family(artifact.id)
                if len(family) > 1 and family[-1].id != artifact.id:
                    continue
                outputs.append(artifact)
        return outputs

    def _piece_message(self, piece, objective, project, execution_id: str = "") -> str:
        pieces = {p.id: p for p in self.app.workbench.list_pieces(objective.id)}
        parts = [f"Work piece: {piece.title}", piece.description]
        if piece.artifact_expectation:
            parts.append(f"It should produce: {piece.artifact_expectation}")
        parts.append(f"This serves the objective “{objective.title}”: {objective.intent}")
        criteria = self.app.review_loop.criteria(piece.id)
        if criteria:
            parts.append("Acceptance criteria. Verdell grades the files you register against these, not your report:\n"
                         + "\n".join(f"- {c}" for c in criteria))
        budget = self.DEPENDENCY_TEXT_TOTAL
        outputs = self._dependency_outputs(piece)
        for dep in piece.dependency_ids:
            done = pieces.get(dep)
            if done is None or done.status != PIECE_COMPLETE:
                continue
            lines = [f"Finished before this — “{done.title}” by {self.name_of(done.owner_id)}:"]
            if done.result:
                lines.append(f"Their report: {done.result[:1500]}")
            for artifact in (a for a in outputs if a.execution_id == done.execution_id):
                label = f"Output “{artifact.title}” ({artifact.kind}, {artifact.status.value}, id {artifact.id})"
                if is_text_media(artifact.media_type) and budget > 0:
                    body = self.app.ledger.bytes_of(artifact.id).decode("utf-8", errors="replace")
                    shown = body[:min(self.DEPENDENCY_TEXT, budget)]
                    budget -= len(shown)
                    more = "\n[… continues; read the whole artifact by its id]" if len(shown) < len(body) else ""
                    lines.append(f"{label}:\n{shown}{more}")
                elif artifact.media_type.startswith(("image/", "video/")):
                    lines.append(f"{label}: look at it with verdell_look before building on it.")
                else:
                    lines.append(f"{label}: read it by its id.")
            parts.append("\n".join(lines))
        parts.append("Do the work now. Register what you make. End with a short report.")
        return "\n\n".join(p for p in parts if p)

    def add_piece(self, project_id: str, *, title: str, description: str, owner: str, expectation: str = ""):
        objective = self.app.workbench.current_objective(project_id) if project_id else None
        if objective is None:
            raise LookupError("this project has no current objective")
        owner_id = self.member_id_for(owner, project_id)
        if owner_id == VERDELL_ID:
            raise WorkbenchInvalid("a work piece is owned by a Collective member")
        return self.app.workbench.add_piece(objective_id=objective.id, title=title, description=description,
                                            owner_id=owner_id, artifact_expectation=expectation)

    def _start_failed(self, record: ExecutionRecord, exc: Exception) -> None:
        from .routing import RouteUnavailable
        self.app.executions.set_state(record.id, ExecutionState.FAILED, summary=str(exc)[:1000])
        if record.piece_id:
            self.app.workbench.update_piece(record.piece_id, status=PIECE_NEEDS_YOU if isinstance(exc, RouteUnavailable)
                                            else PIECE_BLOCKED, result=str(exc)[:1000])
        if isinstance(exc, RouteUnavailable):
            who = self.name_of(record.member_id)
            self.app.attention.raise_item(
                kind=att.CREDENTIAL, needs_user=True, project_id=record.project_id if record.project_id.startswith("prj_") else "",
                title=f"{who} can't reach a model", execution_id=record.id, piece_id=record.piece_id,
                detail=f"{exc.reason or exc}. Configure it in Settings → Models, then retry.",
                dedupe_key=f"credential:{record.member_id}:{exc.account or exc.category}")

    # ── control ──────────────────────────────────────────────────────────────
    def resume(self, execution_id: str, message: str, author: str, *, raw: bool = False) -> RunningExecution:
        record = self.app.executions.get(execution_id)
        if record.id in self.app.runner.live:
            raise ValueError("that work is already running")
        if record.piece_id:
            self.app.workbench.update_piece(record.piece_id, status=PIECE_ACTIVE)
        text = message if raw or record.kind in CHAT_KINDS else f"[Direction from {author}] {message}"
        try:
            return self._launch(record, message=text, author=author, resume=True)
        except Exception as exc:
            if record.piece_id:  # never leave a piece marked as being worked on when nothing started
                self._start_failed(record, exc)
            raise

    def guide(self, execution_id: str, text: str, author: str) -> dict:
        record = self.app.executions.get(execution_id)
        running = self.app.runner.live.get(record.id)
        if running is not None:
            running.steer(text, Author.parse(author))
            return {"guided": record.title, "delivered": "at the next step"}
        self.resume(record.id, text, author)
        return {"guided": record.title, "delivered": "resumed with this guidance"}

    def stop(self, execution_id: str, author: str) -> dict:
        record = self.app.executions.get(execution_id)
        running = self.app.runner.live.get(record.id)
        if running is None:
            return {"stopped": record.title, "note": "it was not running"}
        running.interrupt(f"stopped by {author}", Author.parse(author))
        return {"stopped": record.title}

    def retry(self, execution_id: str, author: str) -> dict:
        record = self.app.executions.get(execution_id)
        if record.piece_id and record.state is ExecutionState.FAILED and record.attempts <= 1 and not \
                self.app.backend.transcript(record.hermes_session_id):
            new = self.run_piece(record.piece_id, author=author)
            return {"retried": new.title}
        self.resume(record.id, "Try again. Pick up where the work stopped.", author)
        return {"retried": record.title}

    def hand_over(self, project_id: str, on: bool, author: str) -> dict:
        if project_id and not self.app.concepts.production_eligible(project_id):
            raise WorkRefused("concept direction has not been established")
        objective = self.app.workbench.current_objective(project_id) if project_id else None
        if objective is None:
            raise LookupError("this project has no current objective to hand over")
        self.app.workbench.set_handed_over(objective.id, on)
        started = self.dispatch(project_id, author=author) if on else []
        self.app.attention.record_outcome(
            kind="decision", project_id=project_id, title="The Collective is carrying the work" if on
            else "Chris is steering the work", summary=objective.title)
        return {"handed_over": on, "started": started}

    def dispatch(self, project_id: str, *, author: str = "system:verdell") -> list[str]:
        """Start ready pieces for a handed-over objective, within the concurrency budget."""
        self._write_criteria(project_id)
        prepared = []
        with self._lock:
            objective = self.app.workbench.current_objective(project_id)
            if objective is None or not objective.handed_over:
                return []
            if not self.app.concepts.production_eligible(project_id):
                return []
            autonomy = self.autonomy(project_id)
            if not autonomy.continue_work:
                return []
            limit = int(self.app.settings.get("work:max_parallel") or 2)
            running = [p for p in self.app.workbench.list_pieces(objective.id) if p.status == PIECE_ACTIVE]
            for piece in self.app.workbench.ready_pieces(objective.id):
                if len(running) + len(prepared) >= limit:
                    break
                try:
                    prepared.append((piece, self._prepare_piece(piece.id, author=author, autonomous=True)))
                except (WorkRefused, LookupError, ValueError) as exc:
                    log.info("not starting %s: %s", piece.title, exc)
                except Exception as exc:
                    log.info("could not start %s: %s", piece.title, exc)
        started = []
        for piece, launch in prepared:  # the lock is released: launching takes time
            try:
                launch()
                started.append(piece.title)
            except (WorkRefused, LookupError, ValueError) as exc:
                log.info("not starting %s: %s", piece.title, exc)
            except Exception as exc:
                log.info("could not start %s: %s", piece.title, exc)
        return started

    def _write_criteria(self, project_id: str) -> None:
        objective = self.app.workbench.current_objective(project_id) if project_id else None
        if objective is None or not objective.handed_over or not self.app.review_loop.enabled(project_id):
            return
        for piece in self.app.workbench.ready_pieces(objective.id):
            try:
                self.app.review_loop.ensure_criteria(piece.id)
            except Exception:
                log.exception("writing criteria for %s failed", piece.title)

    # ── finishing and the ladder ─────────────────────────────────────────────
    def _finished(self, running: RunningExecution, outcome: ExecutionOutcome) -> None:
        record = self.app.executions.get(running.execution_id)
        try:
            # No line of gameplay work it opened and never played.
            self.app.gameplay.close_execution(record.id)
        except Exception:
            log.exception("closing gameplay work for %s failed", record.id)
        if outcome.state is ExecutionState.COMPLETED:
            self._defer(lambda: self._redeliver(record.id, outcome.segment_seq), 0.5)
            try:
                # A finished run is the evidence its route works; a conversation's fallback lasted for its turn only.
                self.app.resilience.succeeded(record)
                if record.kind in CHAT_KINDS and not (getattr(self.app, "lab", None) and self.app.lab.owns(record.id)):
                    self.app.settings.put(f"fallback:exec:{record.id}", {})
            except Exception:
                log.exception("recording provider health for %s failed", record.id)
        if record.kind in CHAT_KINDS:
            self._finish_chat(record, outcome)
        elif record.kind in BACKGROUND_KINDS:
            if outcome.state is ExecutionState.COMPLETED:
                self._finish_work(record, outcome)
            elif outcome.state is ExecutionState.INTERRUPTED:
                self._stopped_work(record)
            else:
                self._failed_work(record, outcome)

    def _redeliver(self, execution_id: str, segment_seq: int) -> None:
        """News that reached a run as it was ending (a helper result, finished work) was never
        read. Deliver it by resuming the work, so nothing it was waiting for is silently lost."""
        from .executions import DirectionStatus
        record = self.app.executions.get(execution_id)
        if record.id in self.app.runner.live or record.state is not ExecutionState.COMPLETED:
            return
        missed = [d for d in self.app.executions.directions(record.id, kind=DirectionKind.STEER)
                  if d.author.kind == "system" and d.author.id == "runtime" and d.segment_seq == segment_seq
                  and d.status in (DirectionStatus.APPLIED, DirectionStatus.FAILED)]
        if not missed:
            return
        for direction in missed:
            self.app.executions.mark_direction(direction.id, DirectionStatus.FAILED, evidence="redelivered by resume")
        # Each missed message was already allowed where it came from; redelivering it is not a new wake.
        self._wake(record.id, "\n\n".join(d.text for d in missed), bounded=False)

    def _finish_chat(self, record: ExecutionRecord, outcome: ExecutionOutcome) -> None:
        from .application.product import public_text
        if not record.conversation_id:
            return
        text = outcome.final_text
        if outcome.state is ExecutionState.INTERRUPTED and not text.strip():
            text = "Stopped."
        elif outcome.error and not text.strip():
            if self._provider_failed(record, outcome):
                return  # said in one line (or left to LAB), and retried, moved or waiting
            failure = classify_failure(outcome.error)
            from .resilience.failures import redact
            text = ("I ran out of steps before finishing. Say “continue” and I'll pick it up." if failure == "budget"
                    else public_text(redact(outcome.error)))
        reply = public_text(text or "I wasn't able to finish that turn.")
        # A Collective member answering in a project's own conversation speaks as themselves.
        author = ""
        if record.member_id and record.member_id != VERDELL_ID:
            conversation = self.app.conversations.get(record.conversation_id)
            if conversation.member_id == VERDELL_ID:
                author = self.name_of(record.member_id)
        self.app.conversations.add_message(record.conversation_id, "assistant", reply, author=author)
        segment = self.app.executions.segments(record.id)[-1]["seq"] if self.app.executions.segments(record.id) else 0
        # What this turn made: a conversation's earlier turns (and companion files) are not news again.
        artifacts = [a for a in self.app.ledger.list_execution(record.id)
                     if self.app.ledger.provenance(a.id).segment_seq == segment and not self._is_companion(a.id)]
        # Runtime work (commands, research, files), not Verdell bookkeeping such as listing schedules.
        tool_calls = [e for e in self.app.executions.tool_events(record.id)
                      if e["phase"] == "start" and e["segment_seq"] == segment
                      and not e["executed_tool"].startswith("verdell_")]
        if artifacts:
            self.app.attention.record_outcome(
                kind="artifact", title=f"{self.name_of(record.member_id)} made " + ", ".join(a.title for a in artifacts[-3:]),
                summary=reply[:400], project_id=_project(record), member_id=record.member_id, execution_id=record.id,
                artifact_ids=tuple(a.id for a in artifacts))
        elif outcome.state is ExecutionState.COMPLETED and len(tool_calls) >= 3:
            # Real work done in conversation (research, inspecting a repo, running tests) is an outcome too.
            asked = next((m.content for m in reversed(self.app.conversations.messages(record.conversation_id))
                          if m.role == "user"), "")
            title = " ".join(asked.split())[:90] or record.title
            self.app.attention.record_outcome(kind="work", title=f"{self.name_of(record.member_id)}: {title}",
                                              summary=reply[:500], project_id=_project(record),
                                              member_id=record.member_id, execution_id=record.id)
        if record.member_id == VERDELL_ID:
            try:
                self.app.product.after_verdell_turn(record.conversation_id)
            except Exception:
                log.exception("post-turn consideration failed")

    def _finish_work(self, record: ExecutionRecord, outcome: ExecutionOutcome) -> None:
        from .application.product import public_text
        summary = public_text(outcome.final_text or "Finished.")
        artifacts = self._harvest(record, summary)
        who = self.name_of(record.member_id)
        project_id = _project(record)
        reviewed = bool(record.piece_id) and self.app.review_loop.enabled(project_id)
        if record.piece_id and (not artifacts or (reviewed and not self.app.review_loop.pending(record.id))):
            self._finished_without_output(record, summary)
            return
        if reviewed:
            # Finished is not accepted: the piece stays open until Verdell has looked at the files.
            self.app.workbench.update_piece(record.piece_id, status=PIECE_ACTIVE, result=summary[:6000],
                                            attempts=record.attempts)
            self._defer(lambda: self.app.review_loop.review(record.id, summary))
            return
        if record.piece_id:
            try:
                # A piece that answered another craft's handoff closes that handoff too.
                self.app.gameplay.piece_finished(record.piece_id, PIECE_COMPLETE)
            except Exception:
                log.exception("closing the cross-craft handoff for piece %s failed", record.piece_id)
            piece = self.app.workbench.update_piece(record.piece_id, status=PIECE_COMPLETE, result=summary[:6000],
                                                    attempts=record.attempts)
            self.app.attention.record_outcome(kind="work", title=f"{who} finished “{piece.title}”", summary=summary[:600],
                                              project_id=project_id, member_id=record.member_id,
                                              execution_id=record.id, artifact_ids=tuple(a.id for a in artifacts))
            self._maybe_objective_complete(piece.objective_id)
            self._defer(lambda: self.dispatch(project_id))
        else:
            label = "Scheduled run" if record.kind == WorkKind.SCHEDULED.value else "Finished"
            made = [a for a in artifacts if not self._is_companion(a.id)]
            title = f"{label}: {record.title}"
            if made and self.app.settings.get(f"production:request:{record.id}"):
                title = f"{who} made " + ", ".join(a.title for a in made[:3])
            self.app.attention.record_outcome(kind="schedule" if record.kind == WorkKind.SCHEDULED.value else "work",
                                              title=title, summary=summary[:600],
                                              project_id=project_id, member_id=record.member_id,
                                              execution_id=record.id, artifact_ids=tuple(a.id for a in artifacts))
        for key in (f"blocked:{record.id}", f"blocked:{record.piece_id}"):
            self.app.attention.resolve_key(key, "finished")
        if record.conversation_id:
            made = f"\n\nFiled: {', '.join(a.title for a in artifacts[:4])}." if artifacts else ""
            if record.kind == WorkKind.SCHEDULED.value:
                message = f"**{record.title}**\n\n{summary[:3000]}{made}"
            else:
                message = f"{who} finished “{record.title}”.\n\n{summary[:1500]}{made}"
            self._report_to_conversation(record, message)

    #: How many times finished work may wake Verdell in one conversation before Chris speaks again.
    MAX_CONVERSATION_WAKES = 4

    def _report_to_conversation(self, record: ExecutionRecord, message: str) -> None:
        """Work Verdell started from a conversation reports back through Verdell, who can then take the next step
        it promised. Schedules, and anything past the wake bound, post the report as it is."""
        conversation = self.app.conversations.get(record.conversation_id)
        chat = self._last_chat(conversation) if record.kind == WorkKind.TASK.value and \
            conversation.member_id == VERDELL_ID else None
        if chat is not None and self._conversation_wake_allowed(conversation):
            text = (f"[Background work you started has an outcome]\n{message}\n\nTell Chris briefly what came of it, "
                    "and if you said you would do something next once this was done, do it now.")
            running = self.app.runner.live.get(chat.id)
            try:
                if running is not None:
                    running.steer(text, Author("system", "runtime"))
                else:
                    self.resume(chat.id, text, "system:runtime", raw=True)
                return
            except Exception as exc:
                log.info("could not wake the conversation for %s: %s", record.id, exc)
        self.app.conversations.add_message(record.conversation_id, "assistant", message)

    def _conversation_wake_allowed(self, conversation) -> bool:
        spoken = sum(1 for m in self.app.conversations.messages(conversation.id) if m.role == "user")
        key = f"wakes:conversation:{conversation.id}"
        state = self.app.settings.get(key) or {}
        wakes = int(state.get("wakes") or 0) if state.get("spoken") == spoken else 0
        if wakes >= self.MAX_CONVERSATION_WAKES:
            return False
        self.app.settings.put(key, {"spoken": spoken, "wakes": wakes + 1})
        return True

    def _harvest(self, record: ExecutionRecord, summary: str) -> list:
        """Meaningful outputs of a finished run: what was registered, else what was written, else the report."""
        artifacts = self.app.ledger.list_execution(record.id)
        if artifacts:
            return artifacts
        workspace = Path(record.workspace)
        written = self.app.backend.written_paths(self.app.executions.tool_events(record.id))
        filed = []
        for raw in written[:8]:
            path = Path(raw).expanduser()
            path = path if path.is_absolute() else workspace / path
            try:
                rel = str(path.resolve().relative_to(workspace.resolve()))
            except (ValueError, OSError):
                continue
            if not path.is_file() or path.suffix.lower() not in _MEANINGFUL_SUFFIXES or _SCRATCH.search(rel):
                continue
            media_type = media_type_for(str(path), "document")
            data = path.read_bytes()
            if len(data) > (512_000 if is_text_media(media_type) else 25_000_000):
                continue
            filed.append(self._record_artifact(record, data=data, kind=_kind_for_media(media_type),
                                               title=path.name, media_type=media_type,
                                               source_tool="write", source_path=rel))
        if filed:
            return filed
        if len(summary) >= 400:
            stamp = datetime.now().strftime("%b %-d, %-I:%M %p")
            title = f"{record.title} — {stamp}" if record.kind == WorkKind.SCHEDULED.value else record.title
            return [self._record_artifact(record, data=summary.encode(), kind="report", title=title,
                                          media_type="text/markdown", source_tool="final_report")]
        return []

    def _record_artifact(self, record: ExecutionRecord, *, data: bytes, kind: str, title: str, media_type: str,
                         source_tool: str = "", source_path: str = "", extra: dict | None = None):
        segments = self.app.executions.segments(record.id)
        last = segments[-1] if segments else {"seq": 0, "route": {}}
        return self.app.ledger.record(
            data=data, kind=kind, title=title[:200], media_type=media_type,
            provenance={"project_id": _project(record), "member_id": record.member_id, "execution_id": record.id,
                        "hermes_session_id": record.hermes_session_id, "segment_seq": last["seq"],
                        "route": last["route"], "executed_tool": "verdell_capture", "source_tool": source_tool,
                        "source_path": source_path, "contract": ArtifactContract(purpose=record.title or "work"),
                        "extra": {"captured_by": "verdell", "piece_id": record.piece_id,
                                  **self._piece_provenance(record.piece_id),
                                  "schedule_id": record.schedule_id, **(extra or {})}})

    def _finished_without_output(self, record: ExecutionRecord, summary: str) -> None:
        """The run ended cleanly but left nothing the piece can stand on. That is not a finished piece: nudge the
        member to make and file it (bounded by the retry budget), then show it as stopped. Never a question for
        Chris, and nothing that depends on this piece starts."""
        piece = self.app.workbench.get_piece(record.piece_id)
        autonomy = self.autonomy(_project(record), piece.autonomy_profile)
        what = piece.artifact_expectation or piece.title
        if record.attempts <= autonomy.max_retries:
            self._defer(lambda: self._safe_resume(
                record.id, f"You ended without filing anything for this piece. It needs: {what}. Make it now and "
                           "register it with verdell_artifact_submit (a written piece can be registered as a "
                           "document). Then end with a short report."), 1.0)
            return
        who = self.name_of(record.member_id)
        detail = f"The work ended {record.attempts} time(s) without a filed result ({what})."
        self.app.workbench.update_piece(piece.id, status=PIECE_BLOCKED,
                                        result=f"Finished without a result. {summary[:600]}".strip())
        self.app.attention.raise_item(
            kind=att.BLOCKED, needs_user=False, project_id=_project(record),
            title=f"{who} couldn't finish “{record.title}”", detail=detail, execution_id=record.id,
            piece_id=record.piece_id, dedupe_key=f"blocked:{record.piece_id}")

    def _maybe_objective_complete(self, objective_id: str) -> None:
        objective = self.app.workbench.get_objective(objective_id)
        pieces = self.app.workbench.list_pieces(objective.id)
        if pieces and all(p.status == PIECE_COMPLETE for p in pieces):
            self.app.attention.raise_item(
                kind=att.COMPLETION, needs_user=True, project_id=objective.project_id,
                title=f"“{objective.title}” is ready for you",
                detail="Every work piece is finished. Review the deliverables and confirm the objective is done, "
                       "or ask for changes.",
                dedupe_key=f"completion:{objective.id}", payload={"objective_id": objective.id})

    def _stopped_work(self, record: ExecutionRecord) -> None:
        if record.piece_id:
            self.app.workbench.update_piece(record.piece_id, status=PIECE_QUEUED, result="Stopped before finishing.")
        self.app.attention.record_outcome(kind="stopped", title=f"Stopped: {record.title}", summary="",
                                          project_id=_project(record), member_id=record.member_id,
                                          execution_id=record.id)

    def _failed_work(self, record: ExecutionRecord, outcome: ExecutionOutcome) -> None:
        if record.piece_id:
            # A run that ended against a nearly full five-hour window waits for it; no retry, switch or question.
            piece = self.app.workbench.get_piece(record.piece_id)
            subscription = self._subscription(self.app.members.get(record.member_id), _project(record))
            if self.app.usage.pause(piece, (subscription,), "resume", record.id,
                                    "A usage limit paused you. Check what is already done, continue and finish."):
                return
        if self._provider_failed(record, outcome):
            return  # a provider problem: retried, continued on a fallback, or waiting on Chris or the provider
        piece = self.app.workbench.get_piece(record.piece_id) if record.piece_id else None
        project_id = _project(record)
        autonomy = self.autonomy(project_id, piece.autonomy_profile if piece else "")
        failure = classify_failure(outcome.error)
        others = []
        if piece is not None:
            # Hand work only to someone who has not tried this piece: a route that fails for everyone must end in
            # STOPPED, not pass the piece around the Collective forever.
            tried = {e.member_id for e in self.app.executions.for_piece(piece.id)}
            others = [m for m in self.app.members.list_project(project_id)
                      if m.id != piece.owner_id and m.id not in tried]
        step = next_step(autonomy, attempts=record.attempts, failure=failure, handoff_available=bool(others))
        who = self.name_of(record.member_id)
        error = (outcome.error or "ran out of steps").strip()[:600]
        log.info("work %s failed (%s): step %s", record.id, failure, step)
        if failure == "config":
            # Whatever happens to this piece of work, the member's model setting is broken until Chris fixes it.
            self.app.attention.raise_item(
                kind=att.CREDENTIAL, needs_user=True, project_id=project_id,
                title=f"{who}'s model setting doesn't work",
                detail=f"{error}\nChoose a model the provider serves in the Collective (Model) or Settings → Models.",
                dedupe_key=f"config:{record.member_id}")
        if step == NEEDS_YOU:
            if piece is not None:
                self.app.workbench.update_piece(piece.id, status=PIECE_NEEDS_YOU, result=error)
            self.app.attention.raise_item(
                kind=att.CREDENTIAL, needs_user=True, project_id=project_id, title=f"{who} can't reach a model",
                detail=f"{error}\nFix the provider in Settings → Models, then retry.", execution_id=record.id,
                piece_id=record.piece_id, dedupe_key=f"credential:{record.member_id}")
            return
        if step == RETRY:
            delay = min(60.0, 4.0 * record.attempts)
            self._defer(lambda: self._safe_resume(record.id, "Continue the work from where it stopped. "
                                                  f"(The last attempt ended: {error[:200]})"), delay)
            return
        if step == VARY:
            self._defer(lambda: self._safe_resume(
                record.id, f"That approach did not work ({error[:300]}). Step back, choose a different approach to "
                           "the same goal, and finish."), 2.0)
            return
        if step == HANDOFF and piece is not None and others:
            target = others[0]
            self.app.workbench.update_piece(piece.id, owner_id=target.id, status=PIECE_QUEUED,
                                            result=f"{who} could not finish: {error[:300]}")
            self.app.attention.record_outcome(kind="decision", project_id=project_id,
                                              title=f"“{piece.title}” moved from {who} to {target.name}",
                                              summary=error[:400], member_id=target.id)
            self._defer(lambda: self._safe_run_piece(piece.id), 1.0)
            return
        # STOP: visible, not a request.
        if piece is not None:
            self.app.workbench.update_piece(piece.id, status=PIECE_BLOCKED, result=error)
        self.app.attention.raise_item(
            kind=att.BLOCKED, needs_user=False, project_id=project_id,
            title=f"{who} couldn't finish “{record.title}”",
            detail=f"Tried {record.attempts} time(s). Last problem: {error}", execution_id=record.id,
            piece_id=record.piece_id, dedupe_key=f"blocked:{record.piece_id or record.id}")
        if record.conversation_id:
            self._report_to_conversation(record, f"{who} couldn't finish “{record.title}”: {error[:400]}")

    # ── provider failures (see verdell.resilience) ───────────────────────────
    def _provider_failed(self, record: ExecutionRecord, outcome: ExecutionOutcome) -> bool:
        """Handle a failure that is the provider's, not the work's. False leaves the usual ladder to it."""
        from .resilience import planner as P
        lab = getattr(self.app, "lab", None)
        if lab is not None and lab.owns(record.id):
            # LAB decides for its own turns; here only keep the raw error out of the conversation.
            segments = self.app.executions.segments(record.id)
            route = (segments[-1].get("route") or {}) if segments else {}
            failure = self.app.resilience.classify(outcome.error or "", route=route, failure=outcome.failure or {})
            return failure.provider_related and record.kind in CHAT_KINDS
        role = "conversation" if record.member_id == VERDELL_ID else "worker"
        try:
            failure, preferred, decision = self.app.resilience.for_record(record, outcome.error or "",
                                                                          outcome.failure or {}, role=role)
        except Exception:
            log.exception("classifying the failure of %s failed", record.id)
            return False
        if decision is None or decision.action == P.STOP:
            return False
        if decision.action == P.WAIT and decision.why == "none" and failure.retryable:
            return False  # a passing problem and nowhere else to go: the usual ladder retries it, visibly
        project_id = _project(record)
        adhd = self.app.resilience._adhd(project_id)
        line = P.message(decision, failure, preferred, adhd=adhd)
        chat = record.kind in CHAT_KINDS
        if decision.action == P.RETRY:
            again = ("Continue: answer Chris's last message. (The connection to the model failed briefly.)" if chat
                     else "Continue the work from where it stopped. (The connection to the model failed briefly.)")
            self._defer(lambda: self._safe_resume(record.id, again), decision.delay)
            return True
        if decision.action == P.FALLBACK and decision.candidate is not None:
            self._switch_work(record, decision.candidate, preferred, failure, by=decision.by, line=line)
            return True
        who = self.name_of(record.member_id)
        piece = self.app.workbench.get_piece(record.piece_id) if record.piece_id else None
        if piece is not None:
            self.app.workbench.update_piece(piece.id, status=PIECE_NEEDS_YOU if decision.needs_you else PIECE_BLOCKED,
                                            result=line)
        if decision.action == P.ASK:
            best = decision.options[0].label if decision.options else "another model"
            self.app.attention.raise_item(
                kind=att.DECISION, needs_user=True, project_id=project_id, execution_id=record.id,
                piece_id=record.piece_id, title=f"{who}: {preferred.label} is unavailable — continue with {best}?",
                detail=line, dedupe_key=f"fallback:{record.id}",
                payload={"fallback": "work", "options": [c.public() for c in decision.options],
                         "from": preferred.public(), "failure": failure.public()})
        elif decision.needs_you or failure.user_action:
            self.app.attention.raise_item(
                kind=att.CREDENTIAL if failure.user_action else att.DECISION, needs_user=True, project_id=project_id,
                execution_id=record.id, piece_id=record.piece_id,
                title=f"{who}: {preferred.label} is unavailable — the work is waiting", detail=line,
                dedupe_key=f"fallback:{record.id}", payload={"fallback": "work", "options": [
                    c.public() for c in decision.options], "from": preferred.public(), "failure": failure.public()})
        if record.conversation_id:
            if chat:
                self.app.conversations.add_message(record.conversation_id, "assistant", line)
            else:
                self._report_to_conversation(record, f"{who}: {line}")
        return True

    def _switch_work(self, record: ExecutionRecord, candidate, preferred, failure, *, by: str, line: str) -> None:
        """Continue the same work on the fallback: the same execution and workspace, a new segment on the new route.
        The prompt is rebuilt from Verdell's records (identity, project, Canon, materials) as for any launch."""
        project_id = _project(record)
        self.app.settings.put(f"fallback:exec:{record.id}", {**candidate.public(), "from": preferred.public(),
                                                             "by": by})
        self.app.resilience.outcome(record.id, project_id=project_id, system="collective", kind=record.kind,
                                    failure_class=failure.failure_class, preferred_route=preferred.label,
                                    fallback_route=candidate.label, fallback_by=by)
        self.app.resilience.history(project_id, kind="provider.fallback", ref_kind="execution", ref_id=record.id,
                                    system="collective",
                                    summary=f"{failure.summary.rstrip('.')}; {record.title} continued with "
                                            f"{candidate.label}",
                                    refs={"execution_id": record.id, "from": preferred.label, "to": candidate.label,
                                          "failure_class": failure.failure_class, "by": by})
        self.app.attention.resolve_key(f"fallback:{record.id}", f"continue with {candidate.label}")
        if record.kind in CHAT_KINDS:
            if record.conversation_id:
                self.app.conversations.add_message(record.conversation_id, "assistant", line)
            message = (f"[Verdell: {preferred.label} became unavailable ({failure.summary}) You are taking over. "
                       "Answer Chris's last message.]")
            self._defer(lambda: self._safe_resume(record.id, message, raw=True), 0.2)
            return
        self.app.attention.record_outcome(kind="decision", project_id=project_id, member_id=record.member_id,
                                          execution_id=record.id, title=line[:200], summary=failure.summary)
        if record.piece_id:
            self.app.workbench.update_piece(record.piece_id, status=PIECE_ACTIVE)
        message = (f"{preferred.label} became unavailable partway through this ({failure.summary}) and you are "
                   "continuing on another model. Check what is already in the workspace, then continue from there; "
                   "do not start again from scratch.")
        self._defer(lambda: self._safe_resume(record.id, message), 0.2)

    def _fallback_answered(self, item, accept: bool, author: str) -> str:
        """Chris answered "continue with X?" (or "the work is waiting") in Needs You."""
        payload = item.payload or {}
        if payload.get("fallback") == "lab":
            fallback = self.app.lab.fallback
            if accept:
                fallback.accept(payload["turn_id"], author=author)
            else:
                fallback.decline(payload["turn_id"])
            self.app.attention.resolve(item.id, "approve" if accept else "reject")
            return "continuing" if accept else "waiting"
        self.app.attention.resolve(item.id, "approve" if accept else "reject")
        options = payload.get("options") or []
        if not accept or not item.execution_id or not options:
            return "waiting"
        from .resilience import failures as F
        from .resilience import planner as P
        record = self.app.executions.get(item.execution_id)
        project_id = _project(record)
        option = options[0]
        candidate = self.app.resilience.candidate(option["route_id"], project_id=project_id,
                                                  tier=option.get("tier", "standard"))
        if candidate is None:
            return "that model is no longer configured"
        failure = F.ProviderFailure(**{k: v for k, v in (payload.get("failure") or {}).items()
                                       if k in F.ProviderFailure.__dataclass_fields__})
        preferred = P.Candidate(**{k: v for k, v in (payload.get("from") or {}).items()
                                   if k in ("route_id", "account", "model", "tier", "source")})
        self.app.resilience.outcome(record.id, project_id=project_id, system="collective", kind=record.kind,
                                    approval="yes")
        line = P.message(P.Decision(P.FALLBACK, candidate), failure, preferred,
                         adhd=self.app.resilience._adhd(project_id))
        self._switch_work(record, candidate, preferred, failure, by="you", line=line)
        return "continuing"

    def _safe_resume(self, execution_id: str, message: str, raw: bool = False) -> None:
        try:
            self.resume(execution_id, message, "system:verdell", raw=raw)
        except Exception as exc:
            record = self.app.executions.get(execution_id)
            self._start_failed(record, exc)

    def _safe_run_piece(self, piece_id: str) -> None:
        try:
            self.run_piece(piece_id, author="system:verdell", autonomous=True)
        except Exception as exc:
            log.info("handoff start failed: %s", exc)

    def _defer(self, fn, delay: float = 0.0) -> None:
        timer = threading.Timer(delay, fn)
        timer.daemon = True
        self._timers = [t for t in self._timers if t.is_alive()] + [timer]
        timer.start()

    def _budget_item(self, project_id: str) -> None:
        self.app.attention.raise_item(
            kind=att.BUDGET, needs_user=True, project_id=project_id, title="Today's spending limit is reached",
            detail="Background work paused at the daily limit you set. Approve to continue for today.",
            dedupe_key=f"budget:{datetime.now().date().isoformat()}")

    # ── attention: requests from the runtime gate ────────────────────────────
    def access_requested(self, binding, *, folder: Path, write: bool, tool: str) -> None:
        mode = WRITE if write else READ
        project_id = _real(binding.project_id)
        self.app.attention.raise_item(
            kind=att.ACCESS, needs_user=True, project_id=project_id,
            title=f"Let {self.name_of(binding.member_id)} {'change' if write else 'read'} {folder.name or folder}?",
            detail=f"{folder}\nApproving adds this folder to the approved workspaces"
                   f"{' for this project' if project_id else ''}.",
            execution_id=binding.execution_id, piece_id=binding.piece_id,
            dedupe_key=f"access:{project_id}:{folder}:{mode}", payload={"path": str(folder), "mode": mode})

    def approval_requested(self, binding, *, tool: str, command: str, description: str, visible: bool = False) -> None:
        self.app.attention.raise_item(
            kind=att.APPROVAL, needs_user=True, project_id=_real(binding.project_id),
            title=(f"{self.name_of(binding.member_id)} would open a window on your screen" if visible
                   else f"{self.name_of(binding.member_id)} wants to run a high-consequence command"),
            detail=f"{description}\n\n{command[:1500]}", execution_id=binding.execution_id, piece_id=binding.piece_id,
            dedupe_key=f"approval:{binding.execution_id}:{'visible' if visible else command[:200]}",
            payload={"command": command, **({"visible": True} if visible else {})})

    def respond(self, item_id: str, response: str, author: str = "human:chris") -> dict:
        """Chris answers an attention item."""
        item = self.app.attention.get(item_id)
        if item.status != att.OPEN:
            return {"ok": True, "note": "already decided"}
        response = (response or "").strip()
        choice = response.lower()
        approve = choice in ("approve", "yes", "allow", "confirm", "retry", "accept")
        reply = ""
        if item.kind == att.APPROVAL:
            command = item.payload.get("command", "")
            self.app.attention.resolve(item.id, "approve" if approve else "reject")
            reply = self._continue_after(item, f"Chris approved running this command: {command}. Run it now." if approve
                                         else f"Chris declined this command: {command}. Do not run it or an "
                                              "equivalent; finish another way or report what is left.")
        elif item.kind == att.ACCESS:
            if approve:
                self.access.grant(item.payload["path"], item.payload.get("mode", WRITE), project_id=item.project_id)
            self.app.attention.resolve(item.id, "approve" if approve else "reject")
            reply = self._continue_after(item, f"Chris approved access to {item.payload['path']}. Continue." if approve
                                         else f"Chris declined access to {item.payload['path']}. Work without it.")
        elif item.kind == att.CANON:
            entry = self.app.canon.decide(item.payload["canon_id"], accept=approve, decided_by=author)
            self.app.attention.resolve(item.id, "approve" if approve else "reject")
            if approve:
                self.app.attention.record_outcome(kind="canon", title=f"Canon: {entry.title}", summary=entry.content,
                                                  project_id=item.project_id)
        elif item.kind == att.COMPLETION:
            if approve:
                objective = self.app.workbench.set_objective_status(item.payload["objective_id"], OBJECTIVE_COMPLETE)
                self.app.attention.record_outcome(kind="decision", title=f"Objective complete: {objective.title}",
                                                  summary=objective.intent, project_id=item.project_id)
            self.app.attention.resolve(item.id, "confirm" if approve else response)
        elif item.kind == att.START:
            self.app.attention.resolve(item.id, "approve" if approve else "reject")
            if approve and item.piece_id:
                self.run_piece(item.piece_id, author=author)
        elif item.kind == att.BUDGET:
            self.app.attention.resolve(item.id, "approve" if approve else "reject")
            if approve:
                self.app.settings.put("budget:override", {"day": datetime.now().date().isoformat()})
        elif item.kind in (att.BLOCKED, att.CREDENTIAL):
            self.app.attention.resolve(item.id, "retry" if approve else "dismissed",
                                       status=att.RESOLVED if approve else att.DISMISSED)
            if approve:
                if item.piece_id and not item.execution_id:
                    self.run_piece(item.piece_id, author=author)
                elif item.execution_id:
                    self.retry(item.execution_id, author)
        elif item.kind == att.DECISION and item.payload.get("share"):
            reply = self.app.usage.answered(item, response)
        elif item.kind == att.DECISION and item.payload.get("review"):
            reply = self.app.review_loop.answered(item, response, author)
        elif item.kind == att.DECISION and item.payload.get("unattended"):
            self.app.attention.resolve(item.id, response or "approve")
            reply = self.app.unattended.answered(item.payload["unattended"], response or "run it again")
        elif item.kind == att.DECISION and item.payload.get("fallback"):
            accept = approve or choice.startswith(("continue", "switch", "use", "go"))
            reply = self._fallback_answered(item, accept, author)
        elif item.kind == att.DECISION and item.payload.get("gameplay_retire"):
            keep = not (approve or choice.startswith(("retire", "stop", "yes")))
            self.app.attention.resolve(item.id, "reject" if keep else "approve")
            reply = self._continue_after(item, self.app.gameplay.retirement_decided(item, not keep, author))
        elif item.kind == att.DECISION and item.payload.get("restore_options"):
            # Which point the code should go back to: the plan comes back; nothing is restored until confirmed.
            planned = self.app.history.restore.choose(item, response)
            if planned.get("answer") and getattr(self.app, "lab", None) is not None:
                self.app.lab._say(item.project_id, planned["answer"])
            return {"ok": True, "kind": item.kind, "reply": planned.get("answer", ""), "restore": planned.get("restore")}
        elif item.kind == att.DECISION and item.payload.get("concept"):
            result = self.app.product.concepting.attention_decided(item, response)
            reply = result.get("reply", "")
        else:  # a free-text decision
            self.app.attention.resolve(item.id, response)
            reply = self._continue_after(item, f"Chris decided: {response}")
        return {"ok": True, "kind": item.kind, "reply": reply}

    def _continue_after(self, item, message: str) -> str:
        if not item.execution_id:
            return ""
        running = self.app.runner.live.get(item.execution_id)
        if running is not None:
            running.binding.approved_commands.update(self.approved_commands(item.execution_id))
            running.binding.roots = self.roots(_real(running.binding.project_id))
            running.steer(message, Author("human", "chris"))
            return "delivered"
        try:
            self.resume(item.execution_id, message, "human:chris", raw=True)
            return "resumed"
        except Exception as exc:
            return f"could not resume: {exc}"

    # ── background completions from the runtime ──────────────────────────────
    def completion(self, session_id: str, text: str, event_type: str, event: dict) -> None:
        """A helper agent finished, or a background process exited, inside one of Verdell's executions."""
        if not session_id or not text:
            return
        record = self.app.executions.by_session(session_id)
        if record is None:
            return
        running = self.app.runner.live.get(record.id)
        if running is not None:
            running.steer(text, Author("system", "runtime"))
            return
        if record.kind in CHAT_KINDS + BACKGROUND_KINDS:
            # Helper results may wake finished work, but not without bound: a helper that spawns helpers must not
            # keep an execution (and its spend) alive forever.
            wakes = sum(1 for d in self.app.executions.directions(record.id) if d.author.kind == "system"
                        and d.author.id == "runtime")
            if wakes >= self.MAX_RUNTIME_WAKES:
                self.app.attention.record_outcome(kind="work", title=f"Helper result for “{record.title}”",
                                                  summary=text[:600], project_id=_project(record),
                                                  member_id=record.member_id, execution_id=record.id)
                return
            try:
                self.app.executions.add_direction(record.id, DirectionKind.RESUME, Author("system", "runtime"),
                                                  "helper completion")
                self.resume(record.id, text, "system:runtime", raw=True)
            except Exception as exc:
                log.info("could not deliver a background completion to %s: %s", record.id, exc)

    # ── artifacts ────────────────────────────────────────────────────────────
    def add_reference(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        title = " ".join(str(args.get("title") or "").split())[:160]
        note = str(args.get("note") or "").strip()
        url = str(args.get("url") or "").strip()
        if not title:
            raise ValueError("a reference needs a title")
        extra = {k: str(args.get(k) or "") for k in ("url", "source", "creator", "licence", "kind") if args.get(k)}
        if args.get("path"):
            submitted = self.app.artifact_tools.submit(
                binding, {"kind": "image" if str(args.get("kind")) == "image" else "reference",
                          "title": title, "path": str(args["path"])}, executed_tool="verdell_artifact_submit",
                session_id=session_id)
            artifact = self.app.ledger.get(submitted["artifact_id"])
        else:
            body = f"# {title}\n\n{note}\n\n" + "\n".join(f"- {k}: {v}" for k, v in extra.items())
            artifact = self.file_bytes_artifact(binding, data=body.encode(), media_type="text/markdown",
                                                kind="reference", title=title, executed_tool=executed_tool,
                                                session_id=session_id, extra=extra)
        self.app.ledger.mark(artifact.id, MARK_REFERENCE, note=note or url, marked_by=f"member:{binding.member_id}")
        if args.get("prime"):
            self.app.ledger.mark(artifact.id, MARK_PRIME, note=note, marked_by=f"member:{binding.member_id}")
        return {"filed": title, "reference": True}

    def file_bytes_artifact(self, binding, *, data: bytes, media_type: str, kind: str, title: str, executed_tool: str,
                            session_id: str, extra: dict | None = None):
        record = self.app.executions.get(binding.execution_id)
        artifact = self.app.ledger.record(
            data=data, kind=kind, title=title, media_type=media_type,
            provenance={"project_id": _real(binding.project_id), "member_id": binding.member_id,
                        "execution_id": binding.execution_id, "hermes_session_id": session_id or binding.session_id,
                        "segment_seq": binding.segment_seq, "route": binding.route_snapshot,
                        "executed_tool": executed_tool, "contract": binding.contract,
                        "extra": {"actual_model": binding.actual_model, **(extra or {}), "piece_id": record.piece_id,
                                  **self._piece_provenance(record.piece_id)}})
        binding.created_artifact_ids.append(artifact.id)
        return artifact

    def review_artifact(self, project_id: str, artifact_ref: str, decision: str, note: str, author: str) -> dict:
        artifact = self._find_artifact(project_id, artifact_ref)
        mapping = {"accept": Decision.APPROVE, "approve": Decision.APPROVE, "revise": Decision.REVISE,
                   "reject": Decision.REJECT}
        if decision not in mapping:
            raise ValueError("decision must be accept, revise or reject")
        reviewer = Author.parse(author if author.startswith(("human:", "system:")) else "human:chris")
        self.app.review.decide(artifact_id=artifact.id, decision=mapping[decision], reviewer=reviewer,
                               rationale=note or decision)
        if mapping[decision] is Decision.APPROVE:
            self.app.ledger.mark(artifact.id, MARK_DELIVERABLE, note=note, marked_by=str(reviewer))
            self.app.attention.record_outcome(kind="decision", title=f"Accepted: {artifact.title}", summary=note,
                                              project_id=artifact.project_id, artifact_ids=(artifact.id,))
        result = {"artifact": artifact.title, "decision": decision}
        if mapping[decision] is Decision.REVISE and artifact.execution_id:
            try:
                record = self.app.executions.get(artifact.execution_id)
                if record.kind in BACKGROUND_KINDS and record.id not in self.app.runner.live:
                    self.resume(record.id, f"Chris asked for a revision of “{artifact.title}”: {note or 'revise it'}. "
                                           "Make a revised version (register it as derived from the original).",
                                str(reviewer))
                    result["revising"] = self.name_of(record.member_id)
            except LookupError:
                pass
        return result

    def _find_artifact(self, project_id: str, ref: str):
        try:
            artifact = self.app.ledger.get(ref)
        except LookupError:
            artifact = None
        if artifact is not None:
            if project_id and artifact.project_id != project_id:
                # An id is not a key to another project's work.
                raise LookupError(f"no artifact {ref!r} in this project")
            return artifact
        wanted = " ".join((ref or "").split()).casefold()
        pool = self.app.ledger.list_project(project_id) if project_id else self.app.ledger.list_all()
        for artifact in reversed(pool):
            if artifact.title.casefold() == wanted or (wanted and wanted in artifact.title.casefold()):
                return artifact
        raise LookupError(f"no artifact called {ref!r}")

    # ── versions ─────────────────────────────────────────────────────────────
    def _is_companion(self, artifact_id: str) -> bool:
        return any(r["kind"] == RelationKind.COMPANION_OF.value and r["from_artifact_id"] == artifact_id
                   for r in self.app.ledger.relations(artifact_id))

    def _version_family(self, artifact_id: str) -> list:
        """Takes and revisions of one piece of work: variants, and same-kind revisions or edits of it."""
        seen, queue = {artifact_id}, [artifact_id]
        while queue:
            current = queue.pop()
            here = self.app.ledger.get(current)
            for relation in self.app.ledger.relations(current):
                other = relation["to_artifact_id"] if relation["from_artifact_id"] == current else relation["from_artifact_id"]
                if other in seen:
                    continue
                if relation["kind"] == RelationKind.VARIANT_OF.value:
                    linked = True
                elif relation["kind"] == RelationKind.DERIVED_FROM.value:
                    child = relation["from_artifact_id"]
                    linked = self.app.ledger.get(other).kind == here.kind and self._is_revision(child)
                else:
                    linked = False
                if linked:
                    seen.add(other)
                    queue.append(other)
        return sorted((self.app.ledger.get(a) for a in seen), key=lambda a: a.created_at)

    def _is_revision(self, artifact_id: str) -> bool:
        """A derived artifact is a new version (an edit, a revision) rather than a new thing made from a source."""
        extra = self.app.ledger.provenance(artifact_id).extra
        production = extra.get("production", "")
        return production == "image.edit" or not production

    def version_label(self, artifact_id: str) -> str:
        family = self._version_family(artifact_id)
        if len(family) <= 1:
            return "only version"
        index = next(i for i, a in enumerate(family, 1) if a.id == artifact_id)
        return f"version {index} of {len(family)}"

    def versions(self, artifact_id: str) -> list[dict]:
        rows = []
        for index, artifact in enumerate(self._version_family(artifact_id), 1):
            extra = self.app.ledger.provenance(artifact.id).extra
            relations = self.app.ledger.relations(artifact.id)
            came_from = [r["to_artifact_id"] for r in relations if r["from_artifact_id"] == artifact.id
                         and r["kind"] in (RelationKind.VARIANT_OF.value, RelationKind.DERIVED_FROM.value)]
            rows.append({"version": index, "artifact_id": artifact.id, "title": artifact.title, "kind": artifact.kind,
                         "media_type": artifact.media_type, "status": artifact.status.value,
                         "marks": sorted(self.app.ledger.marks(artifact.id)), "made_by": self.name_of(artifact.created_by_member_id),
                         "directed_by": self.name_of(extra["directed_by"]) if extra.get("directed_by") else "",
                         "how": {k: extra[k] for k in ("production", "workflow", "engine", "seed", "prompt")
                                 if extra.get(k) not in (None, "")},
                         "from": came_from, "at": artifact.created_at})
        return rows

    def _wake(self, execution_id: str, text: str, *, bounded: bool = True) -> None:
        """Tell work something it was waiting for arrived: steer it if running, else resume it (bounded)."""
        try:
            record = self.app.executions.get(execution_id)
        except LookupError:
            return
        running = self.app.runner.live.get(record.id)
        if running is not None:
            running.steer(text, Author("system", "runtime"))
            return
        if record.kind not in CHAT_KINDS + BACKGROUND_KINDS:
            return
        wakes = sum(1 for d in self.app.executions.directions(record.id)
                    if d.author.kind == "system" and d.author.id == "runtime")
        if bounded and wakes >= self.MAX_RUNTIME_WAKES:
            self.app.attention.record_outcome(kind="work", title=f"Update for “{record.title}”", summary=text[:600],
                                              project_id=_project(record), member_id=record.member_id,
                                              execution_id=record.id)
            return
        try:
            self.app.executions.add_direction(record.id, DirectionKind.RESUME, Author("system", "runtime"), "production")
            self.resume(record.id, text, "system:runtime", raw=True)
        except Exception as exc:
            log.info("could not wake %s: %s", record.id, exc)

    # ── projections for the UI ───────────────────────────────────────────────
    def active(self, project_id: str | None = None) -> list[dict]:
        rows = []
        seen = set()
        records = [r.record for r in list(self.app.runner.live.values())]
        records += [r for r in self.app.executions.list_state(ExecutionState.RUNNING) if r.id not in self.app.runner.live]
        for stale in records:
            if stale.id in seen:
                continue
            seen.add(stale.id)
            record = self.app.executions.get(stale.id)
            if record.state is not ExecutionState.RUNNING or record.kind not in VISIBLE_KINDS:
                continue
            real = _project(record)
            if project_id is not None and real != project_id:
                continue
            rows.append(self._active_row(record))
        return rows

    def _active_row(self, record: ExecutionRecord) -> dict:
        who = self.name_of(record.member_id)
        if record.kind == WorkKind.CONVERSATION.value:
            doing = record.activity or "Thinking"
        elif record.kind == WorkKind.MEMBER_CHAT.value:
            doing = record.activity or "Responding to Chris"
        else:
            doing = record.activity or "Working"
        detail = record.title if record.kind in BACKGROUND_KINDS else doing
        if record.kind in BACKGROUND_KINDS and record.activity:
            detail = f"{record.title} · {record.activity}"
        if record.kind == WorkKind.SCHEDULED.value:
            detail = f"Scheduled: {detail}"
        helpers = len(self.app.backend.helpers(record.hermes_session_id))
        return {"id": record.id, "name": who, "detail": detail, "kind": record.kind, "title": record.title,
                "activity": record.activity, "since": record.updated_at, "helpers": helpers,
                "project_id": _project(record), "project": self.project_title(_project(record)),
                "live": record.id in self.app.runner.live}

    def recent(self, project_id: str | None = None, limit: int = 12, *, exclude: frozenset[str] = frozenset()
               ) -> list[dict]:
        """Meaningful outcomes, oldest first (the UI shows the newest at the top).

        Artifacts that exist without a recorded outcome (made before outcomes were recorded, or filed directly)
        still count as something made. ``exclude`` leaves out projects shown somewhere else (LAB's).
        """
        outcomes = self.app.attention.outcomes(project_id, limit=limit + (40 if exclude else 0))
        outcomes = [o for o in outcomes if o.project_id not in exclude][:limit]
        covered = {aid for o in outcomes for aid in o.artifact_ids}
        rows = [(o.created_at, o.as_product(self.name_of(o.member_id) if o.member_id else "")) for o in outcomes]
        if project_id is not None:
            for artifact in self.app.ledger.list_project(project_id)[-limit:]:
                if artifact.id in covered or artifact.kind == "reference":
                    continue
                label = {"svg_concept": "concept sheet", "design_note": "design note"}.get(artifact.kind, artifact.kind)
                rows.append((artifact.created_at, {"id": artifact.id, "kind": "artifact", "title": artifact.title,
                                                   "summary": label, "member": self.name_of(artifact.created_by_member_id),
                                                   "artifact_ids": [artifact.id], "at": artifact.created_at}))
        rows.sort(key=lambda pair: pair[0])
        return [row for _, row in rows[-limit:]]

    def attention_items(self, project_id: str | None = None) -> list[dict]:
        return [i.as_product() for i in self.app.attention.open_items(project_id)]

    # ── restart recovery ─────────────────────────────────────────────────────
    def recover(self) -> list[str]:
        """Executions a previous Verdell process left running are interrupted; background work resumes."""
        recovered = []
        # A production request that was waiting inline when the process died is delivered like any background one.
        for row in self.app.db.read("SELECT key FROM app_kv WHERE key LIKE 'production:request:%'"):
            link = self.app.settings.get(row["key"]) or {}
            if link.get("waiting"):
                self.app.settings.put(row["key"], {**link, "waiting": False})
        # Questions that current policy no longer asks are not left waiting on Chris.
        for item in self.app.attention.open_items(None):
            if item.kind == att.APPROVAL and item.detail.startswith("script execution via") and \
                    self.autonomy(item.project_id).opaque_scripts:
                self.app.attention.resolve(item.id, "not needed under current autonomy")
        for record in self.app.executions.list_state(ExecutionState.RUNNING):
            if record.owner == PROCESS_OWNER or record.id in self.app.runner.live:
                continue
            self.app.executions.set_state(record.id, ExecutionState.INTERRUPTED,
                                          summary=record.summary or "Verdell restarted while this was running.")
            for segment in self.app.executions.segments(record.id):
                if not segment["ended_at"]:
                    self.app.executions.close_segment(record.id, segment["seq"], "interrupted-by-restart")
            recovered.append(record.id)
            if record.kind in CHAT_KINDS and record.conversation_id:
                self.app.conversations.add_message(record.conversation_id, "assistant",
                                                   "(Verdell restarted while I was working on that. Say “continue” "
                                                   "and I'll pick it up.)")
            elif record.kind in BACKGROUND_KINDS:
                autonomy = self.autonomy(_project(record))
                if autonomy.continue_work:
                    self._defer(lambda rid=record.id: self._safe_resume(
                        rid, "Verdell restarted while you were working. Check what is already done, then continue "
                             "and finish."), 3.0)
                else:
                    if record.piece_id:
                        self.app.workbench.update_piece(record.piece_id, status=PIECE_BLOCKED)
                    self.app.attention.raise_item(
                        kind=att.BLOCKED, needs_user=False, project_id=_project(record),
                        title=f"“{record.title}” was interrupted by a restart", detail="Retry to continue it.",
                        execution_id=record.id, piece_id=record.piece_id, dedupe_key=f"blocked:{record.id}")
        for project in self.app.projects.list():
            objective = self.app.workbench.current_objective(project.id)
            if objective is None:
                continue
            for piece in self.app.workbench.list_pieces(objective.id):
                if piece.id in self.app.usage.waiting():
                    continue  # waiting on a usage window, which outlives a restart
                if piece.status == PIECE_ACTIVE and (not piece.execution_id or self.app.executions.get(
                        piece.execution_id).state is not ExecutionState.RUNNING) and piece.execution_id not in recovered:
                    self.app.workbench.update_piece(piece.id, status=PIECE_QUEUED)
        return recovered


def _direction_author(binding) -> str:
    if binding.member_id and binding.member_id != VERDELL_ID:
        return f"member:{binding.member_id}"
    author = getattr(binding, "author", "") or "human:chris"
    return author if author.split(":", 1)[0] in ("human", "member", "system") else "human:chris"


def _project(record: ExecutionRecord) -> str:
    return _real(record.project_id)


def _real(project_id: str) -> str:
    return project_id if (project_id or "").startswith("prj_") else ""


def _slug(text: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (text or "work").lower()).strip("-")[:40] or "work"
    return f"{base}-{int(time.time())}"


def _kind_for_media(media_type: str) -> str:
    if media_type.startswith("image/"):
        return "image"
    if media_type.startswith("audio/"):
        return "audio"
    if media_type.startswith("video/"):
        return "video"
    if media_type in ("application/json", "text/csv"):
        return "data"
    if media_type == "text/markdown":
        return "document"
    return "code" if media_type.startswith("text/x-") or media_type == "text/plain" else "document"


def _piece_word(status: str) -> str:
    return {PIECE_QUEUED: "queued", PIECE_ACTIVE: "in progress", PIECE_COMPLETE: "done",
            PIECE_NEEDS_YOU: "waiting on Chris", PIECE_BLOCKED: "stopped"}.get(status, status)

