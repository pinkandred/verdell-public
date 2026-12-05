"""LAB: a software project as a persistent intelligence, reached through one conversation.

The user says what they want. LAB decides how much ceremony it needs — think, do it, plan first, try it (in an
isolated copy) or show me (bring back evidence) — picks the folder, the grant, the model and the project context,
checkpoints before anything changes, runs the work as an ordinary Verdell conversation execution in Hermes, then proves
the result with the project's own commands. What the project knows lives in the universal Project Brain
(:mod:`verdell.brain`); LAB feeds it what its sessions changed and proved.

Code owns every irreversible or safety decision here: checkpoints, copies, grants, proof, keeping an experiment,
memory writes. Models only plan, work, show, and suggest what is worth remembering.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import model_choice
from ..resilience import preferences as fallback_preferences
from ..resilience.failures import redact
from ..access import SECRET_PATHS, WRITE, Root
from ..collective import Capability as C
from ..collective import ToolPolicy
from ..executions import Author, ExecutionState, WorkKind
from ..evidence import PROOF, SHOWN
from ..identity import VERDELL_ID
from ..projects import COLLECTIVE, LAB, AestheticDirection
from . import craft_scope
from . import repo
from . import team as team_mod
from .fallback import LabFallback
from .prompts import PROPOSAL_PROMPT, lab_system_prompt
from ..steering.voice import focus_reply, verdell_style
from .shaping import ACT, MODES, PROPOSE, SHOW, THINK, TRY, shape
from .store import (CONTENDER, COPY_DISCARDED, COPY_KEPT, COPY_OPEN, DESIGNER, IMPLEMENTER, INVESTIGATOR, REVIEWER,
                    AgentStore, LabStore)

log = logging.getLogger("verdell.lab")

#: Capabilities a LAB turn never needs: creative production, Canon and scheduling belong to COLLECTIVE.
_NOT_LAB = frozenset({C.IMAGE_GENERATE, C.GODOT, C.CANON_RECORD, C.REFERENCE_ADD, C.SCHEDULE, C.WORK_DIRECT,
                      C.GAMEPLAY_CRAFT})
#: Thinking reads; it never writes through a file tool, runs code bodies, or hands work to helpers.
_NOT_THINKING = frozenset({C.WORKSPACE_WRITE, C.CODE_EXECUTE, C.DELEGATE, C.ARTIFACT_SUBMIT})
#: Showing runs and looks; it files evidence but never edits the project (no file-writing tools at all: captures are
#: copied into the evidence folder) and hands nothing to helpers.
_NOT_SHOWING = frozenset({C.DELEGATE, C.WORKSPACE_WRITE, C.CODE_EXECUTE})

#: How many times a failed proof sends the work back before LAB shows it as unproven.
REPAIR_ATTEMPTS = 1
_APPROVE = ("go", "go ahead", "do it", "yes", "yep", "ok", "okay", "approve", "approved", "ship it", "sounds good",
            "looks good", "lgtm", "proceed", "start", "make it so", "run it", "yes please", "please do")
_DISCARD = ("never mind", "nevermind", "cancel", "forget it", "discard", "drop it", "scrap that", "no thanks")
_TRY_WORDS = ("try it", "try it first", "try it out", "try that", "experiment", "try it in a copy")
_KEEP = re.compile(r"^(?:(?:great|nice|perfect|love it|good|ok(?:ay)?)[,.!]?\s*)*(?:keep (?:it|that|this|the "
                   r"experiment)|ship it|bring it (?:in|over|across|back)|merge it|use (?:it|that|this)|apply it|"
                   r"make it real|yes,? keep)\b", re.I)
_SET_ASIDE = re.compile(r"^(?:(?:no|nah|hmm)[,.!]?\s*)*(?:discard(?: it)?|throw it (?:away|out)|scrap (?:it|that)|"
                        r"drop (?:it|the experiment)|set (?:it|that) aside|forget (?:it|that)|never ?mind|don'?t keep)\b",
                        re.I)
_HERE = re.compile(r"^(?:just\s+)?(?:do it here|redo it here|do (?:it|that) (?:on|in) the real (?:folder|project)|"
                   r"apply it by hand)\b", re.I)


#: Only unmistakable history phrasing goes to the Time Machine; "why is price() so simple?" is still a question about
#: the code for whoever reads the folder.
_HISTORY_QUESTION = re.compile(
    r"^\s*(?:what changed\b|what happened\b(?=.*\b(?:since|yesterday|today|last|this (?:morning|week)|ago|lately|"
    r"recently|while I was away)\b)|what did we (?:try|use|do|have) before|why did we\b|why was (?:it|this|that)\b|"
    r"when did (?:we|the|it|this|that)\b|what (?:was|were) (?:true|current)\b|what did \w+ say\b|"
    r"what was happening when\b|catch me up\b|(?:please\s+)?(?:put|roll) (?:the )?(?:code|files?|project|it) back\b|"
    r"(?:please\s+)?(?:restore|revert) (?:the )?(?:code|version|files?|project)\b)", re.I)
_RESTORE_ANYWAY = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:restore|do it|go ahead|put it back) anyway\b")
_CHOICE = re.compile(r"^(?:the )?(?:first|second|third|fourth|last|latest|[1-4])(?: one)?\b|^(?:none|neither)\b")


class LabRefused(RuntimeError):
    """Something LAB will not do, with the reason a person can read."""


@dataclass
class LabLaunch:
    """What LAB decides for one launch of Verdell on a LAB project."""

    prompt: str
    policy: ToolPolicy
    route_id: str = ""
    roots: tuple = field(default_factory=tuple)
    #: The configured role route this turn's plan chose (``worker`` for a fast change); empty keeps Verdell's own.
    role: str = ""


class LabService:
    def __init__(self, app) -> None:
        self.app = app
        self.store = LabStore(app.db)
        self.agents = AgentStore(app.db)
        self._lock = threading.RLock()
        #: Materials attached to the message being handled, for whichever execution answers it.
        self._attaching = threading.local()
        #: Run in the calling thread (tests); the served app runs background steps in threads.
        self.run_inline = False
        app.runner.on_finished(self._finished)
        app.brain.contribute(LAB, self._session_context)
        #: What a provider failure means for a turn: retry, continue elsewhere, ask, or wait (lab/fallback.py).
        self.fallback = LabFallback(self)

    @property
    def brain(self):
        return self.app.brain

    # ── projects ─────────────────────────────────────────────────────────────
    def create_project(self, folder: str, title: str = "", project_id: str = "") -> dict:
        """Open a folder in LAB: as a new project, or (``project_id``) as the folder of a project that already exists
        (a Collective project whose game or site now needs building). Either way it is one project."""
        path = Path(folder).expanduser()
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise LabRefused(f"There is no folder at {folder}.") from None
        if not path.is_dir():
            raise LabRefused(f"{path} is a file, not a folder.")
        if path == Path.home() or path == Path("/") or len(path.parts) < 3:
            raise LabRefused("Choose a project folder, not a home or system folder.")
        if any(path == s or s in path.parents or path in s.parents for s in SECRET_PATHS):
            raise LabRefused("That folder holds credentials; LAB will not work there.")
        data = Path(self.app.data_dir).resolve()
        own_workspace = bool(project_id) and path == Path(self.app.projects.get(project_id).workspace).resolve()
        if (path == data or data in path.parents) and not own_workspace:
            raise LabRefused("That folder is Verdell's own data.")
        existing = self.store.for_folder(str(path))
        if existing is not None:
            if project_id and existing.project_id != project_id:
                raise LabRefused(f"{path} already belongs to another project in LAB.")
            return self.project_card(existing.project_id)
        stack = repo.detect_stack(path)
        if project_id:
            project = self.app.projects.get(project_id)
            if self.store.is_lab(project.id):
                raise LabRefused(f"{project.title} already has a folder in LAB.")
            self.app.projects.add_system(project.id, LAB)
        else:
            name = (title or path.name).strip()[:80] or path.name
            project = self.app.projects.create(title=name, brief=f"Software project in {path}",
                                               direction=AestheticDirection(""), workspace=path)
            self.app.projects.set_only_system(project.id, LAB)
        self.store.add_project(project.id, folder=str(path), stack=stack.as_dict(),
                               proof=[p.as_dict() for p in stack.proof])
        return self.project_card(project.id)

    def folder_suggestions(self, project_id: str) -> list[dict]:
        """Where an existing project's code probably lives: its Godot project, then its workspace."""
        project = self.app.projects.get(project_id)
        found = []
        godot = self.app.godot.project_path(project_id) if hasattr(self.app, "godot") else ""
        if godot:
            found.append({"folder": str(godot), "why": "its Godot project"})
        if project.workspace and Path(project.workspace).is_dir():
            found.append({"folder": str(project.workspace), "why": "its workspace"})
        return found

    def projects(self) -> list[dict]:
        cards = []
        for project_id in self.store.lab_ids():
            try:
                cards.append(self.project_card(project_id))
            except LookupError:
                continue
        return sorted(cards, key=lambda c: -c["last_active"])

    def project_card(self, project_id: str) -> dict:
        project = self.app.projects.get(project_id)
        lab = self.store.project(project_id)
        turns = self.store.turns(project_id, limit=1)
        working = self._running(project_id) is not None
        needs = bool(self.app.work.attention_items(project_id)) or any(t.state == "proposed" for t in turns)
        return {"id": project.id, "name": project.title, "folder": lab.folder,
                "languages": lab.stack.get("languages", []), "systems": sorted(self.app.projects.systems(project_id)),
                "status": "working" if working else "needs_you" if needs else "idle",
                "last_active": max([lab.updated_at] + [t.updated_at for t in turns])}

    def _lab(self, project_id: str):
        if not self.store.is_lab(project_id):
            raise LookupError(f"{project_id} is not a LAB project")
        return self.app.projects.get(project_id), self.store.project(project_id)

    # ── pulse ────────────────────────────────────────────────────────────────
    def pulse(self, project_id: str) -> dict:
        """What matters right now, from facts: never a model call, so opening a project is instant."""
        project, lab = self._lab(project_id)
        self.brain.close_if_idle(project_id, system=LAB, busy=lambda: self._running(project_id) is not None)
        folder = Path(lab.folder)
        git = repo.status(folder) if folder.is_dir() else {"git": False, "missing": True, "dirty": [], "commits": []}
        turns = self.store.turns(project_id, limit=40)
        finished = [t for t in turns if t.mode in (ACT, TRY) and not t.parent_id and not t.copy_state == COPY_OPEN
                    and t.state in ("proven", "unproven", "changed", "no_changes")]
        last = finished[-1] if finished else None
        brain = self.brain.memories(project_id)
        threads = [m.as_product() for m in brain if m.kind == "thread"]
        settled = sorted((m for m in brain if m.kind in ("decision", "constraint", "convention")),
                         key=lambda m: (m.pinned, m.created_at), reverse=True)
        canon = [{"id": e.id, "kind": "canon", "text": f"{e.title}: {e.content}" if e.content else e.title,
                  "pinned": True, "why": "Canon", "source": {"by": "canon"}} for e in self.app.canon.list(project_id)]
        state = next((m.text for m in reversed(brain) if m.kind == "state"), "")
        sessions = self.brain.store.sessions(project_id, limit=1)
        running = self._running(project_id)
        waiting = next((t for t in reversed(turns) if t.state == "proposed"), None)
        experiment = self._open_experiment(project_id)
        suggestions = []
        if experiment is not None and running is None:
            suggestions.append("Show me the experiment working")
        if not brain and not sessions:
            suggestions.append("Get to know this project and tell me how it fits together")
        if last is not None and last.state == "unproven":
            failing = next((r["label"] for r in last.proof.get("results", []) if not r["passed"]), "the proof")
            suggestions.append(f"Fix what is making {failing.lower()} fail")
        if git.get("dirty") and running is None and experiment is None:
            suggestions.append("Review my uncommitted changes")
        for thread in threads[:2]:
            suggestions.append(f"Pick up: {thread['text'][:80]}")
        return {
            "project": {"id": project.id, "name": project.title, "folder": lab.folder, "stack": lab.stack,
                        "missing": not folder.is_dir()},
            "git": git,
            "state": state,
            "threads": threads,
            "settled": (canon + [m.as_product() for m in settled])[:4],
            "systems": sorted(self.app.projects.systems(project_id)),
            "working": self._working_view(running) if running else None,
            "needs_you": self.app.work.attention_items(project_id),
            "proposal": waiting.as_product() if waiting else None,
            "experiment": {**experiment.as_product(), "agents": [a.as_product() for a in self.agents.for_turn(
                experiment.id)]} if experiment else None,
            "last_result": last.as_product() if last else None,
            "last_session": sessions[0].as_product() if sessions else None,
            "proof": list(lab.proof),
            "brain_size": len(brain) + len(canon),
            "model": self._model_view(project_id),
            "suggestions": suggestions[:4],
            # Attention mode: the one next thing, what can wait, the objective, and where Chris was. From facts.
            "focus": self._focus_view(project_id),
        }

    def _focus_view(self, project_id: str) -> dict | None:
        if not self.app.interaction.effective(project_id).adhd_mode or getattr(self.app, "focus", None) is None:
            return None
        try:
            return self.app.focus.now(project_id)
        except Exception:
            log.exception("focus for %s failed", project_id)
            return None

    def thread(self, project_id: str) -> dict:
        """The live session: messages and the turns that shaped them, for the conversation view."""
        self._lab(project_id)
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        messages, turns = [], []
        if conversation is not None:
            messages = [{"id": m.id, "role": m.role, "content": m.content, "at": m.created_at, "author": m.author,
                         "materials": self.app.materials.for_message(m.id)}
                        for m in self.app.conversations.messages(conversation.id)]
            turns = [{**t.as_product(), "agents": [a.as_product() for a in self.agents.for_turn(t.id)]}
                     for t in self.store.turns(project_id, conversation_id=conversation.id)]
        running = self._running(project_id)
        return {"messages": messages, "turns": turns, "working": self._working_view(running) if running else None,
                "recalled": self.brain.recalled(project_id)}

    # ── turns ────────────────────────────────────────────────────────────────
    def send(self, project_id: str, text: str, *, mode: str = "", author: str = "human:chris",
             materials=(), client: str = "") -> dict:
        """One thing Chris said, with any project materials he attached. Returns at once; the work continues in the
        background and the thread shows it. Whoever answers is handed the materials (if they may have them)."""
        ids = [str(i) for i in dict.fromkeys(materials or [])]
        for artifact_id in ids:
            ok, why = self.app.materials.readable(project_id, artifact_id, actor="human:chris")
            if not ok:
                raise LabRefused(f"That file cannot be attached here: {why}.")
        started = time.time()
        from .. import presence
        client = client or presence.request_client() or ""
        presence.mark(self.app, project_id, client or "desktop")  # for display only
        # Where Chris is: a turn sent from a phone never opens a window on the desktop (see verdell.screen).
        self._attaching.client = client if client in ("desktop", "mobile", "remote", "unattended") else ""
        self._attaching.ids = ids
        # A client named for this turn is its lineage from here on (every launch it causes, directly or not).
        origin_token = presence.ORIGIN.set(self._attaching.client) if self._attaching.client else None
        try:
            result = self._send(project_id, text, mode=mode, author=author)
        finally:
            self._attaching.ids = []
            self._attaching.client = ""
            if origin_token is not None:
                presence.ORIGIN.reset(origin_token)
        if not ids:
            return result
        turn = result.get("turn") or {}
        if turn.get("id"):
            current = self.store.turn(turn["id"])
            self.store.update_turn(current.id, context={**current.context, "materials": ids})
            result["turn"] = self.store.turn(current.id).as_product()
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        said = next((m for m in reversed(self.app.conversations.messages(conversation.id))
                     if m.role == "user" and m.created_at >= started - 1), None) if conversation else None
        if said is not None:
            self.app.materials.attach(project_id, ids, conversation_id=conversation.id, message_id=said.id,
                                      pending=False)
        return result

    def _give_attached(self, record, turn=None) -> None:
        """Hand the materials Chris attached to this turn (or to the message being handled) to one execution."""
        ids = list((turn.context.get("materials") if turn is not None else None) or getattr(self._attaching, "ids", [])
                   or [])
        if ids:
            given = self.app.materials.give(ids, execution_id=record.id, actor="human:chris", note="attached by Chris")
            if given["refused"] and turn is not None:
                self.store.update_turn(turn.id, context={**self.store.turn(turn.id).context,
                                                         "materials_refused": given["refused"]})

    def _send(self, project_id: str, text: str, *, mode: str = "", author: str = "human:chris") -> dict:
        project, lab = self._lab(project_id)
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        self.brain.practices.hear(project_id, text, conversation_id=conversation.id if conversation else "")
        text = (text or "").strip()
        if not text:
            raise LabRefused("Say what you want.")
        if not Path(lab.folder).is_dir():
            raise LabRefused(f"The project folder {lab.folder} is gone.")
        running = self._running(project_id)
        if running is not None:
            # Speaking while work runs steers it: Hermes takes the words in at the next step.
            conversation = self.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
            self.app.conversations.add_message(conversation.id, "user", text)
            ids = getattr(self._attaching, "ids", []) or []
            if ids:
                given = self.app.materials.give(ids, execution_id=running.id, actor="human:chris")["given"]
                names = ", ".join(f"{self.app.materials.card(i)['name']} (id {i})" for i in given)
                if names:
                    text += f"\n\n(Chris attached: {names}. Use verdell_materials `bring`, or verdell_look for images.)"
            self.app.runner.live[running.id].steer(text, Author.parse(author))
            return {"steered": True}
        preference = fallback_preferences.read(text) if not mode else None
        if preference is not None:
            # "If Claude is unavailable, just use Codex": a standing wish about fallback, not work to do.
            self._heard(project_id, text)
            _, line = fallback_preferences.apply(self.app.resilience.preferences, preference)
            self._say(project_id, line)
            return {"said": line}
        if not mode and author.startswith("human:"):
            from ..unattended import words as unattended_words
            later = unattended_words(self.app, project_id, text)
            if later is not None:
                # "Run the tests tonight", "when Claude is back, continue this", "stop checking that": for later.
                self._heard(project_id, text)
                self._say(project_id, later["reply"])
                return {"said": later["reply"]}
        library = self.brain.practices.library.words(project_id, text) if not mode else None
        if library is not None:
            # "Make this a general technique", "keep this here", "do we know how to…": answered from records.
            self._heard(project_id, text)
            self._say(project_id, library["reply"])
            return {"said": library["reply"]}
        said = self._focus_words(project_id, text) if not mode else None
        if said is not None:
            return {"said": said}
        folded = " ".join(text.lower().strip(" .!").split())
        held = self.fallback.waiting(project_id) if not mode else None
        if held is not None:
            answered = self.fallback.words(held, text, folded, author)
            if answered is not None:
                return answered
        waiting = self._waiting_proposal(project_id)
        if not mode:
            answered = self._history_words(project_id, text, folded, waiting=waiting is not None, author=author)
            if answered is not None:
                return answered
        if waiting is not None and not mode:
            if folded in _APPROVE:
                return {"turn": self.approve(waiting.id, author=author).as_product()}
            if folded in _TRY_WORDS:
                return {"turn": self.approve(waiting.id, author=author, isolated=True).as_product()}
            if folded in _DISCARD:
                self.store.update_turn(waiting.id, state="discarded")
                return {"turn": self.store.turn(waiting.id).as_product()}
            return {"turn": self._adjust(waiting, text).as_product()}
        experiment = self._open_experiment(project_id)
        if experiment is not None and not mode and self._is_contest(experiment):
            if _KEEP.match(text) or re.match(r"^(?:ok(?:ay)?,?\s+)?keep\b", text, re.I):
                agent = self._which_contender(experiment, text)
                if agent is None:
                    self.app.conversations.add_message(experiment.conversation_id, "user", text)
                    names = " or ".join(f"“keep {team_mod.short(a.choice)}'s”" for a in self._contenders(experiment))
                    self._say(project_id, f"Which one? Say {names}.")
                    return {"turn": experiment.as_product()}
                return {"turn": self.keep(experiment.id, agent_id=agent.id).as_product()}
            if _SET_ASIDE.match(text):
                return {"turn": self.set_aside(experiment.id).as_product()}
            return {"turn": self._continue_contest(experiment, text, author=author).as_product()}
        if experiment is not None and not mode:
            if re.match(r"^(?:ok(?:ay)?,?\s+)?keep (?:it|them|the changes) anyway\b", text, re.I):
                return {"turn": self.keep(experiment.id, force=True).as_product()}
            if _KEEP.match(text):
                return {"turn": self.keep(experiment.id).as_product()}
            if _SET_ASIDE.match(text):
                return {"turn": self.set_aside(experiment.id).as_product()}
            if _HERE.match(text):
                return {"turn": self.redo_here(experiment.id, author=author).as_product()}
        chosen = shape(text)
        chosen_by_you = mode in MODES and mode != chosen.mode
        mode = mode if mode in MODES else chosen.mode
        # A team only when Chris asks for one; one agent is the default.
        team = team_mod.read(text, mode, self.app.members.list())
        if experiment is not None and team is not None and team.kind != team_mod.LOOK:
            # With an experiment open, only a look (read-only, at the copy) gathers anyone else.
            team = None
        if team is not None and team.kind == team_mod.CONTEST:
            mode = TRY
        elif team is not None and team.kind in (team_mod.COMPARE, team_mod.LOOK):
            mode = THINK
        elif team is not None and team.kind == team_mod.TOGETHER:
            mode = PROPOSE
        address = self._addressed(project_id, text) if team is None else None
        if address is not None and experiment is not None:
            if address[0] == (experiment.context.get("specialist") or {}).get("member_id"):
                address = None  # the member whose copy this is: more work in it, as them
            else:
                # Someone else in the room is consulted on the copy; one builder per copy.
                return {"turn": self._start_specialist(project, lab, address, text, mode=THINK,
                                                       author=author, experiment=experiment).as_product()}
        if address is not None:
            return {"turn": self._start_specialist(project, lab, address, text, mode=mode if chosen_by_you else "",
                                                   author=author).as_product()}
        if team is not None and (team.names or team.members):
            # Names that pick the team are not a choice of who builds ("fix it and have Codex review it").
            standing = model_choice.standing(self.app, project_id)
            choice, choice_note = ({**standing.as_dict(), "by": "project"} if standing else {}), ""
        else:
            choice, choice_note = self._choice_for(project_id, text)
        conversation = self.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
        context = {"reason": "you chose it" if chosen_by_you else chosen.reason}
        if choice_note:
            context["choice_note"] = choice_note
        if team is not None:
            context["team"] = team.as_dict()
        if experiment is not None and mode != THINK and team is None:
            # With an experiment open, more work happens in the experiment (plans are not needed there).
            return {"turn": self._continue_experiment(experiment, text, mode=SHOW if mode == SHOW else ACT,
                                                      author=author, context=context, choice=choice).as_product()}
        parent = ""
        if mode == SHOW:
            # "show me it working" is about the latest piece of work, so a team that built it hears what was shown.
            latest = next((t for t in reversed(self.store.turns(project_id, conversation_id=conversation.id))
                           if t.mode in (ACT, TRY) and t.state in ("proven", "unproven", "changed")), None)
            parent = latest.id if latest else ""
        turn = self.store.add_turn(project_id=project_id, conversation_id=conversation.id, mode=mode, text=text,
                                   shaped_by="you" if chosen_by_you else "verdell", context=context,
                                   state="planning" if mode == PROPOSE else "working", choice=choice, parent_id=parent)
        if team is not None and team.kind == team_mod.COMPARE:
            return {"turn": self._start_compare(turn, team, author=author).as_product()}
        if team is not None and team.kind == team_mod.CONTEST:
            return {"turn": self._start_contest(turn, team, turn.text, author=author).as_product()}
        if team is not None and team.kind == team_mod.TOGETHER:
            return {"turn": self._start_together(turn, team, author=author).as_product()}
        if team is not None and team.kind == team_mod.LOOK:
            return {"turn": self._start_look(turn, team, author=author).as_product()}
        if mode == PROPOSE:
            self.app.conversations.add_message(conversation.id, "user", text)
            self._background(lambda: self._plan(turn.id))
            return {"turn": self.store.turn(turn.id).as_product()}
        if mode == TRY:
            return {"turn": self._start_experiment(turn.id, text, author=author).as_product()}
        return {"turn": self._start(turn.id, text, author=author).as_product()}

    def _history_words(self, project_id: str, text: str, folded: str, *, waiting: bool, author: str) -> dict | None:
        """Questions about the project's history are answered from its records (the Time Machine), not by a model
        reading the folder; "put the code back to before X" is planned there and only happens once confirmed."""
        history = self.app.history
        restore = history.restore
        pending = self.app.settings.get(f"history:restore-pending:{project_id}") or ""
        if pending and not waiting and (folded in _APPROVE or _RESTORE_ANYWAY.match(folded)):
            self._heard(project_id, text)
            try:
                result = restore.confirm(pending, accept_risk=bool(_RESTORE_ANYWAY.match(folded)), author=author)
            except (LookupError, RuntimeError) as exc:
                self._say(project_id, str(exc) if not isinstance(exc, LookupError) else "That plan is gone; ask again.")
                return {"history": {"answer": str(exc)}}
            return {"history": result}
        if pending:
            # Anything else said moves on: a plan is confirmed right after it is shown, or asked for again.
            self.app.settings.put(f"history:restore-pending:{project_id}", "")
        choice = restore.pending_choice(project_id)
        if choice is not None and _CHOICE.match(folded):
            self._heard(project_id, text)
            planned = restore.choose(choice, text)
            self._say(project_id, planned.get("answer", ""))
            return {"history": planned}
        if not _HISTORY_QUESTION.search(text):
            return None
        self._heard(project_id, text)
        answer = history.ask(project_id, text)
        line = answer.get("answer", "")
        if answer.get("caveats") and not answer.get("compact"):
            line += "\n\n" + " ".join(answer["caveats"][:2])
        self._say(project_id, line)
        return {"history": answer}

    def _heard(self, project_id: str, text: str) -> None:
        conversation = self.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
        self.app.conversations.add_message(conversation.id, "user", text)

    def _focus_words(self, project_id: str, text: str) -> str | None:
        """Objective words ("make this the current objective", "forget that objective") and, in attention mode,
        "what next?": answered from the project's own state, with no model call. Anything else returns None."""
        return focus_reply(self.app, project_id, text)

    def approve(self, turn_id: str, *, author: str = "human:chris", isolated: bool = False):
        turn = self.store.turn(turn_id)
        if turn.state != "proposed":
            raise LabRefused("That proposal is not waiting for approval.")
        message = _carry_out(turn.proposal, turn.text)
        team = turn.context.get("team") or {}
        if team.get("kind") == team_mod.TOGETHER:
            turn = self.store.update_turn(turn.id, context={**turn.context, "team": {**team, "stage": "building"}})
            self._record_settled_decision(turn)
        elif turn.proposal.get("design_review") and not team.get("kind"):
            # The plan named a member whose role fits a visible change, and Chris did not turn them down.
            turn = self.store.update_turn(turn.id, context={**turn.context, "team": {
                "kind": team_mod.REVIEW, "names": [], "members": [turn.proposal["design_review"]["member_id"]],
                "why": "the plan"}})
        if turn.proposal.get("review") and turn.proposal.get("size") != "small" \
                and not (turn.context.get("team") or {}).get("kind"):
            # One agent is the default: a small change never gathers a reviewer on a plan's say-so.
            # The plan recommended a second agent's review and Chris did not turn it down.
            turn = self.store.update_turn(turn.id, context={**turn.context, "team": {"kind": team_mod.REVIEW,
                                                                                     "names": [], "why": "the plan"}})
        if isolated:
            self.store.update_turn(turn.id, mode=TRY)
            return self._start_experiment(turn.id, message, author=author, record_user=False)
        self.store.update_turn(turn.id, mode=ACT)
        return self._start(turn.id, message, author=author, record_user=False)

    def _record_settled_decision(self, turn) -> None:
        """Chris approving a direction a team settled is a decision he made: the project remembers it, with who
        settled it. (Consolidation decides about everything else; this one Chris already decided.)"""
        settled = turn.proposal.get("team") or {}
        direction = settled.get("direction", "")
        line = next((re.sub(r"[*_`]", "", l).strip(" #") for l in direction.splitlines()
                     if l.lower().lstrip("*# ").startswith("settled direction")), "")
        text = re.sub(r"^settled direction:\s*", "", line, flags=re.I).strip() or turn.proposal.get("summary", "")
        if not text:
            return
        known = {m.text.casefold() for m in self.brain.memories(turn.project_id)}
        if text.casefold() in known:
            return
        self.brain.store.add_memory(project_id=turn.project_id, kind="decision", text=text[:600],
                                    why=f"Settled by {settled.get('settled_by')} with {settled.get('with')}; approved "
                                        "by Chris", source={"by": "chris", "turn_id": turn.id})

    def adjust(self, turn_id: str, text: str):
        turn = self.store.turn(turn_id)
        if turn.state != "proposed":
            raise LabRefused("That proposal is not waiting any more.")
        return self._adjust(turn, text)

    def discard(self, turn_id: str):
        turn = self.store.turn(turn_id)
        if turn.state not in ("proposed", "planning", "plan_failed"):
            raise LabRefused("Only a waiting proposal can be set aside.")
        return self.store.update_turn(turn.id, state="discarded")

    def stop(self, project_id: str, author: str = "human:chris") -> dict:
        running = self._running(project_id)
        if running is None:
            return {"stopped": False}
        self.app.work.stop(running.id, author)
        return {"stopped": True}

    def undo(self, turn_id: str) -> dict:
        """Put the folder back the way it was before this turn. Reversible: the replaced state is itself
        checkpointed, and the turn keeps that checkpoint so the undo can be undone."""
        turn = self.store.turn(turn_id)
        folder = self._folder_of(turn)
        if not turn.checkpoint:
            raise LabRefused("There is no checkpoint for that work.")
        if self._running(turn.project_id) is not None:
            raise LabRefused("Work is running in this project; stop it first.")
        result = repo.restore(folder, turn.checkpoint)
        self.store.update_turn(turn.id, state="undone",
                               changes={**turn.changes, "undone": True, "redo_checkpoint": result["undo_checkpoint"],
                                        "state_before_undo": turn.state})
        self._outcome(turn.id, accepted="undone")
        count = len(result["restored"]) + len(result["removed"])
        self._say(turn.project_id, f"Put back {count} file{'s' if count != 1 else ''} to how they were before that "
                                   "change. That can be undone too.")
        return {"turn": self.store.turn(turn.id).as_product(), **{k: result[k] for k in ("restored", "removed")}}

    def redo(self, turn_id: str) -> dict:
        turn = self.store.turn(turn_id)
        folder = self._folder_of(turn)
        redo = turn.changes.get("redo_checkpoint")
        if turn.state != "undone" or not redo:
            raise LabRefused("Nothing to redo for that work.")
        result = repo.restore(folder, redo)
        changes = {k: v for k, v in turn.changes.items()
                   if k not in ("undone", "redo_checkpoint", "state_before_undo")}
        state = turn.changes.get("state_before_undo") or ("proven" if turn.proof.get("passed") else "changed")
        self.store.update_turn(turn.id, state=state, changes=changes)
        self._say(turn.project_id, "Brought that change back; the folder is as it was after the work.")
        return {"turn": self.store.turn(turn.id).as_product(), **{k: result[k] for k in ("restored", "removed")}}

    def turn_detail(self, turn_id: str) -> dict:
        """Everything behind a turn for the inspect view: the diff, the proof output, the route and tools used."""
        turn = self.store.turn(turn_id)
        detail = turn.as_product()
        detail["diff"] = turn.changes.get("diff", "")
        return detail

    def prove(self, turn_id: str) -> dict:
        """Run the project's proof again for a turn (e.g. after Chris fixed something by hand)."""
        turn = self.store.turn(turn_id)
        self.store.update_turn(turn.id, state="proving")
        self._background(lambda: self._verify(turn.id, repair=False))
        return self.store.turn(turn.id).as_product()

    def show(self, turn_id: str, *, author: str = "human:chris"):
        """Show Me for a piece of work: bring back evidence that it does what was asked."""
        turn = self.store.turn(turn_id)
        subject = turn.proposal.get("title") or turn.text
        text = f"Show me that this works: {subject}"
        experiment = self._open_experiment(turn.project_id)
        if experiment is not None and self._is_contest(experiment) and turn.id == experiment.id:
            raise LabRefused("Keep one of the two approaches first, then I'll show it working.")
        if experiment is not None and (turn.id == experiment.id or turn.parent_id == experiment.id):
            return self._continue_experiment(experiment, text, mode=SHOW, author=author,
                                             context={"reason": "you asked to see it working"})
        conversation = self.app.conversations.open(project_id=turn.project_id, member_id=VERDELL_ID)
        shown = self.store.add_turn(project_id=turn.project_id, conversation_id=conversation.id, mode=SHOW, text=text,
                                    shaped_by="you", context={"reason": "you asked to see it working"},
                                    parent_id=turn.id)
        return self._start(shown.id, text, author=author)

    # ── Try It: isolated experiments ─────────────────────────────────────────
    def _start_experiment(self, turn_id: str, message: str, *, author: str, record_user: bool = True,
                          member_id: str = ""):
        """Run a turn in an isolated copy of the project, exactly as the folder is now (uncommitted work included).
        The real folder is not touched until Chris keeps it."""
        turn = self.store.turn(turn_id)
        _, lab = self._lab(turn.project_id)
        folder = Path(lab.folder)
        if not repo.is_git(folder):
            self.store.update_turn(turn.id, state="failed", context={**turn.context, "error": "not a git repository"})
            raise LabRefused("Trying something in an isolated copy needs a git repository. Say \"just do it\" to "
                             "make the change here instead.")
        if self._open_experiment(turn.project_id) is not None:
            raise LabRefused("An experiment is already open. Keep it or set it aside first.")
        if not self.fallback.preflight(turn, message=message, experiment=True):
            if record_user:
                self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
            return self.store.turn(turn.id)
        base = repo.checkpoint(folder, f"before trying: {turn.text[:60]}")
        copy = Path(self.app.data_dir) / "lab" / "experiments" / turn.id
        try:
            repo.open_copy(folder, base, copy)
        except repo.RepoError as exc:
            self.store.update_turn(turn.id, state="failed", context={**turn.context, "error": str(exc)[:400]})
            raise LabRefused(f"Could not make an isolated copy: {exc}") from None
        self.store.update_turn(turn.id, checkpoint=base, copy_path=str(copy), copy_state=COPY_OPEN, state="working")
        record = self._new_record(turn, copy, title=f"Trying: {turn.text[:80]}", member_id=member_id)
        if record_user:
            self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
        self._launch(record, turn.id, message, author=author, resume=False)
        return self.store.turn(turn.id)

    def _continue_experiment(self, experiment, text: str, *, mode: str, author: str, context: dict,
                             choice: dict | None = None):
        """More work (or Show Me) inside the open experiment, in the experiment's own runtime session."""
        copy = Path(experiment.copy_path)
        # The copy's member carries on in it, unless Chris named someone else to do this step ("have Haiku ...").
        carried = {} if choice else {k: experiment.context[k] for k in ("specialist", "scope")
                                     if experiment.context.get(k)}
        turn = self.store.add_turn(project_id=experiment.project_id, conversation_id=experiment.conversation_id,
                                   mode=mode, text=text, shaped_by="verdell",
                                   context={**context, **carried, "in_experiment": True}, parent_id=experiment.id,
                                   choice=choice)
        checkpoint = repo.checkpoint(copy, f"experiment step: {text[:60]}")
        self.store.update_turn(turn.id, checkpoint=checkpoint, copy_path=str(copy), state="working")
        self.app.conversations.add_message(turn.conversation_id, "user", text)
        record = self.app.executions.get(experiment.execution_id)
        self._launch(record, turn.id, text, author=author, resume=True)
        return self.store.turn(turn.id)

    def keep(self, turn_id: str, agent_id: str = "", *, force: bool = False):
        """Bring an experiment into the real folder, then prove it there. Undoable: the real folder is checkpointed
        first. If the real folder changed in the same places meanwhile, nothing is applied and the clash is named.
        With two approaches open, ``agent_id`` says which one; the other is set aside."""
        turn = self._experiment(turn_id)
        if self._running(turn.project_id) is not None:
            raise LabRefused("Work is running; let it finish or stop it first.")
        _, lab = self._lab(turn.project_id)
        folder = Path(lab.folder)
        outside = turn.changes.get("outside_scope") or []
        if outside and not force:
            # A member's build permission covered their craft only; anything else is Chris's call, never silent.
            name = (turn.context.get("specialist") or {}).get("name", "The member")
            self._say(turn.project_id, f"{name} changed files outside their craft ({', '.join(outside[:6])}), so I "
                                       "haven't brought anything over. Say “keep it anyway” to take all of it, or tell "
                                       "me what to drop.")
            return turn
        contest = self._is_contest(turn)
        if contest:
            kept_agent = next((a for a in self._contenders(turn) if a.id == agent_id), None)
            if kept_agent is None:
                raise LabRefused("Say which approach to keep.")
            copy = Path(kept_agent.copy_path)
        else:
            copy = Path(turn.copy_path)
        result = repo.bring_back(folder, copy, turn.checkpoint)
        if result["conflicts"]:
            self.store.update_turn(turn.id, changes={**turn.changes, "conflicts": result["conflicts"]})
            self._say(turn.project_id, "The real folder changed in the same places since this experiment started ("
                      + ", ".join(result["conflicts"][:6]) + "), so nothing was brought over. Say \"do it here\" and "
                      "I'll redo it on the real folder.")
            return self.store.turn(turn.id)
        if not result["applied"]:
            return self.set_aside(turn.id, note="The experiment changed nothing, so there was nothing to keep.")
        self._close_copies(turn)
        if contest:
            turn = self.store.update_turn(turn.id, context={**turn.context, "kept_agent": kept_agent.id,
                                                            "kept_label": team_mod.short(kept_agent.choice)})
        # From here the work lives in the real folder, and putting it back uses the checkpoint taken before keeping.
        self.store.update_turn(turn.id, copy_state=COPY_KEPT, checkpoint=result["undo_checkpoint"], state="proving",
                               changes={**turn.changes, "kept": result["files"]})
        self._outcome(turn.id, accepted="kept")
        count = len(result["files"])
        self._say(turn.project_id, f"Kept it: {count} file{'s' if count != 1 else ''} brought into the real folder. "
                                   "Proving it there now.")
        self._background(lambda: self._verify(turn.id, repair=False))
        return self.store.turn(turn.id)

    def set_aside(self, turn_id: str, note: str = ""):
        turn = self._experiment(turn_id)
        if self._running(turn.project_id) is not None:
            raise LabRefused("Work is running; let it finish or stop it first.")
        self._close_copies(turn)
        self.store.update_turn(turn.id, copy_state=COPY_DISCARDED, state="set_aside")
        self._outcome(turn.id, accepted="set_aside")
        self._say(turn.project_id, note or "Set the experiment aside. The real folder never changed.")
        return self.store.turn(turn.id)

    def redo_here(self, turn_id: str, *, author: str = "human:chris"):
        """When an experiment can't be brought over cleanly: do the same work on the real folder, then set the copy
        aside."""
        experiment = self._experiment(turn_id)
        if self._is_contest(experiment):
            raise LabRefused("Keep one of the two approaches first.")
        diff = ""
        try:
            diff = repo.changes_since(Path(experiment.copy_path), experiment.checkpoint)["diff"][:12000]
        except repo.RepoError:
            pass
        self.set_aside(experiment.id, note="Redoing the experiment on the real folder.")
        conversation = self.app.conversations.open(project_id=experiment.project_id, member_id=VERDELL_ID)
        turn = self.store.add_turn(project_id=experiment.project_id, conversation_id=conversation.id, mode=ACT,
                                   text=f"Redo on the real folder: {experiment.text}", shaped_by="you",
                                   context={"reason": "the experiment could not be brought over cleanly"})
        message = (f"Chris liked the experiment “{experiment.text}” but the real folder changed in the same places, so "
                   "it could not be applied. Make the same change on the real folder, adapting it to what is there "
                   f"now. The experiment's change was:\n\n```diff\n{diff}\n```")
        return self._start(turn.id, message, author=author, record_user=False)

    def _close_copies(self, turn) -> None:
        folder = Path(self._lab(turn.project_id)[1].folder)
        copies = [turn.copy_path] if turn.copy_path else []
        copies += [a.copy_path for a in self.agents.for_turn(turn.id) if a.copy_path]
        for copy in dict.fromkeys(copies):
            repo.close_copy(folder, Path(copy))

    def _experiment(self, turn_id: str):
        turn = self.store.turn(turn_id)
        if turn.parent_id and not turn.copy_state:
            turn = self.store.turn(turn.parent_id)
        if turn.copy_state != COPY_OPEN:
            raise LabRefused("That experiment is not open.")
        return turn

    def _open_experiment(self, project_id: str):
        opened = [t for t in self.store.open_copies(project_id) if not t.parent_id]
        return opened[-1] if opened else None

    # ── Agent Room ───────────────────────────────────────────────────────────
    def room(self, turn_id: str) -> dict:
        """The deep view of a turn's team: who took part, on which model, what each did and reported."""
        turn = self.store.turn(turn_id)
        agents = []
        for agent in self.agents.for_turn(turn.id):
            view = agent.as_product()
            view["diff"] = agent.outcome.get("diff", "")[:60000]
            agents.append(view)
        lead = {"label": team_mod.short(turn.context) if turn.context.get("model") else "Verdell",
                "model": turn.context.get("model", ""), "provider": turn.context.get("provider", ""),
                "role": "lead", "state": turn.state} if turn.execution_id else None
        return {"turn": turn.as_product(), "team": turn.context.get("team"), "lead": lead, "agents": agents}

    def say_to_agent(self, agent_id: str, text: str, *, author: str = "human:chris") -> dict:
        """Chris speaks to one agent in the room. It hears it now if it is working, or picks its work up again."""
        agent = self.agents.get(agent_id)
        text = (text or "").strip()
        if not text:
            raise LabRefused("Say what you want it to hear.")
        live = self.app.runner.live.get(agent.execution_id) if agent.execution_id else None
        said = [*agent.outcome.get("said", []), text]
        self.agents.update(agent.id, outcome={**agent.outcome, "said": said, "said_pending": True})
        if live is not None:
            live.steer(text, Author.parse(author))
            return {"agent": self.agents.get(agent.id).as_product(), "steered": True}
        if not agent.execution_id:
            raise LabRefused("That agent has not started yet.")
        self._launch_agent(self.agents.get(agent.id), f"Chris, in the Agent Room: {text}", author=author, resume=True)
        return {"agent": self.agents.get(agent.id).as_product()}

    def _is_contest(self, turn) -> bool:
        return (turn.context.get("team") or {}).get("kind") == team_mod.CONTEST

    def _contenders(self, turn):
        return [a for a in self.agents.for_turn(turn.id) if a.role == CONTENDER]

    def _which_contender(self, turn, text: str):
        contenders = self._contenders(turn)
        folded = text.lower()
        for index, words in enumerate((("first", " a ", "a's", "one", "1", "left"), ("second", " b ", "b's", "two", "2",
                                                                                     "right"))):
            if index < len(contenders) and any(w in f" {folded} " for w in words):
                return contenders[index]
        for name in team_mod.named(text):
            for agent in contenders:
                choice, _ = model_choice.resolve(self.app, name)
                if choice is not None and choice.account == agent.choice.get("account"):
                    return agent
        return None

    def _launch_agent(self, agent, message: str, *, author: str, resume: bool, workspace: Path | None = None,
                      materials=()) -> None:
        if resume and agent.execution_id:
            record = self.app.executions.get(agent.execution_id)
        else:
            turn = self.store.turn(agent.turn_id)
            folder = workspace or Path(self._lab(turn.project_id)[1].folder)
            # An agent's words go to its own room, not the thread: no conversation, so the thread keeps one voice.
            record = self.app.executions.create(
                project_id=turn.project_id, member_id=agent.choice.get("member_id") or VERDELL_ID, objective_id="",
                handoff_id="", tool_policy={}, workspace=str(folder), kind=WorkKind.CONVERSATION.value,
                title=f"{agent.role.title()}: {agent.label}", conversation_id="")
            self.app.settings.put(f"lab:exec:{record.id}", True)
        room_turn = self.store.turn(agent.turn_id)
        from .. import presence
        origin = presence.launch_origin(getattr(self._attaching, "client", "") or None, room_turn.context.get("client"))
        if room_turn.context.get("client") != origin:
            self.store.update_turn(room_turn.id, context={**room_turn.context, "client": origin})
        self._give_attached(record, self.store.turn(agent.turn_id))
        if materials:
            self.app.materials.give(list(materials), execution_id=record.id, note="handed over in the room")
        self.agents.update(agent.id, execution_id=record.id, state="working")
        token = presence.ORIGIN.set(origin)  # every agent in a room the phone started runs as phone work
        try:
            self.app.work._launch(record, message=message, author=author, resume=resume)
        except Exception as exc:
            self.agents.update(agent.id, state="failed", report=str(exc)[:400])
            log.warning("agent %s could not start: %s", agent.id, exc)
            self._background(lambda: self._agent_settled(agent.id))
        finally:
            presence.ORIGIN.reset(token)

    def _shape_agent(self, record, project, agent, *, policy: ToolPolicy, where: str) -> LabLaunch:
        turn = self.store.turn(agent.turn_id)
        lab = self.store.project(project.id)
        folder = Path(record.workspace)
        if agent.choice.get("member_id"):
            return self._shape_member(record, project, agent, turn, lab, folder, policy=policy)
        in_copy = folder != Path(lab.folder)
        capabilities = set(policy.capabilities) - _NOT_LAB - {C.CANON_RECORD}
        if agent.role == CONTENDER:
            mode, role_text = ACT, team_mod.CONTENDER
        else:
            capabilities -= _NOT_THINKING
            mode = THINK
            role_text = {REVIEWER: team_mod.REVIEWER, IMPLEMENTER: team_mod.IMPLEMENTER_FINDINGS}.get(
                agent.role, team_mod.INVESTIGATOR)
        capabilities |= {C.CANON_READ}
        grant = ToolPolicy(f"lab:{agent.role}", frozenset(capabilities), policy.mcp_servers)
        prompt = lab_system_prompt(
            title=project.title, folder=str(folder), stack=lab.stack, git=repo.status(folder),
            brain="\n\n".join(part for part in (self._creative_direction(project.id),
                                                 self.brain.context_block(project.id, recent=False, task=turn.text,
                                                                          execution_id=record.id)) if part),
            mode=mode, proof=list(lab.proof), where=where, copy_of=lab.folder if in_copy else "")
        prompt += "\n\n" + role_text + f"\n\nWhat Chris asked: {turn.text}"
        route_id = ""
        try:
            route_id = model_choice.route_id(self.app, model_choice.ModelChoice(
                agent.choice["account"], agent.choice["model"], agent.choice.get("label", ""), ""))
        except Exception as exc:
            log.warning("no route for agent %s: %s", agent.id, exc)
        return LabLaunch(prompt=prompt, policy=grant, route_id=route_id)

    def _agent_finished(self, agent, record, outcome) -> None:
        if agent.state != "working":
            return
        state = {ExecutionState.COMPLETED: "done", ExecutionState.INTERRUPTED: "stopped"}.get(outcome.state, "failed")
        report = (outcome.final_text or redact(outcome.error) or "").strip()
        stage = (self.store.turn(agent.turn_id).context.get("team") or {}).get("stage", "")
        # What each participant said at each step: the room's record of the exchange.
        rounds = [*agent.outcome.get("rounds", []), {"stage": stage, "text": report[:6000]}]
        self.agents.update(agent.id, state=state, report=report[:12000],
                           outcome={**agent.outcome, **self._how(record), "rounds": rounds})
        self._background(lambda: self._agent_settled(agent.id))

    def _agent_settled(self, agent_id: str) -> None:
        agent = self.agents.get(agent_id)
        turn = self.store.turn(agent.turn_id)
        if agent.outcome.get("said_pending"):
            # A word from Chris in the room is answered in the room; the turn's result stands unless work changed.
            self.agents.update(agent.id, outcome={**agent.outcome, "said_pending": False})
            if agent.role == CONTENDER:
                self._prove_contender(agent.id)
            return
        if agent.role == REVIEWER:
            self._after_review(turn.id, agent.id)
        elif agent.role == INVESTIGATOR:
            if all(a.state not in ("working", "waiting") for a in self.agents.for_turn(turn.id)
                   if a.role == INVESTIGATOR):
                self._synthesize(turn.id)
        elif agent.role == CONTENDER:
            self._prove_contender(agent.id)
        elif agent.role in (DESIGNER, IMPLEMENTER):
            self._together_step(turn.id)

    # talking to one member: a specialist consultation, or work within their craft
    def _address_names(self, project_id: str) -> dict[str, str]:
        """What each member may be called here: full name, first name, and (for members backed by a craft in this
        project) the craft's own names — "Godot Engineer" means whoever carries that craft on this project."""
        names: dict[str, str] = {}
        for member in self.app.members.list():
            names.setdefault(member.name.lower(), member.id)
            names.setdefault(member.name.split()[0].lower(), member.id)
            scope = craft_scope.scope_of(self.app, member.id, project_id)
            backing = self.app.crafts.backing(member.id, project_id)
            if backing is not None:
                names.setdefault(backing.name.lower(), member.id)
            if scope is not None:
                for name in craft_scope.craft_names(scope):
                    names.setdefault(name, member.id)
        return names

    def _addressed(self, project_id: str, text: str):
        return team_mod.addressed(text, self._address_names(project_id))

    def _start_specialist(self, project, lab, address, text: str, *, mode: str, author: str, experiment=None):
        """Chris talked to one member. They answer as themselves. They build only when their craft here includes
        implementation and the task falls within it — then in an isolated copy, with the craft's tools and files only."""
        member_id, said = address
        member = self.app.members.get(member_id)
        first = member.name.split()[0]
        scope = craft_scope.scope_of(self.app, member.id, project.id)
        wants = mode or shape(said).mode
        is_task = wants in (ACT, TRY, PROPOSE)
        inside, hits = craft_scope.within(scope, said) if scope is not None else (False, [])
        builds = is_task and scope is not None and inside
        backing = self.app.crafts.backing(member.id, project.id)
        specialist = {"member_id": member.id, "name": member.name, "role": member.role,
                      "craft": backing.name if backing is not None else ""}
        note = ""
        if is_task and not builds:
            note = (f"That is outside {member.name}'s {scope.craft_name} craft here ({scope.covers}), so {first} looked "
                    "and advised without changing anything." if scope is not None else
                    f"{first} advises; {first} doesn't change files. Say “have Haiku make those changes” to build it.")
        conversation = self.app.conversations.open(project_id=project.id, member_id=VERDELL_ID)
        reason = (f"within the {scope.craft_name} craft ({', '.join(hits[:3])}): built in a separate copy"
                  if builds else "a consultation: read-only")
        turn = self.store.add_turn(
            project_id=project.id, conversation_id=conversation.id, mode=TRY if builds else THINK, text=text,
            shaped_by="you", context={"reason": reason, "specialist": specialist,
                                      "scope": scope.as_dict() if builds else None,
                                      **({"scope_note": note} if note else {}),
                                      **({"in_experiment": True} if experiment is not None else {})},
            parent_id=experiment.id if experiment is not None else "")
        if experiment is not None:
            self.store.update_turn(turn.id, copy_path=experiment.copy_path)
        if builds:
            if not repo.is_git(Path(lab.folder)):
                raise LabRefused(f"{first} builds in an isolated copy, which needs a git repository.")
            return self._start_experiment(turn.id, said, author=author, member_id=member.id)
        message = said if not note else f"{said}\n\n(Advise only: {note})"
        self.app.conversations.add_message(conversation.id, "user", text)
        return self._start(turn.id, message, author=author, record_user=False, member_id=member.id,
                           folder=Path(experiment.copy_path) if experiment is not None else None)

    def _shape_specialist(self, record, project, turn, *, policy: ToolPolicy, where: str) -> LabLaunch:
        """A member voicing a turn: their own identity and route, and tools decided by this task alone."""
        member = self.app.members.get(turn.context["specialist"]["member_id"])
        lab = self.store.project(project.id)
        folder = Path(record.workspace)
        in_copy = folder != Path(lab.folder)
        scope = craft_scope.SCOPES.get((turn.context.get("scope") or {}).get("craft_id", ""))
        mode = turn.mode
        extra_roots: tuple = ()
        evidence_dir = ""
        if mode == SHOW:
            capabilities = {C.WORKSPACE_READ, C.TERMINAL, C.VISION, C.ARTIFACT_SUBMIT, C.ARTIFACT_READ, C.CANON_READ}
            evidence = Path(self.app.data_dir) / "lab" / "evidence" / turn.id
            evidence.mkdir(parents=True, exist_ok=True)
            evidence_dir, extra_roots = str(evidence), (Root(evidence, WRITE),)
        elif scope is not None and mode in (ACT, TRY):
            capabilities = set(scope.capabilities)
        else:
            capabilities = set(craft_scope.CONSULT)
        grant = ToolPolicy(f"lab:member:{mode}", frozenset(capabilities), frozenset())
        work = self.app.work
        prompt = work.member_prompt(member, project, work.autonomy(project.id), workspace=folder, roots=(),
                                    background=False, route=None, task=turn.text, execution_id=record.id)
        lab_part = [f"You are working in LAB on this project's software, in {folder}"
                    + (f" (an isolated copy; the real folder {lab.folder} is untouched until Chris keeps it)."
                       if in_copy else ".")]
        if mode == SHOW:
            from .prompts import SHOW as SHOW_TEXT
            hints = [*repo.run_hints(folder), self.app.screen.hint()]
            lab_part.append(SHOW_TEXT.format(subject=turn.text, evidence=evidence_dir,
                                             hints="How this project runs, from its own files: " + "; ".join(hints)))
        elif scope is not None and mode in (ACT, TRY):
            lab_part.append(f"For this task you work as the {scope.craft_name}: {scope.covers}. You may change only "
                            f"files matching {', '.join(scope.writes)}. If the task needs anything outside that, say so "
                            "and leave it. Verdell runs the project's proof independently when you finish.")
            if lab.proof:
                lab_part.append("How this project proves work: " + "; ".join(f"{p['label']}: `{p['command']}`"
                                                                         for p in lab.proof))
            lab_part.append("Report in a few lines: what you changed and why, what you verified, and what is left.")
        else:
            lab_part.append("This is a consultation. Chris asked you directly: answer as yourself, from your craft and "
                            "the project's own files and evidence. You have read-only tools here; do not try to change "
                            "anything.")
            if turn.context.get("scope_note"):
                lab_part.append(turn.context["scope_note"])
        lab_part.append("Never commit, push or change branches. Do not mention internal ids or tool names.")
        recent = self.brain.recent_block(project.id)
        prompt += "\n\n" + "\n\n".join(lab_part + ([recent] if recent else []))
        self.store.update_turn(turn.id, context={**turn.context, "grant": sorted(str(c) for c in capabilities),
                                                 "workspace": str(folder),
                                                 **({"evidence_dir": evidence_dir} if evidence_dir else {})})
        return LabLaunch(prompt=prompt, policy=grant, route_id="", roots=extra_roots)

    # mixed teams: Collective members with LAB
    def _member_choice(self, member) -> dict:
        return {"member_id": member.id, "name": member.name, "role": member.role,
                "label": f"{member.name} · {member.role}"}

    def _shape_member(self, record, project, agent, turn, lab, folder: Path, *, policy: ToolPolicy) -> LabLaunch:
        """A Collective member in LAB is themselves — identity, craft, the project as the Collective knows it — with
        only the tools their part here needs: read, look, research, suggest Canon. Their own route voices them."""
        member = self.app.members.get(agent.choice["member_id"])
        allowed = {c for c in policy.capabilities if str(c) in team_mod.MEMBER_IN_LAB}
        grant = ToolPolicy(f"lab:member:{agent.role}", frozenset(allowed | {C.WORKSPACE_READ, C.ARTIFACT_READ,
                                                                            C.CANON_READ, C.VISION}), frozenset())
        work = self.app.work
        prompt = work.member_prompt(member, project, work.autonomy(project.id), workspace=folder, roots=(),
                                    background=False, route=None, task=turn.text, execution_id=record.id)
        prompt += "\n\n" + "\n\n".join(part for part in (
            f"LAB is working on this project's software in {lab.folder}. In LAB you can read its files and look at "
            "images and evidence; you have no tools that change files, run commands or produce media here.",
            team_mod.REVIEWER if agent.role == REVIEWER else team_mod.DESIGNER,
            self.brain.recent_block(project.id)) if part)
        return LabLaunch(prompt=prompt, policy=grant, route_id="")

    def _start_together(self, turn, team, *, author: str):
        """Members and a coding agent work a direction out: the members read it, the coding agent answers with what the
        code allows, the lead member settles it. The result is a proposal Chris approves before anything is built."""
        project = self.app.projects.get(turn.project_id)
        pool = self.app.members.list_project(project.id) or self.app.members.list()
        members = [self.app.members.get(mid) for mid in team.members] or (
            team_mod.relevant_members(pool, turn.text) if team.collective else [])
        if not members:
            return self._plan_plain(turn, author)
        implementers, notes = team_mod.choose(self.app, project.id, team_mod.Team(team_mod.COMPARE, team.names),
                                              count=1)
        if not implementers:
            return self._plan_plain(turn, author)
        implementer = implementers[0]
        self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
        designers = [self.agents.add(turn_id=turn.id, project_id=project.id, role=DESIGNER,
                                     label=f"{m.name} · {m.role}", choice=self._member_choice(m)) for m in members]
        self.agents.add(turn_id=turn.id, project_id=project.id, role=IMPLEMENTER, label=implementer.label,
                        choice=implementer.as_dict())
        self.store.update_turn(turn.id, state="teaming", choice={**implementer.as_dict(), "by": "team"}, context={
            **turn.context, "team": {**team.as_dict(), "stage": "reading", "members": [m.id for m in members]},
            **({"choice_note": "; ".join(notes)} if notes else {})})
        for agent in designers:
            self._launch_agent(agent, f"{team_mod.DESIGN_READ}\n\nChris asked: {turn.text}", author=author,
                               resume=False)
        return self.store.turn(turn.id)

    def _plan_plain(self, turn, author: str):
        self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
        self.store.update_turn(turn.id, state="planning", context={**turn.context, "team": None})
        self._background(lambda: self._plan(turn.id))
        return self.store.turn(turn.id)

    def _together_step(self, turn_id: str) -> None:
        turn = self.store.turn(turn_id)
        team = turn.context.get("team") or {}
        agents = self.agents.for_turn(turn.id)
        designers = [a for a in agents if a.role == DESIGNER]
        implementer = next((a for a in agents if a.role == IMPLEMENTER), None)
        stage = team.get("stage")
        if team.get("kind") == team_mod.LOOK:
            return self._look_done(turn.id)
        if any(a.state in ("working", "waiting") for a in agents if a.role != IMPLEMENTER or stage != "reading"):
            return
        reads = "\n\n".join(f"--- {team_mod.short(a.choice)} ({a.choice.get('role')}) ---\n{a.report[:5000]}"
                             for a in designers if a.report)
        lead = designers[0] if designers else None
        if stage == "reading" and implementer is not None:
            self._set_stage(turn, "findings")
            self._launch_agent(implementer, f"{team_mod.IMPLEMENTER_FINDINGS}\n\nChris asked: {turn.text}\n\n{reads}",
                               author="system:verdell-lab", resume=False)
        elif stage == "findings" and lead is not None and implementer is not None:
            self._set_stage(turn, "settling")
            others = "\n\n".join(f"--- {team_mod.short(a.choice)} ---\n{a.report[:3000]}" for a in designers[1:])
            self._launch_agent(lead, f"{team_mod.SETTLE}\n\n--- {team_mod.short(implementer.choice)} (implementation) "
                                     f"---\n{implementer.report[:6000]}" + (f"\n\nThe other members said:\n{others}"
                                                                            if others else ""),
                               author="system:verdell-lab", resume=True)
        elif stage == "checking" and lead is not None:
            self._check_done(turn, lead)
        elif stage == "settling" and lead is not None:
            settled = lead.report.strip()
            self._set_stage(turn, "planning", settled=settled[:4000])
            self.store.update_turn(turn.id, state="planning")
            self._background(lambda: self._plan(turn.id, settled=settled, lead=team_mod.short(lead.choice),
                                                with_=team_mod.short(implementer.choice) if implementer else ""))

    def _set_stage(self, turn, stage: str, **extra) -> None:
        turn = self.store.turn(turn.id)
        self.store.update_turn(turn.id, context={**turn.context, "team": {**(turn.context.get("team") or {}),
                                                                          "stage": stage, **extra}})

    def _after_team_build(self, turn_id: str) -> None:
        """A direction a team settled was built and proven: show it running, so the member can judge the real thing."""
        turn = self.store.turn(turn_id)
        team = turn.context.get("team") or {}
        if team.get("kind") != team_mod.TOGETHER or team.get("stage") != "building" or turn.state not in (
                "proven", "changed"):
            return
        self._set_stage(turn, "showing")
        conversation = self.app.conversations.open(project_id=turn.project_id, member_id=VERDELL_ID)
        text = f"Show me it working: {turn.proposal.get('title') or turn.text}"
        shown = self.store.add_turn(project_id=turn.project_id, conversation_id=conversation.id, mode=SHOW, text=text,
                                    shaped_by="verdell", context={"reason": "the team's direction was built"},
                                    parent_id=turn.id, choice=turn.choice)
        self._start(shown.id, text, author="system:verdell-lab", record_user=False)

    def _design_check(self, built_id: str, shown_id: str) -> None:
        built = self.store.turn(built_id)
        team = built.context.get("team") or {}
        if team.get("kind") != team_mod.TOGETHER or team.get("stage") not in ("showing", "building"):
            return
        lead = next((a for a in self.agents.for_turn(built.id) if a.role == DESIGNER), None)
        if lead is None:
            return
        shown = self.store.turn(shown_id)
        self._set_stage(built, "checking", shown=shown.id)
        ids = ", ".join(a["id"] for a in (shown.evidence or {}).get("artifacts", [])) or "none were filed"
        message = (f"{team_mod.DESIGN_CHECK}\n\nWhat you settled:\n{team.get('settled', '')[:3000]}\n\nShow Me: "
                   f"{(shown.evidence or {}).get('verdict', '')}\nEvidence to look at (artifact ids): {ids}\n\n"
                   f"The change:\n```diff\n{built.changes.get('diff', '')[:16000]}\n```")
        self._launch_agent(lead, message, author="system:verdell-lab", resume=True)

    def _start_look(self, turn, team, *, author: str):
        """A member looks at what LAB built, in their own role; Verdell relays what they see."""
        conversation = self.app.conversations.get(turn.conversation_id)
        self.app.conversations.add_message(conversation.id, "user", turn.text)
        built = next((t for t in reversed(self.store.turns(turn.project_id, limit=40))
                      if t.mode in (ACT, TRY) and t.changes.get("files") and t.id != turn.id), None)
        shown = [e for e in self.app.evidence.for_project(turn.project_id, limit=10) if e.kind == SHOWN]
        members = [self.app.members.get(mid) for mid in team.members]
        agents = [self.agents.add(turn_id=turn.id, project_id=turn.project_id, role=DESIGNER,
                                  label=f"{m.name} · {m.role}", choice=self._member_choice(m)) for m in members]
        self.store.update_turn(turn.id, state="teaming", context={
            **turn.context, "team": {**team.as_dict(), "stage": "looking"},
            "looked_at": built.id if built else ""})
        subject = ""
        if built is not None:
            subject = (f"What was built: {built.proposal.get('title') or built.text}\n```diff\n"
                       f"{built.changes.get('diff', '')[:16000]}\n```")
        if shown:
            subject += "\n\nEvidence to look at (artifact ids): " + ", ".join(
                aid for e in shown[:2] for aid in e.artifact_ids) + f"\nShow Me said: {shown[0].verdict}"
        where = self._folder_of(built) if built is not None else None
        looked = [aid for e in shown[:2] for aid in e.artifact_ids]
        self.store.update_turn(turn.id, context={**self.store.turn(turn.id).context, "looked_at_materials": looked})
        for agent in agents:
            self._launch_agent(agent, f"{team_mod.LOOK_AT}\n\nChris asked: {turn.text}\n\n{subject or 'Nothing has been built yet in this project; say so.'}",
                               author=author, resume=False, workspace=where, materials=looked)
        return self.store.turn(turn.id)

    def _look_done(self, turn_id: str) -> None:
        turn = self.store.turn(turn_id)
        agents = self.agents.for_turn(turn.id)
        if turn.state != "teaming" or any(a.state in ("working", "waiting") for a in agents):
            return
        for agent in agents:
            if agent.report:
                self._say(turn.project_id, f"{team_mod.short(agent.choice)} looked at it:\n\n{agent.report}")
                self.app.materials.reviewed(
                    list(turn.context.get("looked_at_materials") or []) + list(turn.context.get("materials") or []),
                    project_id=turn.project_id, actor=agent.choice.get("member_id") or VERDELL_ID,
                    note=agent.report, subject_id=turn.id)
                self.app.evidence.record(project_id=turn.project_id, system=LAB, kind="review",
                                         title=f"{team_mod.short(agent.choice)} looked at what was built",
                                         verdict=next((l for l in agent.report.splitlines() if l.strip()), "")[:300],
                                         passed=None, source=turn.id)
        self.store.update_turn(turn.id, state="answered")

    def _check_done(self, turn, lead) -> None:
        """The member's design check on the running result: evidence the project keeps, relayed in one voice."""
        lines = [re.sub(r"[*_`]", "", line).strip(" #") for line in lead.report.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if re.match(r"^(approve|changes needed)\b", line, re.I)), None)
        verdict = lines[at] if at is not None else (lines[0] if lines else "No verdict.")
        approved = verdict.lower().startswith("approve")
        name = team_mod.short(lead.choice)
        self._set_stage(turn, "done", check=verdict[:400], approved=approved)
        self.app.evidence.record(project_id=turn.project_id, system=LAB, kind="review",
                                 title=f"Design check by {name}: {turn.proposal.get('title') or turn.text[:80]}",
                                 verdict=verdict, passed=approved if at is not None else None, source=turn.id)
        rest = "\n".join(lines[at + 1:]) if at is not None else ""
        self._say(turn.project_id, f"{name} looked at it running: {verdict}" + (f"\n\n{rest}" if rest else "")
                  + ("" if approved else "\n\nSay “fix those” and LAB will."))

    # second opinion
    def _start_compare(self, turn, team, *, author: str):
        _, lab = self._lab(turn.project_id)
        folder = Path(lab.folder)
        self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
        choices, notes = team_mod.choose(self.app, turn.project_id, team, count=2)
        if len(choices) < 2:
            note = "Only one model is connected, so one agent looked." + (f" ({'; '.join(notes)})" if notes else "")
            turn = self.store.update_turn(turn.id, context={**turn.context, "choice_note": note, "team": None})
            return self._start(turn.id, turn.text, author=author, record_user=False)
        checkpoint = repo.checkpoint(folder, f"before: {turn.text[:60]}") if repo.is_git(folder) else ""
        self.store.update_turn(turn.id, checkpoint=checkpoint, state="working",
                               context={**turn.context, **({"choice_note": "; ".join(notes)} if notes else {})})
        # Every agent exists before any starts, so none can finish "alone" and answer for the team.
        agents = [self.agents.add(turn_id=turn.id, project_id=turn.project_id, role=INVESTIGATOR, label=choice.label,
                                  choice=choice.as_dict()) for choice in choices]
        for agent in agents:
            self._launch_agent(agent, turn.text, author=author, resume=False, workspace=folder)
        return self.store.turn(turn.id)

    def _synthesize(self, turn_id: str) -> None:
        turn = self.store.turn(turn_id)
        if turn.state != "working":
            return
        agents = [a for a in self.agents.for_turn(turn.id) if a.role == INVESTIGATOR]
        answered = [a for a in agents if a.state == "done" and a.report]
        changes = self._record_changes(turn.id) or {}
        state = "answered" if not changes.get("files") else "changed_while_thinking"
        if not answered:
            self.store.update_turn(turn.id, state="failed", context={**turn.context, "error": "no agent answered"})
            self._say(turn.project_id, "Neither agent could answer that; say it again and I'll try once more.")
            return
        if len(answered) == 1:
            only = answered[0]
            self._say(turn.project_id, f"Only {team_mod.short(only.choice)} answered:\n\n{only.report}")
            self.store.update_turn(turn.id, state=state)
            return
        message = f"Chris asked: {turn.text}\n\n" + "\n\n".join(
            f"--- {team_mod.short(a.choice)} ---\n{a.report[:8000]}" for a in answered)
        try:
            text, _ = self.app.runner.complete_once(scope_key=f"lab-room-{turn.id}", system_prompt=team_mod.SYNTHESIS,
                                                    message=message, project_id=turn.project_id, timeout=120)
        except Exception as exc:
            log.warning("synthesis for %s failed: %s", turn.id, exc)
            text = "\n\n".join(f"**{team_mod.short(a.choice)}:** {a.report}" for a in answered)
        self._say(turn.project_id, text.strip() or "The agents' answers are in the Agent Room.")
        self.store.update_turn(turn.id, state=state)

    # two approaches
    def _start_contest(self, turn, team, message: str, *, author: str, record_user: bool = True):
        _, lab = self._lab(turn.project_id)
        folder = Path(lab.folder)
        if not repo.is_git(folder):
            self.store.update_turn(turn.id, state="failed", context={**turn.context, "error": "not a git repository"})
            raise LabRefused("Trying two approaches needs a git repository.")
        if self._open_experiment(turn.project_id) is not None:
            raise LabRefused("An experiment is already open. Keep it or set it aside first.")
        choices, notes = team_mod.choose(self.app, turn.project_id, team, count=2)
        if len(choices) < 2:
            note = "Only one model is connected, so this is a single experiment." + (
                f" ({'; '.join(notes)})" if notes else "")
            turn = self.store.update_turn(turn.id, context={**turn.context, "choice_note": note, "team": None})
            return self._start_experiment(turn.id, message, author=author, record_user=record_user)
        base = repo.checkpoint(folder, f"before trying: {turn.text[:60]}")
        if record_user:
            self.app.conversations.add_message(turn.conversation_id, "user", turn.text)
        self.store.update_turn(turn.id, checkpoint=base, copy_state=COPY_OPEN, state="working",
                               context={**turn.context, **({"choice_note": "; ".join(notes)} if notes else {})})
        agents = []
        for choice in choices:
            agent = self.agents.add(turn_id=turn.id, project_id=turn.project_id, role=CONTENDER, label=choice.label,
                                    choice=choice.as_dict())
            copy = Path(self.app.data_dir) / "lab" / "experiments" / f"{turn.id}-{agent.id}"
            repo.open_copy(folder, base, copy)
            agents.append(self.agents.update(agent.id, copy_path=str(copy), checkpoint=base))
        for agent in agents:
            self._launch_agent(agent, message, author=author, resume=False, workspace=Path(agent.copy_path))
        return self.store.turn(turn.id)

    def _continue_contest(self, turn, text: str, *, author: str):
        """More words while two approaches are open go to both, each in its own copy."""
        self.app.conversations.add_message(turn.conversation_id, "user", text)
        self.store.update_turn(turn.id, state="working")
        for agent in self._contenders(turn):
            self.agents.update(agent.id, outcome={k: v for k, v in agent.outcome.items() if k != "said"})
            self._launch_agent(self.agents.get(agent.id), text, author=author, resume=True)
        return self.store.turn(turn.id)

    def _prove_contender(self, agent_id: str) -> None:
        agent = self.agents.get(agent_id)
        turn = self.store.turn(agent.turn_id)
        _, lab = self._lab(turn.project_id)
        copy = Path(agent.copy_path)
        outcome = dict(agent.outcome)
        if agent.state == "done" and copy.is_dir():
            try:
                changes = repo.changes_since(copy, agent.checkpoint)
            except repo.RepoError as exc:
                changes = {"files": [], "error": str(exc)}
            outcome.update(files=changes.get("files", []), diff=changes.get("diff", ""))
            if changes.get("files") and lab.proof:
                results = [repo.run_proof(copy, repo.ProofCommand.from_dict(p)) for p in lab.proof]
                outcome["proof"] = {"passed": all(r.passed for r in results), "results": [r.as_dict() for r in results]}
            state = "no_changes" if not changes.get("files") else (
                "proven" if outcome.get("proof", {}).get("passed") else "unproven" if outcome.get("proof") else "changed")
        else:
            state = agent.state
        self.agents.update(agent.id, state=state, outcome=outcome)
        contenders = self._contenders(turn)
        if any(a.state in ("working", "waiting", "done") for a in contenders):
            return
        if turn.state == "contest_ready":
            return
        self.store.update_turn(turn.id, state="contest_ready")
        words = {"proven": "proven", "unproven": "not proven", "changed": "unverified", "no_changes": "changed nothing",
                 "failed": "failed", "stopped": "stopped"}
        lines = "; ".join(f"{team_mod.short(a.choice)}'s is {words.get(a.state, a.state)}" for a in contenders)
        keeps = " or ".join(f"“keep {team_mod.short(a.choice)}'s”" for a in contenders
                            if a.state in ("proven", "unproven", "changed"))
        self._say(turn.project_id, f"Both approaches are ready, each in its own copy: {lines}."
                  + (f" Say {keeps}, or set both aside." if keeps else " Neither changed anything worth keeping."))

    # review
    def _maybe_review(self, turn_id: str) -> bool:
        """After the builder's work is proven (or not), a second agent reviews it when Chris asked for a review.
        Returns True when a review started (the turn's result waits for it)."""
        turn = self.store.turn(turn_id)
        team = turn.context.get("team") or {}
        if team.get("kind") != team_mod.REVIEW:
            return False
        review = turn.changes.get("review") or {}
        if review.get("fixing") and not review.get("fixed") and not review.get("declined"):
            # Did the builder change anything in answer to the review, or judge that nothing needed changing?
            changed = hash(turn.changes.get("diff", "")) != review.get("before")
            review = {**review, "fixing": False, "fixed": changed, "declined": not changed}
            self.store.update_turn(turn.id, changes={**turn.changes, "review": review})
            verdict = (f"{review.get('findings', 0)} finding(s) addressed" if changed
                       else f"{review.get('findings', 0)} point(s) raised; the builder judged no change was needed")
            self.app.evidence.record(project_id=turn.project_id, system=LAB, kind="review",
                                     title=turn.proposal.get("title") or turn.text[:120],
                                     verdict=f"Reviewed by {review.get('by')}: {verdict}; proof "
                                             f"{'passed' if turn.proof.get('passed') else 'recorded'}",
                                     passed=turn.proof.get("passed") if changed else None, source=turn.id)
            return False
        if review or not turn.changes.get("files"):
            return False
        lead = {"account": turn.context.get("provider", "")}
        member_ids = team.get("members") or []
        if member_ids:
            # A Collective member reviews it as themselves, read-only.
            choices, notes = [self._member_choice(self.app.members.get(member_ids[0]))], []
        else:
            choices, notes = team_mod.choose(self.app, turn.project_id,
                                             team_mod.Team(team_mod.REVIEW, tuple(team.get("names") or ())),
                                             count=1, lead=lead)
        if not choices:
            self.store.update_turn(turn.id, changes={**turn.changes, "review": {
                "skipped": "No second model is connected to review it." + (f" ({'; '.join(notes)})" if notes else "")}})
            return False
        choice = choices[0]
        choice_dict = choice if isinstance(choice, dict) else choice.as_dict()
        agent = self.agents.add(turn_id=turn.id, project_id=turn.project_id, role=REVIEWER,
                                label=choice_dict.get("label", ""), choice=choice_dict)
        self.store.update_turn(turn.id, state="reviewing", changes={
            **turn.changes, "review": {"agent": agent.id, "by": team_mod.short(choice_dict)},
            "state_before_review": turn.state})
        builder = ""
        if turn.execution_id:
            try:
                builder = self.app.executions.get(turn.execution_id).summary or ""
            except LookupError:
                builder = ""
        proof = "; ".join(f"{r['label']}: {'passed' if r['passed'] else 'failed'}"
                          for r in turn.proof.get("results", [])) or "no proof commands"
        message = (f"Review this change. Chris asked: {turn.proposal.get('title') or turn.text}\n\n"
                   f"The builder's report:\n{builder[:4000]}\n\nProof: {proof}\n\nThe change:\n```diff\n"
                   f"{turn.changes.get('diff', '')[:24000]}\n```\n\nStart your answer with the verdict line "
                   "(\"Approve: …\" or \"Changes needed: …\").")
        self._launch_agent(agent, message, author="system:verdell-lab", resume=False, workspace=self._folder_of(turn))
        return True

    def _after_review(self, turn_id: str, agent_id: str) -> None:
        agent = self.agents.get(agent_id)
        turn = self.store.turn(turn_id)
        by = team_mod.short(agent.choice)
        lines = [re.sub(r"[*_`]", "", line).strip(" #") for line in agent.report.splitlines() if line.strip()]
        # The verdict line may not come first; without one, nothing is sent back on a guess.
        at = next((i for i, line in enumerate(lines) if re.match(r"^(approve|changes needed)\b", line, re.I)), None)
        first = lines[at] if at is not None else ""
        approved = first.lower().startswith("approve")
        findings = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line) for line in lines[at + 1:]][:10] \
            if at is not None and not approved else []
        review = {**(turn.changes.get("review") or {}), "agent": agent.id, "by": by,
                  "verdict": first or "No clear verdict; the review is in the Agent Room.", "approved": approved,
                  "clear": at is not None, "findings": len(findings),
                  "before": hash(turn.changes.get("diff", ""))}
        before = turn.changes.get("state_before_review") or "proven"
        if agent.state != "done":
            failure = self.app.resilience.classify(agent.report, route={"account": agent.choice.get("account", ""),
                                                                        "model": agent.choice.get("model", "")})
            review["verdict"] = (f"{failure.summary} The change stands without a second review; say “review it” to "
                                 "try another reviewer." if failure.provider_related
                                 else f"{by} could not finish the review.")
            self.store.update_turn(turn.id, state=before, changes={**turn.changes, "review": review})
            return
        if not approved and findings and turn.execution_id:
            review["fixing"] = True
            self.store.update_turn(turn.id, state="repairing", changes={**turn.changes, "review": review})
            self._say(turn.project_id, f"{by} reviewed it and found {len(findings)} thing"
                                       f"{'s' if len(findings) != 1 else ''} to fix; fixing now.")
            message = (f"A second agent ({by}) reviewed your change and found:\n"
                       + "\n".join(f"- {f}" for f in findings)
                       + "\n\nFix what is right in this, say briefly why for anything you disagree with, run the checks, "
                         "and report in two or three lines.")
            self._launch(self.app.executions.get(turn.execution_id), turn.id, message, author="system:verdell-lab",
                         resume=True)
            return
        self.store.update_turn(turn.id, state=before, changes={**turn.changes, "review": review})
        self.app.evidence.record(project_id=turn.project_id, system=LAB, kind="review",
                                 title=turn.proposal.get("title") or turn.text[:120],
                                 verdict=f"Reviewed by {by}: {first}", passed=approved, source=turn.id)

    # ── model choice ─────────────────────────────────────────────────────────
    def _choice_for(self, project_id: str, text: str) -> tuple[dict, str]:
        """Who does this turn's work. Automatic unless Chris named someone (for this turn or from now on)."""
        request = model_choice.read(text, self._known_models())
        if request.automatic:
            model_choice.set_standing(self.app, project_id, None)
            return {}, "Back to automatic: Verdell chooses who does the work."
        if request.name:
            choice, why = model_choice.resolve(self.app, request.name)
            if choice is None:
                return {}, f"{why}; automatic routing did this instead."
            if request.standing:
                model_choice.set_standing(self.app, project_id, choice)
            # "Claude only": no fallback may stand in for it, whatever the failure.
            return {**choice.as_dict(), "by": "you", "standing": request.standing,
                    **({"only": True} if request.only else {})}, ""
        standing = model_choice.standing(self.app, project_id)
        if standing is not None:
            return {**standing.as_dict(), "by": "project"}, ""
        return {}, ""

    def _known_models(self) -> set[str]:
        known: set[str] = set()
        for account in model_choice.available_accounts(self.app):
            if account == "openrouter":
                continue  # hundreds of ids and a network call; named families reach it through aliases
            known.update(m.lower() for m in model_choice.models_for(self.app, account))
        return known

    def model_settings(self, project_id: str) -> dict:
        """The advanced layer: what runs automatically, any standing choice, and everything that could."""
        self._lab(project_id)
        return {**self._model_view(project_id), "options": model_choice.options(self.app)}

    def set_model(self, project_id: str, account: str = "", model: str = "") -> dict:
        self._lab(project_id)
        if not account:
            model_choice.set_standing(self.app, project_id, None)
            return self._model_view(project_id)
        views = model_choice.available_accounts(self.app)
        if account not in views:
            raise LabRefused(f"{account} is not connected.")
        if model not in model_choice.models_for(self.app, account):
            raise LabRefused(f"{views[account].get('label', account)} does not offer {model}.")
        model_choice.set_standing(self.app, project_id, model_choice.ModelChoice(
            account, model, f"{model} ({views[account].get('label', account)})", "chosen in LAB"))
        return self._model_view(project_id)

    def _model_view(self, project_id: str) -> dict:
        try:
            snapshot = self.app.route_resolver.resolve(None, project_id, role="conversation").snapshot()
            automatic = {"model": snapshot.get("model", ""), "provider": snapshot.get("account", "")}
        except Exception as exc:
            automatic = {"error": str(exc)[:200]}
        standing = model_choice.standing(self.app, project_id)
        return {"automatic": automatic, "chosen": standing.as_dict() if standing else None}

    def _route_for(self, turn) -> str:
        fallback = (turn.context.get("fallback") or {}) if turn else {}
        if fallback.get("route_id"):
            return fallback["route_id"]  # a turn keeps its fallback until it ends; recovery helps the next turn
        if not turn or not turn.choice.get("account"):
            return ""
        try:
            return model_choice.route_id(self.app, model_choice.ModelChoice(
                turn.choice["account"], turn.choice["model"], turn.choice.get("label", ""),
                turn.choice.get("asked_for", "")))
        except Exception as exc:
            log.warning("could not make a route for %s: %s", turn.choice, exc)
            return ""

    # ── proof rules ──────────────────────────────────────────────────────────
    def set_proof(self, project_id: str, proof: list[dict]) -> dict:
        self._lab(project_id)
        commands = []
        for item in proof:
            command = " ".join(str(item.get("command") or "").split())
            if not command:
                continue
            commands.append(repo.ProofCommand(label=str(item.get("label") or command)[:60], command=command,
                                              timeout=max(10, min(int(item.get("timeout") or 600), 3600)),
                                              kind=str(item.get("kind") or "test")).as_dict())
        self.store.set_proof(project_id, commands)
        return {"proof": commands}

    # ── the Project Brain (universal; LAB adds its proof rules to the view) ──
    def brain_view(self, project_id: str) -> dict:
        self._lab(project_id)
        return {**self.brain.view(project_id), "proof": list(self.store.project(project_id).proof)}

    def preview(self, project_id: str, text: str) -> dict:
        """What sending this would do, for the composer: the mode, and who answers when Chris is talking to someone."""
        chosen = shape(text)
        view = {"mode": chosen.mode, "reason": chosen.reason}
        team = team_mod.read(text, chosen.mode, self.app.members.list()) if project_id and self.store.is_lab(project_id) else None
        if team is not None and team.kind == team_mod.LOOK and len(team.members) == 1:
            member = self.app.members.get(team.members[0])
            view.update(to=member.name, role=member.role, builds=False, mode=THINK,
                        reason=f"{member.name} looks at what was built; nothing changes")
        elif project_id and self.store.is_lab(project_id) and team is None:
            address = self._addressed(project_id, text)
            if address is not None:
                member = self.app.members.get(address[0])
                scope = craft_scope.scope_of(self.app, member.id, project_id)
                said_mode = shape(address[1]).mode
                builds = scope is not None and said_mode in (ACT, TRY, PROPOSE) and craft_scope.within(scope, address[1])[0]
                view.update(to=member.name, role=member.role, builds=builds,
                            mode=TRY if builds else THINK,
                            reason=(f"{member.name} works on it as the {scope.craft_name}, in a separate copy"
                                    if builds else f"{member.name} answers as {member.name.split()[0]}; nothing changes"))
        return view

    def remember(self, project_id: str, query: str = "") -> dict:
        self._lab(project_id)
        return self.brain.remember(project_id, query)

    # ── sessions ─────────────────────────────────────────────────────────────
    def close_session(self, project_id: str) -> dict:
        """Archive the project's live session (shared with the Collective) and start clean. What mattered is
        consolidated into the Brain in the background; nothing is erased. An open experiment stays open."""
        self._lab(project_id)
        if self._running(project_id) is not None:
            raise LabRefused("Work is still running; stop it or let it finish first.")
        with self._lock:
            waiting = self._waiting_proposal(project_id)
            if waiting is not None:
                self.store.update_turn(waiting.id, state="discarded")
            session = self.brain.close_session(project_id, system=LAB)
        return {"session": session.as_product() if session else None}

    def reconsolidate(self, session_id: str) -> dict:
        session = self.brain.store.session(session_id)
        return {"session": self.brain.reconsolidate(
            session_id, context=self.brain.session_context(session.project_id, session.conversation_id,
                                                           session.started_at)).as_product()}

    def _session_context(self, project_id: str, conversation_id: str, since: float = 0.0) -> str:
        """What only LAB knows about a session: how each piece of work ended, and where the folder stands."""
        _, lab = self._lab(project_id)
        outcome = {"proven": "kept, proof passed", "unproven": "kept, proof failed", "changed": "kept, no proof",
                   "undone": "put back (no longer in the folder)", "stopped": "stopped part-way", "failed": "failed",
                   "set_aside": "tried in isolation and set aside (never reached the folder)",
                   "shown": "shown working", "not_shown": "could not be shown working"}
        work = []
        for turn in self.store.turns(project_id, conversation_id=conversation_id):
            what = turn.proposal.get("title") or turn.text[:80]
            if turn.mode in (ACT, TRY) and (turn.changes.get("files") or turn.copy_state):
                files = ", ".join(f["path"] for f in turn.changes.get("files", [])[:8])
                where = " (in an isolated experiment)" if turn.copy_state else ""
                state = outcome.get(turn.state, turn.state)
                if turn.copy_state == COPY_OPEN:
                    state = "still an open experiment (not in the folder yet)"
                work.append(f"- {what}{where}: changed {files or 'files'} — final outcome: {state}")
                if self._is_contest(turn) and turn.context.get("kept_agent"):
                    # Choosing between approaches is a decision about direction, not just an acceptance.
                    def first(agent):
                        lines = [re.sub(r"[*_`]", "", line).strip(" #") for line in agent.report.splitlines()
                                 if line.strip()]
                        return next((line for line in lines if line.lower().startswith("approach")),
                                    lines[0] if lines else "")
                    kept = [a for a in self._contenders(turn) if a.id == turn.context["kept_agent"]]
                    other = [a for a in self._contenders(turn) if a.id != turn.context["kept_agent"]]
                    if kept:
                        work.append(f"  Chris chose {team_mod.short(kept[0].choice)}'s approach ({first(kept[0])[:200]})"
                                    + "".join(f" over {team_mod.short(o.choice)}'s ({first(o)[:200]})" for o in other))
            who = turn.context.get("specialist") or {}
            if who and turn.mode in (ACT, TRY) and turn.copy_state:
                scope = turn.context.get("scope") or {}
                outside = turn.changes.get("outside_scope") or []
                work.append(f"  {who['name']} did this as the {scope.get('craft_name', 'member')}, in an isolated copy, "
                            f"with build permission scoped to {', '.join(scope.get('writes', [])[:4])}"
                            + (f"; files outside the craft: {', '.join(outside)}" if outside else "; stayed within the craft"))
            elif who and turn.mode == THINK:
                work.append(f"- Chris consulted {who['name']} ({who['role']}) directly: {turn.text[:120]}"
                            + (f" — {turn.context['scope_note']}" if turn.context.get("scope_note") else ""))
            if turn.proposal.get("team"):
                settled = turn.proposal["team"]
                check = (turn.context.get("team") or {}).get("check", "")
                approved = "approved and built it" if turn.mode == ACT and turn.state in (
                    "proven", "unproven", "changed") else "has not approved it yet"
                work.append(f"- {settled['settled_by']} and {settled['with']} settled a direction together "
                            f"({' '.join(settled['direction'].split())[:400]}); Chris {approved}"
                            + (f"; {settled['settled_by']}'s design check on the running result: {check}" if check else ""))
            if turn.mode == SHOW and turn.evidence:
                work.append(f"- Show me: {what} — {turn.evidence.get('verdict', '')}")
        git = repo.status(Path(lab.folder))
        return "\n\n".join([
            "What the session changed in LAB (final outcomes; these override anything the transcript implies):\n"
            + ("\n".join(work) or "- nothing"),
            "The folder now: " + (f"branch {git['branch']}, uncommitted files: {', '.join(git['dirty'][:20]) or 'none'}"
                                  if git.get("git") else "not a git repository"),
        ])

    # ── planning ─────────────────────────────────────────────────────────────
    def _plan(self, turn_id: str, adjustment: str = "", *, settled: str = "", lead: str = "", with_: str = "") -> None:
        turn = self.store.turn(turn_id)
        project, lab = self._lab(turn.project_id)
        message = [self._facts(project, lab), f"Objective from Chris: {turn.text}"]
        members = self.app.members.list_project(project.id)
        if members and not settled:
            message.append("Collective members who could look at a change people will see (name them in "
                           "\"design_review\" only when their role clearly fits and the change is visible):\n"
                           + "\n".join(f"- {m.name}: {m.role}" for m in members))
        team = turn.context.get("team") or {}
        settled = settled or team.get("settled", "")
        lead = lead or team.get("lead", "")
        if settled:
            message.append(f"{lead or 'The team'} settled this direction with {with_ or 'the coding agent'} "
                           f"(build exactly this):\n{settled}")
        if adjustment and turn.proposal:
            message.append("Your earlier proposal:\n" + json.dumps({k: v for k, v in turn.proposal.items()
                                                                     if k not in ("route", "proposed_at")}, indent=1))
            message.append(f"Chris's adjustment: {adjustment}")
        route = None
        route_id = self._route_for(turn)
        if route_id:
            try:
                route = self.app.route_resolver.resolve(None, project.id, override_route_id=route_id)
            except Exception as exc:
                log.info("chosen route unavailable for planning: %s", exc)
        try:
            text, used = self.app.runner.complete_once(scope_key=f"lab-plan-{turn.id}", system_prompt=PROPOSAL_PROMPT,
                                                       message="\n\n".join(message), project_id=project.id,
                                                       timeout=120, route=route)
        except Exception as exc:
            log.warning("planning %s failed: %s", turn.id, exc)
            self._plan_failed(turn, str(exc))
            return
        from ..application.proposals import extract_json_object
        data = extract_json_object(text) or {}
        proposal = _clean_proposal(data)
        if not proposal:
            self._plan_failed(turn, text[:300] or "The planner returned nothing usable.")
            return
        proposal["route"] = {"model": used.get("model", ""), "provider": used.get("account") or used.get("provider", "")}
        proposal["proposed_at"] = time.time()
        if adjustment:
            proposal["adjustments"] = [*turn.proposal.get("adjustments", []), adjustment]
            # Chris's word on a review wins over the planner's recommendation.
            if team_mod.wants_no_review(adjustment):
                proposal["review"] = False
            elif (team_mod.read(adjustment, PROPOSE) or team_mod.Team("")).kind == team_mod.REVIEW:
                proposal["review"] = True
        if data.get("needs_proposal") is False and not adjustment:
            # The planner found it trivial: skip the ceremony and act, with its plan as guidance.
            self.store.update_turn(turn.id, proposal=proposal, mode=ACT,
                                   context={**turn.context, "reason": "small enough to do directly"})
            self._start(turn.id, _carry_out(proposal, turn.text), author="human:chris", record_user=False)
            return
        if settled:
            proposal["team"] = {"settled_by": lead, "with": with_, "direction": settled[:2000]}
            self._set_stage(turn, "proposed", lead=lead)
            self._say(turn.project_id, f"{lead} and {with_} settled a direction. Here's how LAB would build it.")
        member_name = str(data.get("design_review") or "").strip()
        if member_name and not settled and not (turn.context.get("team") or {}).get("kind"):
            member = next((m for m in members if m.name.lower() == member_name.lower()
                           or m.name.split()[0].lower() == member_name.lower()), None)
            if member is not None and not team_mod.wants_no_review(adjustment):
                proposal["design_review"] = {"member_id": member.id, "name": member.name, "role": member.role}
        if adjustment and (team_mod.wants_no_review(adjustment) or re.search(r"\b(?:skip|without|no)\b.*\b(?:"
                                                                             + "|".join(re.escape(m.name.split()[0])
                                                                                        for m in members) + r")\b",
                                                                             adjustment, re.I) if members else False):
            proposal.pop("design_review", None)
        self.store.update_turn(turn.id, proposal=proposal, state="proposed")

    def _plan_failed(self, turn, why: str) -> None:
        self.store.update_turn(turn.id, state="plan_failed", context={**turn.context, "error": why[:400]})
        self._say(turn.project_id, "I couldn't put a plan together for that. Say it again, or tell me to just do it.")

    def _adjust(self, turn, text: str):
        self.app.conversations.add_message(turn.conversation_id, "user", text)
        choice, note = self._choice_for(turn.project_id, text)
        if choice:
            self.store.update_turn(turn.id, choice=choice)
        self.store.update_turn(turn.id, state="planning",
                               context={**turn.context, **({"choice_note": note} if note else {})})
        self._background(lambda: self._plan(turn.id, adjustment=text))
        return self.store.turn(turn.id)

    def _facts(self, project, lab) -> str:
        folder = Path(lab.folder)
        git = repo.status(folder)
        lines = [f"Project: {project.title}", f"Folder: {lab.folder}",
                 "Stack: " + (", ".join(lab.stack.get("languages", [])) or "unknown"),
                 "Top level: " + ", ".join(repo.top_level(folder))]
        if git.get("git"):
            lines.append(f"Branch: {git['branch']}; uncommitted: {', '.join(git['dirty'][:12]) or 'none'}")
            lines.append("Recent commits: " + "; ".join(c["subject"] for c in git["commits"][:6]))
        listed = repo.files(folder)
        if listed:
            lines.append(f"Files ({len(listed)}{'+' if len(listed) >= 300 else ''}):\n" + "\n".join(listed))
        if lab.proof:
            lines.append("Proof commands: " + "; ".join(f"{p['label']}: {p['command']}" for p in lab.proof))
        creative = self._creative_direction(project.id)
        if creative:
            lines.append(creative)
        shared = self.brain.context_block(project.id, recent=False)
        if shared:
            lines.append(shared)
        return "\n".join(lines)

    def _creative_direction(self, project_id: str) -> str:
        """A project that also lives in the Collective brings its approved creative direction into LAB."""
        if COLLECTIVE not in self.app.projects.systems(project_id):
            return ""
        creative = self.app.projects.creative(project_id)
        if not creative:
            return ""
        from ..creative.genesis import describe_direction
        text = describe_direction(creative)
        if creative.get("brief"):
            text = f"Chris's original idea, in his words: {creative['brief']}\n\n" + text
        return ("The creative direction approved for this project in the Collective (honour it in anything a person "
                "sees):\n" + text) if text.strip() else ""

    # ── running work ─────────────────────────────────────────────────────────
    def _start(self, turn_id: str, message: str, *, author: str, record_user: bool = True, member_id: str = "",
               folder: Path | None = None):
        """A turn on the real folder (or, for a consultation, an open copy), in the project's own conversation (one
        runtime session per session, per voice: Verdell's, or a member's when Chris talks to them)."""
        turn = self.store.turn(turn_id)
        folder = folder or Path(self._lab(turn.project_id)[1].folder)
        checkpoint = ""
        if repo.is_git(folder):
            try:
                checkpoint = repo.checkpoint(folder, f"before: {turn.text[:60]}")
            except repo.RepoError as exc:
                log.warning("checkpoint failed for %s: %s", turn.id, exc)
                if turn.mode == ACT:
                    self.store.update_turn(turn.id, state="failed",
                                           context={**turn.context, "error": f"Could not checkpoint: {exc}"})
                    raise LabRefused(f"Verdell could not checkpoint the folder before changing it: {exc}") from None
        self.store.update_turn(turn.id, state="working", checkpoint=checkpoint)
        conversation = self.app.conversations.get(turn.conversation_id)
        if record_user:
            self.app.conversations.add_message(conversation.id, "user", message)
        if not self.fallback.preflight(self.store.turn(turn.id), message=message):
            return self.store.turn(turn.id)  # the route is known to be down: the turn moved, asks or waits
        last = self._session_record(conversation.id, folder, member_id)
        if last is not None and last.state in (ExecutionState.COMPLETED, ExecutionState.INTERRUPTED,
                                               ExecutionState.FAILED):
            record, resume = last, True
        else:
            record = self._new_record(turn, folder, title="LAB conversation", member_id=member_id)
            resume = False
        self._launch(record, turn.id, message, author=author, resume=resume)
        return self.store.turn(turn.id)

    # ── LAB's own executions ─────────────────────────────────────────────────
    def owns(self, execution_id: str) -> bool:
        """Whether an execution is LAB's. A project worked in both systems shares one conversation; each system runs
        its own executions (and runtime sessions) inside it, so each keeps its own working character."""
        return bool(self.app.settings.get(f"lab:exec:{execution_id}"))

    def _new_record(self, turn, workspace: Path, *, title: str, member_id: str = ""):
        record = self.app.executions.create(
            project_id=turn.project_id, member_id=member_id or VERDELL_ID, objective_id="", handoff_id="", tool_policy={},
            workspace=str(workspace), kind=WorkKind.CONVERSATION.value, title=title,
            conversation_id=turn.conversation_id)
        self.app.settings.put(f"lab:exec:{record.id}", True)
        return record

    def _session_record(self, conversation_id: str, folder: Path, member_id: str = ""):
        """The LAB execution carrying this conversation on the real folder for one voice, if there is one to resume."""
        voice = member_id or VERDELL_ID
        candidates = [r for r in self.app.executions.list_recent(kinds=(WorkKind.CONVERSATION.value,), limit=200)
                      if r.conversation_id == conversation_id and self.owns(r.id) and Path(r.workspace) == folder
                      and r.member_id == voice]
        return max(candidates, key=lambda r: r.created_at) if candidates else None

    def _launch(self, record, turn_id: str, message: str, *, author: str, resume: bool) -> None:
        """Bind the turn to the execution before it starts (the launch hook reads the binding), then launch."""
        self.store.update_turn(turn_id, execution_id=record.id)
        self.app.settings.put(f"lab:pending:{record.id}", turn_id)
        turn = self.store.turn(turn_id)
        root = self.store.turn(turn.parent_id) if turn.parent_id else None
        from .. import presence
        # The request that caused this launch decides its origin; a step Verdell takes on its own (a repair, a
        # verdict question) keeps the origin of the turn it belongs to.
        origin = presence.launch_origin(getattr(self._attaching, "client", "") or None, turn.context.get("client"),
                                        root.context.get("client") if root else None)
        if turn.context.get("client") != origin:
            turn = self.store.update_turn(turn.id, context={**turn.context, "client": origin})
        self._give_attached(record, turn if turn.context.get("materials") else root)
        token = presence.ORIGIN.set(origin)
        try:
            self.app.work._launch(record, message=message, author=author, resume=resume)
        except Exception as exc:
            turn = self.store.turn(turn_id)
            # Said as a person would read it: a route problem or a stopped runtime never shows its internals.
            said = getattr(exc, "words", "") or (exc.MESSAGE if hasattr(exc, "MESSAGE") else str(exc))
            self.store.update_turn(turn_id, state="failed", context={**turn.context, "error": said[:400]})
            raise
        finally:
            presence.ORIGIN.reset(token)

    def _bound_turn(self, record):
        pending = self.app.settings.get(f"lab:pending:{record.id}") or ""
        if pending:
            try:
                return self.store.turn(pending)
            except LookupError:
                pass
        return self.store.turn_for_execution(record.id)

    def shape_launch(self, record, project, *, policy: ToolPolicy, workspace: Path, roots, where: str) -> LabLaunch:
        """Called while Verdell's launch plan is built for a LAB project: the prompt, the grant, the route and any
        extra folders for this turn's mode."""
        agent = self.agents.for_execution(record.id)
        if agent is not None:
            return self._shape_agent(record, project, agent, policy=policy, where=where)
        turn = self._bound_turn(record)
        if turn is not None and turn.context.get("specialist"):
            return self._shape_specialist(record, project, turn, policy=policy, where=where)
        mode = turn.mode if turn is not None and turn.mode in MODES else THINK
        lab = self.store.project(project.id)
        in_copy = bool(turn and turn.copy_path and Path(record.workspace) == Path(turn.copy_path))
        folder = Path(record.workspace) if in_copy else Path(lab.folder)
        capabilities = set(policy.capabilities) - _NOT_LAB
        extra_roots: tuple = ()
        evidence_dir = ""
        if mode == THINK:
            capabilities -= _NOT_THINKING
        elif mode == SHOW:
            capabilities -= _NOT_SHOWING
            capabilities |= {C.ARTIFACT_SUBMIT, C.BROWSER, C.VISION, C.TERMINAL}
            evidence = Path(self.app.data_dir) / "lab" / "evidence" / (turn.id if turn else record.id)
            evidence.mkdir(parents=True, exist_ok=True)
            evidence_dir = str(evidence)
            extra_roots = (Root(evidence, WRITE),)
        # LAB may suggest Canon; only Chris (or the Collective on his word) accepts it.
        capabilities |= {C.CANON_READ, C.CANON_PROPOSE}
        capabilities -= {C.CANON_RECORD}
        grant = ToolPolicy(f"lab:{mode}", frozenset(capabilities), policy.mcp_servers)
        plan = self._route_plan(turn, project, lab) if turn is not None else None
        focused = plan is not None and plan.context == "focused"
        prompt = lab_system_prompt(
            title=project.title, folder=str(folder), stack=lab.stack, git=repo.status(folder),
            brain="\n\n".join(part for part in (
                "" if focused else self._creative_direction(project.id),
                self.brain.context_block(project.id, empty="This project has no memory yet. Learn it from the files; "
                                                           "do not guess.",
                                         task=turn.text if turn is not None else "", execution_id=record.id,
                                         focused=focused)) if part),
            mode=mode, proof=list(lab.proof), where=where, copy_of=lab.folder if in_copy else "",
            evidence_dir=evidence_dir, run_hints=[*repo.run_hints(folder), self.app.screen.hint()] if mode == SHOW else [],
            subject=turn.text if turn is not None and mode == SHOW else "")
        if turn is not None and (turn.context.get("team") or {}).get("kind") == team_mod.REVIEW:
            prompt += ("\n\nWhen you finish, a second agent on another model reviews your change; Verdell reports what "
                       "it finds. Do not arrange a review yourself and never say one happened.")
        style = verdell_style(self.app, project.id, response=plan.response if plan is not None else "answer")
        if style:
            prompt += "\n\n" + style
        route_id = self._route_for(turn)
        if turn is not None:
            self.store.update_turn(turn.id, context={
                **self.store.turn(turn.id).context,
                "memories_used": [m.text for m in self.brain.memories(project.id)][:30],
                "recalled_used": len(self.brain.recalled(project.id)),
                "grant": sorted(str(c) for c in capabilities), "workspace": str(folder),
                **({"evidence_dir": evidence_dir} if evidence_dir else {})})
        return LabLaunch(prompt=prompt, policy=grant, route_id=route_id, roots=extra_roots,
                         role="" if route_id or plan is None else plan.role)

    def _deep_available(self, project_id: str) -> bool:
        try:
            return self.app.route_resolver.resolve_role(project_id, "reasoning") is not None
        except Exception:
            return False

    def _route_plan(self, turn, project, lab):
        """How much model this turn gets (see :mod:`verdell.steering.plan`), kept on the turn so its inspect view can
        say why, and escalated when a repair shows the fast route was not enough."""
        from ..steering import plan as steer
        size = (turn.proposal or {}).get("size", "")
        stored = turn.context.get("route_plan") or {}
        deep = self._deep_available(project.id)
        first = not (stored and stored.get("mode") == turn.mode and stored.get("size", "") == size)
        if first:
            interaction = self.app.interaction.effective(project.id)
            plan = steer.plan_turn(text=turn.text, mode=turn.mode, chosen=turn.choice, proposal=turn.proposal,
                                   engine=self.app.decisions, project_id=project.id, project=project.title,
                                   stack=", ".join(lab.stack.get("languages", [])), deep_available=deep,
                                   adhd_mode=interaction.adhd_mode,
                                   history=self.app.route_outcomes.history(project.id, turn.mode), subject=turn.id)
        else:
            plan = steer.TurnPlan.from_dict(stored)
        repairs = int((turn.changes or {}).get("repairs", 0))
        escalated = steer.escalate(plan, repairs=repairs, deep_available=deep)
        self.store.update_turn(turn.id, context={**self.store.turn(turn.id).context, "route_plan": {
            **escalated.as_dict(), "mode": turn.mode, "size": size, "label": steer.label(escalated)}})
        try:
            if first:
                self.app.route_outcomes.planned(subject_id=turn.id, project_id=project.id, system=LAB, kind=turn.mode,
                                                plan=plan.as_dict())
            if escalated.escalated and escalated is not plan:
                self.app.route_outcomes.update(turn.id, escalated=True, repairs=repairs)
        except Exception:
            log.exception("recording the route plan for %s failed", turn.id)
        return escalated

    def _outcome(self, turn_id: str, **fields) -> None:
        try:
            self.app.route_outcomes.update(turn_id, **fields)
        except Exception:
            log.exception("recording the route outcome for %s failed", turn_id)

    def _finished(self, running, outcome) -> None:
        try:
            record = self.app.executions.get(running.execution_id)
        except LookupError:
            return
        if not self.store.is_lab(record.project_id):
            return
        agent = self.agents.for_execution(record.id)
        self._adopt_outputs(record, agent)
        if agent is not None:
            self._agent_finished(agent, record, outcome)
            return
        turn = self._bound_turn(record)
        if turn is None or turn.state not in ("working", "repairing"):
            return
        context = {**turn.context, **self._how(record)}
        self._outcome(turn.id, model=context.get("model", ""), **self._usage(record))
        if outcome.state is ExecutionState.INTERRUPTED:
            self.store.update_turn(turn.id, state="stopped", context=context)
            self._record_changes(turn.id)
            return
        if outcome.state is ExecutionState.FAILED:
            self.store.update_turn(turn.id, context=context)
            if self.fallback.after_failure(self.store.turn(turn.id), record, outcome):
                return  # retried, continued on a fallback, or waiting on Chris or the provider
            self._outcome(turn.id, proof="run_failed")
            self.store.update_turn(turn.id, state="failed", context={**context, "error": redact(outcome.error, 400)})
            self._record_changes(turn.id)
            return
        self.fallback.succeeded(turn, record)
        self.store.update_turn(turn.id, context=context)
        if turn.mode == THINK:
            changes = self._record_changes(turn.id)
            self.store.update_turn(turn.id, state="answered" if not (changes or {}).get("files")
                                   else "changed_while_thinking")
            return
        if turn.mode == SHOW:
            self._collect_evidence(turn.id, record, outcome.final_text or "")
            return
        self.store.update_turn(turn.id, state="proving")
        self._background(lambda: self._verify(turn.id, repair=True))

    def _adopt_outputs(self, record, agent) -> None:
        """Everything this execution filed becomes project material: Show Me's captures as evidence, the rest as
        what the work made, each tied to its turn."""
        turn = self.store.turn(agent.turn_id) if agent is not None else self._bound_turn(record)
        if turn is None:
            return
        for artifact in self.app.ledger.list_execution(record.id):
            if artifact.created_at < turn.created_at - 1:
                continue  # a resumed session's earlier work belongs to the turn that made it
            try:
                self.app.materials.adopt(artifact.id, role="evidence" if turn.mode == SHOW else "", system=LAB,
                                         turn_id=turn.id, relation_actor=record.member_id)
            except Exception:
                log.exception("could not file %s as project material", artifact.id)

    def write_scope(self, execution_id: str):
        """The craft file scope this execution works under, when a member builds within their craft."""
        turn = self.store.turn_for_execution(execution_id)
        if turn is not None and turn.parent_id and not turn.context.get("scope"):
            turn = self.store.turn(turn.parent_id)
        scope = (turn.context.get("scope") or {}) if turn is not None else {}
        return craft_scope.SCOPES.get(scope.get("craft_id", "")) if scope else None

    def _collect_evidence(self, turn_id: str, record, reply: str) -> None:
        """What Show Me brought back: the verdict line, and every capture it filed during this turn."""
        turn = self.store.turn(turn_id)
        lines = [re.sub(r"[*_`]", "", line).strip(" #") for line in reply.splitlines() if line.strip()]
        found = next((line for line in lines if re.match(r"^(not shown|shown)\b", line, re.I)), "")
        if not found and not turn.context.get("asked_verdict"):
            # The captures may be fine but the answer wandered: ask once, briefly, for the verdict itself.
            self.store.update_turn(turn.id, state="working", context={**turn.context, "asked_verdict": True})
            self._launch(record, turn.id, "In one line, starting with \"Shown:\" or \"Not shown:\", what did your "
                                          "evidence show about what Chris asked? Nothing else.",
                         author="system:verdell-lab", resume=True)
            return
        changes = self._record_changes(turn.id) or {}
        artifacts = [a for a in self.app.ledger.list_execution(record.id) if a.created_at >= turn.created_at - 1]
        if found.lower().startswith("shown") and not artifacts and not turn.context.get("asked_captures"):
            # "Shown" is evidence brought back now, not a reading of earlier captures: ask once for fresh ones.
            self.store.update_turn(turn.id, state="working", context={**turn.context, "asked_captures": True})
            self._launch(record, turn.id, "You said it was shown, but you filed no captures in this Show Me. Run it "
                                          "now, capture what proves it (off-screen), and file each capture with "
                                          "verdell_artifact_submit. Then give the verdict line again.",
                         author="system:verdell-lab", resume=True)
            return
        shown = found.lower().startswith("shown")
        verdict = found or ("Captures filed without a verdict; look at them." if artifacts else "No verdict given.")
        if not found and artifacts:
            shown = None
        if shown and not artifacts:
            # Still nothing filed: say so rather than claim it.
            shown, verdict = None, f"{verdict} (no captures were filed this time)"
        evidence = {"verdict": verdict, "shown": shown,
                    "artifacts": [{"id": a.id, "title": a.title, "media_type": a.media_type, "kind": a.kind}
                                  for a in artifacts][:12]}
        state = "shown" if shown else "not_shown" if shown is False else "captured"
        if changes.get("files"):
            state = "changed_while_showing"
        closed = self.app.screen.settle(record.id, since=turn.created_at, all_processes=True,
                                        folders=[record.workspace, Path(self.app.data_dir) / "lab" / "evidence" / turn.id])
        if closed:
            evidence["closed"] = closed
        self.store.update_turn(turn.id, evidence=evidence, state=state)
        self.app.evidence.record(project_id=turn.project_id, system=LAB, kind=SHOWN, title=turn.text[:120],
                                 verdict=verdict, passed=shown, artifact_ids=[a["id"] for a in evidence["artifacts"]],
                                 source=turn.id)
        if turn.parent_id:
            self._background(lambda: self._design_check(turn.parent_id, turn.id))

    def _folder_of(self, turn) -> Path:
        if turn.copy_path and self.store.turn(turn.parent_id or turn.id).copy_state == COPY_OPEN:
            return Path(turn.copy_path)
        return Path(self._lab(turn.project_id)[1].folder)

    def _record_changes(self, turn_id: str) -> dict | None:
        turn = self.store.turn(turn_id)
        if not turn.checkpoint:
            return None
        try:
            changes = repo.changes_since(self._folder_of(turn), turn.checkpoint)
        except repo.RepoError as exc:
            log.warning("reading changes for %s failed: %s", turn.id, exc)
            return None
        keep = {k: v for k, v in turn.changes.items() if k in ("repairs", "kept", "review", "state_before_review",
                                                               "outside_scope", "scope_checked", "after_checkpoint",
                                                               "after_tree")}
        folder = self._folder_of(turn)
        if changes.get("files") and folder == Path(self._lab(turn.project_id)[1].folder) \
                and keep.get("after_tree") != changes.get("tree"):
            # The state this work left the real folder in is kept too, so "the version that change produced" (and
            # "before the next change") can be put back later, not only "before this change".
            try:
                keep["after_checkpoint"] = repo.pin(folder, changes["tree"], f"after: {turn.text[:60]}",
                                                    parent=turn.checkpoint)
                keep["after_tree"] = changes["tree"]
            except repo.RepoError as exc:
                log.warning("keeping the state after %s failed: %s", turn.id, exc)
        self.store.update_turn(turn.id, changes={**keep, **changes})
        return {**changes, **{k: keep[k] for k in ("after_checkpoint",) if k in keep}}

    def _verify(self, turn_id: str, *, repair: bool) -> None:
        """Proof, independent of what the model said: the project's own commands, run by code, where the work is."""
        turn = self.store.turn(turn_id)
        _, lab = self._lab(turn.project_id)
        folder = self._folder_of(turn)
        changes = self._record_changes(turn.id)
        if changes is not None and not changes.get("files"):
            self.store.update_turn(turn.id, state="no_changes",
                                   proof={"passed": None, "results": [], "note": "Nothing in the folder changed."})
            return
        if not lab.proof:
            self.store.update_turn(turn.id, state="changed",
                                   proof={"passed": None, "results": [],
                                          "note": "This project has no proof commands yet."})
            self._maybe_review(turn.id)
            return
        in_experiment = folder != Path(lab.folder)
        scope = craft_scope.SCOPES.get((turn.context.get("scope") or {}).get("craft_id", ""))
        if scope is not None and changes is not None:
            # A member building within their craft may change only what the craft owns; anything else is shown.
            outside = craft_scope.outside(scope, [f["path"] for f in changes.get("files", [])])
            turn = self.store.update_turn(turn.id, changes={**self.store.turn(turn.id).changes,
                                                            "outside_scope": outside, "scope_checked": True})
        results = [repo.run_proof(folder, repo.ProofCommand.from_dict(p)) for p in lab.proof]
        passed = all(r.passed for r in results)
        proof = {"passed": passed, "results": [r.as_dict() for r in results], "at": time.time(),
                 "where": "experiment" if in_experiment else "folder"}
        repairs = int(turn.changes.get("repairs", 0))
        if not passed and repair and repairs < REPAIR_ATTEMPTS and turn.execution_id:
            failing = next(r for r in results if not r.passed)
            self.store.update_turn(turn.id, state="repairing", proof=proof,
                                   changes={**self.store.turn(turn.id).changes, "repairs": repairs + 1})
            try:
                self._launch(self.app.executions.get(turn.execution_id), turn.id, _repair_message(failing),
                             author="system:verdell-lab", resume=True)
            except Exception as exc:
                log.warning("repair launch failed for %s: %s", turn.id, exc)
                self.store.update_turn(turn.id, state="unproven")
            return
        self.store.update_turn(turn.id, state="proven" if passed else "unproven", proof=proof)
        self._outcome(turn.id, proof="passed" if passed else "failed", repairs=repairs)
        if self._maybe_review(turn.id):
            return
        self._background(lambda: self._after_team_build(turn.id))
        if not in_experiment:
            # Evidence the project keeps: what reached the real folder, and whether its own checks passed.
            recorded = self.app.evidence.record(
                project_id=turn.project_id, system=LAB, kind=PROOF, title=turn.proposal.get("title") or turn.text[:120],
                verdict=("Proven: " if passed else "Not proven: ") + ", ".join(
                    f"{r.label} {'passed' if r.passed else 'failed'}" for r in results), passed=passed, source=turn.id)
            if passed:
                self._practice_moment(self.store.turn(turn.id), recorded)
        if turn.execution_id:
            # A practice handed to this work that ended proven worked again; one that ended unproven after its
            # repair did not (a reusable technique learns where it does not apply).
            self.brain.practices.outcome(turn.execution_id, success=passed)
        if not passed:
            failing = [r.label for r in results if not r.passed]
            where = "in the experiment" if in_experiment else "here"
            self._say(turn.project_id, f"Proof did not pass {where}: {', '.join(failing)}. The change is still in "
                                       "place and checkpointed; you can put it back, or tell me what to try.")

    def _practice_moment(self, turn, evidence) -> None:
        """Proven work that reached the real folder is offered to Practice Memory; the shared gate decides whether
        there is a lesson in it (a repaired failure, a kept experiment, a named method) or only a change."""
        changes = turn.changes or {}
        files = [f.get("path", "") for f in changes.get("files", [])]
        lines = sum(int(f.get("added", 0)) + int(f.get("removed", 0)) for f in changes.get("files", []))
        said = [m.content for m in self.app.conversations.messages(turn.conversation_id)
                if m.role == "assistant" and m.created_at >= turn.created_at][-3:]
        root = self.store.turn(turn.parent_id) if turn.parent_id else turn
        self.brain.practices.consider({
            "project_id": turn.project_id, "source": "keep" if root.copy_state == COPY_KEPT else "proof",
            "task": (turn.proposal or {}).get("title") or turn.text,
            "outcome": (evidence.verdict if evidence is not None else "proven"),
            "detail": "\n\n".join([
                "Plan: " + "; ".join((turn.proposal or {}).get("approach") or []) if turn.proposal else "",
                f"Changed: {', '.join(files[:12])} ({lines} lines)",
                f"Repairs before it passed: {changes.get('repairs', 0)}" if changes.get("repairs") else "",
                "What the worker reported:\n" + "\n---\n".join(said)[-6000:],
                ("The change:\n" + (changes.get("diff") or "")[:6000]) if changes.get("diff") else "",
            ]),
            "repairs": changes.get("repairs", 0), "lines_changed": lines, "files_changed": len(files), "files": files,
            "evidence": [{"kind": "proof", "ref": evidence.id, "passed": True, "note": evidence.verdict}]
            if evidence is not None else [],
            "materials": [a.id for a in self.app.ledger.list_execution(turn.execution_id)] if turn.execution_id else [],
            "provenance": {"turn_id": turn.id, "execution_id": turn.execution_id,
                           "checkpoint": changes.get("undo_checkpoint") or turn.checkpoint,
                           "conversation_id": turn.conversation_id},
        })

    def _usage(self, record) -> dict:
        """Tokens, cost and time the provider reported for this execution: estimates, never invented."""
        tokens, cost, elapsed = 0, 0.0, 0.0
        for segment in self.app.executions.segments(record.id):
            try:
                usage = json.loads(segment.get("usage_json") or "{}")
            except ValueError:
                usage = {}
            tokens += int(usage.get("total_tokens") or 0)
            cost += float(usage.get("estimated_cost_usd") or 0.0)
            if segment.get("started_at") and segment.get("ended_at"):
                elapsed += float(segment["ended_at"]) - float(segment["started_at"])
        return {"tokens": tokens, "cost_usd": round(cost, 6), "elapsed_s": round(elapsed, 2)}

    def _how(self, record) -> dict:
        """What ran, for the inspect view: which model answered, who chose it, and which tools the work used."""
        segments = self.app.executions.segments(record.id)
        last = segments[-1] if segments else {}
        route = last.get("route") or {}
        tools: dict[str, int] = {}
        for event in self.app.executions.tool_events(record.id):
            if event["phase"] == "start" and (not last or event["segment_seq"] == last.get("seq")):
                tools[event["executed_tool"]] = tools.get(event["executed_tool"], 0) + 1
        return {"model": last.get("actual_model") or route.get("model", ""),
                "provider": last.get("actual_provider") or route.get("account") or route.get("provider", ""),
                "routed": "you chose" if route.get("resolved_from") == "explicit-override" else "automatic",
                "tools": tools}

    def _running(self, project_id: str):
        for turn in reversed(self.store.turns(project_id, limit=20)):
            if turn.state in ("working", "repairing") and turn.execution_id in self.app.runner.live:
                return self.app.executions.get(turn.execution_id)
            for agent in self.agents.for_turn(turn.id):
                if agent.execution_id and agent.execution_id in self.app.runner.live:
                    return self.app.executions.get(agent.execution_id)
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        if conversation is None or not conversation.execution_id:
            return None
        try:
            record = self.app.executions.get(conversation.execution_id)
        except LookupError:
            return None
        if record.state is ExecutionState.RUNNING and record.id in self.app.runner.live:
            return record
        return None

    def _working_view(self, record) -> dict:
        agent = self.agents.for_execution(record.id)
        if agent is not None:
            working = [a for a in self.agents.for_turn(agent.turn_id) if a.state == "working"]
            stage = (self.store.turn(agent.turn_id).context.get("team") or {}).get("stage", "")
            who = team_mod.short(agent.choice)
            what = {REVIEWER: f"{who} is reviewing",
                    INVESTIGATOR: f"{len(working)} agents are looking independently",
                    CONTENDER: f"{len(working)} approaches in progress",
                    IMPLEMENTER: f"{who} is answering with what the code allows",
                    DESIGNER: {"reading": f"{who} is reading it", "settling": f"{who} is settling the direction",
                               "checking": f"{who} is looking at it running", "looking": f"{who} is looking at it"
                               }.get(stage, f"{who} is working")}[agent.role]
            return {"work_id": record.id, "activity": what, "mode": THINK if agent.role != CONTENDER else TRY,
                    "turn_id": agent.turn_id, "experiment": agent.role == CONTENDER, "team": True}
        turn = self._bound_turn(record)
        experiment = bool(turn and turn.copy_path and self._open_experiment(turn.project_id) is not None
                          and Path(record.workspace) == Path(turn.copy_path))
        return {"work_id": record.id, "activity": record.activity or "Working",
                "mode": turn.mode if turn else THINK, "turn_id": turn.id if turn else "", "experiment": experiment}

    def _waiting_proposal(self, project_id: str):
        return next((t for t in reversed(self.store.turns(project_id, limit=10)) if t.state == "proposed"), None)

    def _say(self, project_id: str, text: str) -> None:
        conversation = self.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
        self.app.conversations.add_message(conversation.id, "assistant", text)

    def _background(self, fn) -> None:
        if self.run_inline:
            fn()
            return

        def run():
            try:
                fn()
            except Exception:
                log.exception("LAB background step failed")

        threading.Thread(target=run, name="verdell-lab", daemon=True).start()


