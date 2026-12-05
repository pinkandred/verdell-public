"""Putting code back to an earlier point, safely. The past is not changed: the present adopts an old state.

"Put the code back to before the landing change" is resolved from project history (the change's own records and the
checkpoint taken just before it), never from how recent something was in the conversation. When more than one point
fits, Chris is asked (Needs You) rather than guessed for.

A restore is two steps. The plan shows exactly what will change, which uncommitted or never-checkpointed work it
would overwrite, and what proof will run. Confirming it checks the folder has not changed since, checkpoints the
current state (so the restore can be undone), puts the files back, runs the project's proof, and records the restore
as a new event. It touches files only: Brain, Canon, decisions and Practice Memory stay as they are now. Making an old
decision current again is Chris's explicit, present-day act.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from ..ids import new_id
from . import events as history
from . import when as when_mod
from .events import EXACT, clean

#: A plan is shown, then confirmed. After this long it is stale and has to be asked for again.
PLAN_TTL = 3600
KNOWLEDGE_NOTE = ("Only files change. What the project knows (Brain, Canon, decisions, Practice Memory) stays as it is "
                  "now; to make an old decision current again, say so and it will be recorded as a new decision.")
_LANDING = ("work.proven", "work.unproven", "work.changed", "experiment.kept", "change.redone", "change.undone",
            "restore.performed", "restore.undone", "experiment.set_aside")
_DEICTIC = re.compile(r"\b(?:that|the last|the latest|the previous|this|the) (experiment|change|restore)\b", re.I)
_REVIEW = re.compile(r"\b(before|after) (\w+(?: \w+)?) (?:reviewed|looked at|checked|saw)\b", re.I)
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "one": 1, "two": 2, "three": 3, "four": 4}


class RestoreRefused(RuntimeError):
    """A restore Verdell will not do, with the reason a person can read."""


class Restorer:
    def __init__(self, app, machine) -> None:
        self.app = app
        self.machine = machine

    # ── where the code was ───────────────────────────────────────────────────
    @staticmethod
    def after(event) -> str:
        """The checkpoint holding the folder as it was right after this event."""
        refs = event.refs
        if event.kind in ("restore.performed", "restore.undone", "change.undone", "change.redone"):
            return refs.get("target", "")
        if event.kind.startswith(("work.", "experiment.kept")) and refs.get("where") != "experiment":
            return refs.get("after_checkpoint", "")
        return ""

    @staticmethod
    def before(event) -> str:
        """The checkpoint holding the folder as it was right before this event."""
        refs = event.refs
        if event.kind in ("restore.performed", "restore.undone", "change.undone", "change.redone"):
            return refs.get("undo_checkpoint", "")
        return refs.get("checkpoint", "")

    def points_of(self, event) -> list[dict]:
        folder = self._folder(event.project_id, required=False)
        if folder is None:
            return []
        from ..lab import repo
        out = []
        for which, sha in (("before", self.before(event)), ("after", self.after(event))):
            if sha and repo.exists(folder, sha):
                out.append({"which": which, "event_id": event.id, "label": f"{which} “{_subject_of(event)}”"})
        return out

    def describe(self, project_id: str, checkpoint: str, *, now: float) -> dict:
        folder = self._folder(project_id, required=False)
        from ..lab import repo
        return {"checkpoint": checkpoint[:10], "restorable": bool(folder and repo.exists(folder, checkpoint))}

    def code_at(self, project_id: str, at: float, *, now: float) -> dict | None:
        """The folder as of ``at``: the state after the last recorded change at or before it. Exact as of that
        checkpoint; hand edits made after it and before ``at`` were never captured."""
        found = [e for e in self.machine.events.list(project_id, until=at, kinds=_LANDING) if self.after(e)]
        if not found:
            return None
        last = found[-1]
        return {**self.describe(project_id, self.after(last), now=now), "as_of": last.at,
                "when": when_mod.when(last.at, now), "from": f"after “{_subject_of(last)}”", "event_id": last.id,
                "note": "Exact as of that checkpoint; edits made by hand after it were not captured."}

    # ── resolving words to a point ───────────────────────────────────────────
    def plan_from_words(self, project_id: str, text: str, *, material_id: str = "", now: float | None = None) -> dict:
        now = now or time.time()
        if self._folder(project_id, required=False) is None:
            return {"answer": "This project has no code folder in LAB, so there is no code to put back."}
        points = self.resolve(project_id, text, material_id=material_id, now=now)
        if isinstance(points, dict):
            return points
        if not points:
            return {"answer": "I couldn't find that point in this project's history. Say which change, e.g. “before "
                              "the landing change”."}
        if len(points) > 1:
            return self.clarify(project_id, text, points, now=now)
        return self.plan(project_id, points[0], now=now)

    def resolve(self, project_id: str, text: str, *, material_id: str = "", now: float) -> list[dict] | dict:
        """Candidate points for the words, from provenance. One means resolved; several mean ask."""
        machine = self.machine
        read = machine.read_question(text, now=now, material_id=material_id)
        if read["material_id"] and (material_id or re.search(r"\bproduced|made|created|screenshot|capture\b", text,
                                                              re.I)):
            return self._material_point(project_id, read["material_id"], now=now)
        review = _REVIEW.search(text)
        if review:
            who = review.group(2).lower()
            looks = [e for e in machine.events.list(project_id, kinds=("member.contributed",))
                     if who in (e.refs.get("name", "") or "").lower() or who in e.summary.lower()]
            if not looks:
                return {"answer": f"I couldn't find {review.group(2)} reviewing anything in this project."}
            if len({e.refs.get("turn_id") for e in looks}) > 1 and not read["subject"]:
                looks = looks[-1:]  # "it": the latest thing they reviewed
            look = looks[-1]
            state = self.code_at(project_id, look.at - 0.001 if review.group(1).lower() == "before" else look.at,
                                 now=now)
            if state is None:
                return []
            source = machine.events.get(state["event_id"])
            return [self._point(source, "after", why=f"the code {review.group(1).lower()} {review.group(2)} reviewed "
                                                     f"it ({when_mod.when(look.at, now)})")]
        anchor = read["anchor"]
        deictic = _DEICTIC.search(text)
        if anchor:
            which, words = anchor[0].lower(), anchor[1]
            # "that experiment", "the last change": the noun names a kind of point, not a subject.
            subject = sorted(machine_terms(words) - {"experiment", "restore", "version", "state"})
            candidates = self._landings(project_id, subject, deictic=deictic.group(1).lower() if deictic and not subject
                                        else "")
            if not candidates:
                return {"answer": f"I couldn't find “{words.strip()}” among the changes to this project's code."}
            return [self._point(e, which, why=f"{which} “{_subject_of(e)}”") for e in candidates]
        if read["window"]:
            state = self.code_at(project_id, read["window"].point, now=now)
            if state is None:
                return []
            return [self._point(machine.events.get(state["event_id"]), "after",
                                why=f"the code as of {read['window'].label}")]
        return {"answer": "Say which point: “before the landing change”, “the version that produced this "
                          "screenshot”, or a time like “as it was yesterday”."}

    def _landings(self, project_id: str, subject: list[str], *, deictic: str = "") -> list:
        events = self.machine.events.list(project_id, kinds=_LANDING)
        if deictic:
            wanted = {"experiment": ("experiment.kept", "experiment.set_aside"),
                      "restore": ("restore.performed",)}.get(deictic, _LANDING)
            found = [e for e in events if e.kind in wanted and e.kind != "change.undone"]
            return found[-1:]
        if not subject:
            return []
        scored = []
        for event in events:
            if event.kind in ("change.undone", "restore.undone"):
                continue
            overlap = len(set(subject) & machine_terms(self.machine.events.text_of(event.id)))
            if overlap:
                scored.append((overlap, event))
        if not scored:
            return []
        best = max(score for score, _ in scored)
        # One point per piece of work (a turn's proof and its later keep are the same change).
        chosen: dict[str, object] = {}
        for score, event in scored:
            if score == best:
                chosen[event.refs.get("turn_id") or event.ref_id] = event
        return sorted(chosen.values(), key=lambda e: e.order)

    def _material_point(self, project_id: str, material_id: str, *, now: float) -> list[dict] | dict:
        card = self.machine._material(project_id, material_id, "human:chris", "")
        if card is None:
            return {"answer": "That material is not one you can see in this project."}
        turn_id = (card.get("made_in") or {}).get("turn_id", "")
        if not turn_id:
            return {"answer": f"{card['name']} was not made by LAB work on this folder, so no code version produced "
                              "it."}
        turn = self.app.lab.store.turn(turn_id)
        found = self.machine.events.mentioning(project_id, "turn_id", turn_id)
        if turn.mode == "show" and turn.checkpoint:
            # Show Me changes nothing: the checkpoint taken as it started is the code that produced the capture.
            source = next((e for e in reversed(found) if e.refs.get("checkpoint") == turn.checkpoint), None) or (
                found[-1] if found else None)
            if source is None:
                return []
            return [{"checkpoint": turn.checkpoint, "event_id": source.id, "at": source.at,
                     "label": f"the version that produced {card['name']}", "precision": EXACT}]
        landed = [e for e in found if self.after(e)]
        if not landed:
            return {"answer": f"No checkpoint of the code that produced {card['name']} was kept."}
        return [self._point(landed[-1], "after", why=f"the version that produced {card['name']}")]

    def _point(self, event, which: str, *, why: str) -> dict:
        sha = self.before(event) if which == "before" else self.after(event)
        return {"checkpoint": sha, "event_id": event.id, "at": event.at, "label": why, "precision": event.precision}

    def clarify(self, project_id: str, text: str, points: list[dict], *, now: float) -> dict:
        """More than one point fits: ask, never guess. The question is a Needs You item and a line in the thread."""
        options = [f"{i}. {when_mod.when(p['at'], now)} — {p['label']}" for i, p in enumerate(points[:4], 1)]
        item = self.app.attention.raise_item(
            kind="decision", title="Which point should the code go back to?", needs_user=True,
            detail=f"“{clean(text, 160)}” fits more than one change:\n" + "\n".join(options),
            project_id=project_id, dedupe_key=f"restore-choice:{project_id}",
            payload={"restore_options": points[:4], "options": options, "asked": text[:400]})
        return {"answer": "That fits more than one change. Which one?\n" + "\n".join(options),
                "clarify": {"item_id": item.id, "options": options}}

    def choose(self, item, response: str) -> dict:
        """Chris picked one of the offered points (in Needs You or by saying "the second one")."""
        points = item.payload.get("restore_options") or []
        pick = _pick(response, len(points), item.payload.get("options") or [])
        if pick is None:
            self.app.attention.resolve(item.id, response or "none")
            return {"answer": "Left the code as it is."}
        self.app.attention.resolve(item.id, str(pick))
        return self.plan(item.project_id, points[pick - 1])

    def pending_choice(self, project_id: str):
        for item in self.app.attention.open_items(project_id):
            if item.payload.get("restore_options"):
                return item
        return None

    # ── plan, confirm, undo ──────────────────────────────────────────────────
    def plan(self, project_id: str, point: dict, *, now: float | None = None) -> dict:
        from ..lab import repo
        now = now or time.time()
        folder = self._folder(project_id)
        sha = point.get("checkpoint", "")
        if not sha or not repo.exists(folder, sha):
            return {"answer": f"The checkpoint for {point['label']} is no longer in the repository, so it can't be "
                              "put back."}
        change = repo.plan_restore(folder, sha)
        if not change["files"]:
            return {"answer": f"The code is already exactly as it was {point['label']}. Nothing to put back."}
        lab = self.app.lab
        latest = repo.latest_checkpoint(folder)
        unrecorded = repo.unrecorded(folder, latest)
        touched = {f["path"] for f in change["files"]}
        at_risk = sorted(set(unrecorded) & touched)
        dirty = repo.status(folder)["dirty"]
        proof = [p.get("label") or p.get("command") for p in lab.store.project(project_id).proof]
        plan_id = new_id("restore_plan")
        stored = {"id": plan_id, "project_id": project_id, "target": sha, "tree": change["tree"],
                  "label": point["label"], "event_id": point.get("event_id", ""), "at": point.get("at"),
                  "files": change["files"], "at_risk": at_risk, "made": now}
        self.app.settings.put(f"history:restore:{plan_id}", stored)
        self.app.settings.put(f"history:restore-pending:{project_id}", plan_id)
        restore = {"plan_id": plan_id, "target": {"label": point["label"], "checkpoint": sha[:10],
                                                  "at": point.get("at"), "when": when_mod.when(point["at"], now)
                                                  if point.get("at") else ""},
                   "resolved_from": point.get("event_id", ""), "files": change["files"], "diff": change["diff"][:20000],
                   "uncommitted": dirty[:40], "unrecorded": unrecorded[:40], "at_risk": at_risk,
                   "proof": proof, "running": lab._running(project_id) is not None,
                   "knowledge": KNOWLEDGE_NOTE, "needs_confirmation": True}
        count = len(change["files"])
        lines = [f"Putting the code back to {point['label']} changes {count} file{'s' if count != 1 else ''}: "
                 + ", ".join(f"{f['path']} ({f['action']})" for f in change["files"][:6])
                 + ("…" if count > 6 else "") + "."]
        lines.append("Your current state is checkpointed first, so this can be undone.")
        if at_risk:
            lines.append(f"{len(at_risk)} of those file{'s have' if len(at_risk) != 1 else ' has'} work no checkpoint "
                         f"has seen ({', '.join(at_risk[:4])}); it is kept in that checkpoint, but you'll need to say "
                         "“restore anyway”.")
        lines.append(f"Proof after: {', '.join(proof)}." if proof else "There are no proof commands to run after.")
        lines.append("Brain, Canon, decisions and practices stay as they are.")
        return {"answer": " ".join(lines), "restore": restore}

    def confirm(self, plan_id: str, *, accept_risk: bool = False, author: str = "human:chris") -> dict:
        from ..lab import repo
        plan = self.app.settings.get(f"history:restore:{plan_id}")
        if not plan:
            raise LookupError(plan_id)
        if plan.get("done"):
            raise RestoreRefused("That restore already happened.")
        if time.time() - float(plan.get("made") or 0) > PLAN_TTL:
            raise RestoreRefused("That plan is old; ask again so you can see what would change now.")
        project_id = plan["project_id"]
        if self.app.lab._running(project_id) is not None:
            raise RestoreRefused("Work is running in this project; let it finish or stop it first.")
        folder = self._folder(project_id)
        if repo.current_tree(folder) != plan["tree"]:
            raise RestoreRefused("The folder changed since this plan was made; ask again so you can see what would "
                                 "change now.")
        if plan["at_risk"] and not accept_risk:
            raise RestoreRefused("Some files have work no checkpoint has seen (" + ", ".join(plan["at_risk"][:4])
                                 + "). Say “restore anyway” to go ahead; that work is kept in the checkpoint taken "
                                   "first.")
        result = repo.restore(folder, plan["target"])
        files = [*result["restored"], *result["removed"]]
        event_id = self.machine.events.append(
            project_id=project_id, kind="restore.performed", ref_kind="restore", ref_id=plan_id, weight=history.HEADLINE,
            actor=author, system="lab", summary=f"Code put back to {plan['label']}",
            search=" ".join([plan["label"], *files]),
            refs={"target": plan["target"], "undo_checkpoint": result["undo_checkpoint"], "files": files[:20],
                  "resolved_from": plan.get("event_id"), "where": "folder"})
        self.app.settings.put(f"history:restore:{plan_id}", {**plan, "done": True, "event_id": event_id})
        self.app.settings.put(f"history:restore-pending:{project_id}", "")
        count = len(files)
        self.app.lab._say(project_id, f"Put the code back to {plan['label']}: {count} file{'s' if count != 1 else ''}. "
                                      "Your previous state is checkpointed, so this can be undone. Brain, Canon, "
                                      "decisions and practices are unchanged.")
        proof = self._prove(project_id, event_id, f"After putting the code back to {plan['label']}")
        return {"event": self.machine._view(self.machine.events.get(event_id)), "restored": result["restored"],
                "removed": result["removed"], "proof": proof, "knowledge": KNOWLEDGE_NOTE}

    def undo(self, event_id: str, *, author: str = "human:chris") -> dict:
        from ..lab import repo
        event = self.machine.events.get(event_id)
        if event.kind != "restore.performed":
            raise RestoreRefused("Only a restore can be undone here.")
        if any(e.kind == "restore.undone" for e in self.machine.events.for_ref("restore", event.ref_id)):
            raise RestoreRefused("That restore was already undone.")
        project_id = event.project_id
        if self.app.lab._running(project_id) is not None:
            raise RestoreRefused("Work is running in this project; let it finish or stop it first.")
        folder = self._folder(project_id)
        back_to = event.refs["undo_checkpoint"]
        result = repo.restore(folder, back_to)
        files = [*result["restored"], *result["removed"]]
        undone = self.machine.events.append(
            project_id=project_id, kind="restore.undone", ref_kind="restore", ref_id=event.ref_id,
            weight=history.HEADLINE, actor=author, system="lab", supersedes=event.id,
            summary=f"Restore undone: the code is as it was before going back to "
                    f"{event.summary.removeprefix('Code put back to ')}",
            search=" ".join([event.summary, *files]),
            refs={"restore_event": event.id, "target": back_to, "undo_checkpoint": result["undo_checkpoint"],
                  "files": files[:20], "where": "folder"})
        self.app.lab._say(project_id, "Undid the restore; the code is back to how it was before it.")
        proof = self._prove(project_id, undone, "After undoing a restore")
        return {"event": self.machine._view(self.machine.events.get(undone)), "restored": result["restored"],
                "removed": result["removed"], "proof": proof}

    def _prove(self, project_id: str, event_id: str, title: str) -> dict:
        """The project's own proof, run by code after a restore, recorded as evidence of that restore."""
        from ..evidence import PROOF
        from ..lab import repo
        lab = self.app.lab
        commands = list(lab.store.project(project_id).proof)
        if not commands:
            return {"passed": None, "note": "This project has no proof commands; nothing was proven."}
        outcome: dict = {"passed": None, "running": True}

        def run() -> None:
            folder = self._folder(project_id)
            results = [repo.run_proof(folder, repo.ProofCommand.from_dict(p)) for p in commands]
            passed = all(r.passed for r in results)
            verdict = ("Proven: " if passed else "Not proven: ") + ", ".join(
                f"{r.label} {'passed' if r.passed else 'failed'}" for r in results)
            self.app.evidence.record(project_id=project_id, system="lab", kind=PROOF, title=title, verdict=verdict,
                                     passed=passed, source=event_id)
            outcome.update(passed=passed, running=False, verdict=verdict,
                           results=[{"label": r.label, "passed": r.passed} for r in results])
            if not passed:
                lab._say(project_id, f"Proof did not pass after the restore: {verdict}. It can be undone.")

        lab._background(run)
        return outcome

    def _folder(self, project_id: str, *, required: bool = True) -> Path | None:
        lab = getattr(self.app, "lab", None)
        if lab is None or not lab.store.is_lab(project_id):
            if required:
                raise RestoreRefused("This project has no code folder in LAB.")
            return None
        return Path(lab.store.project(project_id).folder)


def _subject_of(event) -> str:
    """What an event was about, without its verb ("Proven: Soften the landing" → "Soften the landing")."""
    head, sep, rest = event.summary.partition(": ")
    return rest if sep and len(head.split()) <= 4 else event.summary


def machine_terms(text: str) -> set[str]:
    from .service import _SCAFFOLD, terms
    return terms(text) - _SCAFFOLD


def _pick(response: str, count: int, options: list[str]) -> int | None:
    text = (response or "").strip().lower()
    if not text or re.match(r"^(?:none|neither|cancel|never ?mind|no)\b", text):
        return None
    m = re.search(r"\b(\d)\b", text)
    if m and 1 <= int(m.group(1)) <= count:
        return int(m.group(1))
    for word, number in _ORDINALS.items():
        if re.search(rf"\b{word}\b", text) and number <= count:
            return number
    if re.search(r"\b(?:last|latest|most recent)\b", text):
        return count
    for index, option in enumerate(options, 1):
        if text and text in option.lower():
            return index
    return None