def _clean_proposal(data: dict) -> dict:
    def text(value, limit):
        return " ".join(str(value or "").split())[:limit]

    def items(value, limit=8):
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [text(v, 300) for v in value if text(v, 300)][:limit]

    title, summary, approach = text(data.get("title"), 90), text(data.get("summary"), 600), items(data.get("approach"))
    if not title or not (summary or approach):
        return {}
    size = text(data.get("size"), 10).lower()
    return {"title": title, "summary": summary, "approach": approach, "touches": items(data.get("touches")),
            "leaves_alone": items(data.get("leaves_alone")), "proof": items(data.get("proof")),
            "risks": items(data.get("risks"), 5), "size": size if size in ("small", "medium", "large") else "medium",
            "review": data.get("review") is True, "note": text(data.get("note"), 300)}


def _carry_out(proposal: dict, objective: str) -> str:
    if not proposal:
        return objective
    lines = [f"Chris approved this plan. Carry it out now.\n\nObjective: {objective}", f"Plan: {proposal['title']}"]
    if proposal.get("summary"):
        lines.append(f"Done means: {proposal['summary']}")
    lines += [f"{i}. {step}" for i, step in enumerate(proposal.get("approach", []), 1)]
    if proposal.get("leaves_alone"):
        lines.append("Do not touch: " + "; ".join(proposal["leaves_alone"]))
    if proposal.get("adjustments"):
        lines.append("Chris's adjustments (they win over the plan): " + "; ".join(proposal["adjustments"]))
    if proposal.get("proof"):
        lines.append("Verify with: " + "; ".join(proposal["proof"]))
    return "\n".join(lines)


def _repair_message(failing: "repo.ProofResult") -> str:
    return (f"Verdell ran the project's proof after your change and it did not pass.\n\n{failing.label} "
            f"(`{failing.command}`) exited {failing.exit_code}{' after timing out' if failing.timed_out else ''}. "
            f"The end of its output:\n\n```\n{failing.output[-3500:]}\n```\n\nFind the cause and fix it (the change, "
            "not the test, unless the test is wrong). Run the check yourself, then report in two or three lines.")
