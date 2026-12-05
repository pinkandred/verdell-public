"""The Lantern Moth proof.

    Project "Lantern Moth"
      Iris (concept artist, route A, may write the workspace)  → SVG concept + design note
      Verdell captures artifacts + provenance
      Verdell hands off to Milo (reviewer/refiner, route B, read-only workspace)
      Milo inspects, critiques, derives a revision               → lineage Iris → Milo
      a human steers / interrupts / resumes Milo (possibly on another route)
      a human (or Verdell policy) makes the review decision

Simulation models stand in for real models. They behave like a cooperative model would, and they
only know what the request shows them: if Verdell's context did not carry an identity, a handoff,
or a steer, the scripted reply visibly says so.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from ..app import VerdellApp
from ..artifacts.models import ArtifactContract
from ..collective import Capability, IdentityKind, ToolPolicy
from ..executions import Author, DirectionKind, DirectionStatus, ExecutionState
from ..orchestration import ExecutionOutcome
from ..projects import AestheticDirection
from ..review import Decision
from .simulation import ScriptedProvider, message_text, text, tool_call

SYSTEM_AUTHOR = Author("system", "verdell-proof")
PALETTE = ("#1b1f3b", "#2e3160", "#e8e2d0", "#f2c14e")

CONTRACT = ArtifactContract(
    purpose="Character concept that production can trace into a 64px sprite",
    requirements=("one SVG with a viewBox", "a group with id 'silhouette' that reads at 64px",
                  "wings drawn as a group with id 'wings'", "project palette only", "under 20 KB"),
    checks=("svg.well_formed", "svg.viewbox", "svg.element:silhouette", "svg.element:wings",
            "svg.palette_subset", "svg.max_bytes:20000"),
    media_type="image/svg+xml",
)

SIM_ROUTES = {  # label -> (model id, env prefix)
    "sim-route-a": ("sim-iris-a1", "VERDELL_SIM_ROUTE_A"),
    "sim-route-b": ("sim-milo-b1", "VERDELL_SIM_ROUTE_B"),
    "sim-route-b2": ("sim-milo-b2", "VERDELL_SIM_ROUTE_B2"),
}

STATE_FILE = "lantern_moth.json"


# ── seeding ──────────────────────────────────────────────────────────────────

def seed(app: VerdellApp) -> dict:
    state_path = app.data_dir / STATE_FILE
    if state_path.exists():
        return json.loads(state_path.read_text())
    routes = {label: app.routes.create(label=label, provider="custom", model=model,
                                       base_url_env=f"{prefix}_URL", credential_env=f"{prefix}_KEY").id
              for label, (model, prefix) in SIM_ROUTES.items()}
    return _seed_collective(app, state_path, routes, iris_default=routes["sim-route-a"],
                            milo_default=routes["sim-route-b"])


# ── live (named-provider) routes ─────────────────────────────────────────────

LIVE_STATE_KIND = "live"
_LIVE_DEFAULTS = {
    "iris": {"label": "live-route-a", "provider": "deepseek", "model": "deepseek-flash",
             "credential_env": "DEEPSEEK_API_KEY", "prefix": "VERDELL_LIVE_IRIS"},
    "milo": {"label": "live-route-b", "provider": "deepseek", "model": "deepseek-flash",
             "credential_env": "DEEPSEEK_API_KEY", "prefix": "VERDELL_LIVE_MILO"},
}


def load_live_credentials(environ=None) -> list[str]:
    """Load credential *names* from a secrets file into the environment. Never logs values.

    Default file: ``$VERDELL_SECRETS_FILE`` or ``~/.config/verdell/secrets.env``. Existing
    environment values win. Returns the names that were newly set.
    """
    env = environ if environ is not None else os.environ
    path = Path(env.get("VERDELL_SECRETS_FILE", Path.home() / ".config/verdell/secrets.env"))
    if not path.is_file():
        return []
    loaded = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("'").strip('"')
        if not name or name in env:
            continue
        env[name] = value
        loaded.append(name)
    return loaded


def live_route_spec(member: str, environ=None) -> dict:
    env = environ if environ is not None else os.environ
    defaults = _LIVE_DEFAULTS[member]
    prefix = defaults["prefix"]
    spec = {
        "label": env.get(f"{prefix}_LABEL", defaults["label"]),
        "provider": env.get(f"{prefix}_PROVIDER", defaults["provider"]),
        "model": env.get(f"{prefix}_MODEL", defaults["model"]),
        "api_mode": env.get(f"{prefix}_API_MODE", "chat_completions"),
        "credential_env": env.get(f"{prefix}_CREDENTIAL_ENV", defaults["credential_env"]),
        "base_url_env": env.get(f"{prefix}_BASE_URL_ENV", ""),
    }
    return spec


def seed_live(app: VerdellApp) -> dict:
    """Same Lantern Moth members and project as :func:`seed`, voiced by named-provider routes."""
    state_path = app.data_dir / STATE_FILE
    if state_path.exists():
        return json.loads(state_path.read_text())
    iris_spec, milo_spec = live_route_spec("iris"), live_route_spec("milo")
    iris_route = app.routes.create(**iris_spec)
    milo_route = app.routes.create(**milo_spec)
    routes = {iris_spec["label"]: iris_route.id, milo_spec["label"]: milo_route.id}
    return _seed_collective(app, state_path, routes, iris_default=iris_route.id, milo_default=milo_route.id,
                            extra={"kind": LIVE_STATE_KIND, "iris_route": iris_spec["label"],
                                   "milo_route": milo_spec["label"]})


def _seed_collective(app, state_path: Path, routes: dict, *, iris_default: str, milo_default: str,
                     extra: dict | None = None) -> dict:
    iris = app.members.create(
        name="Iris", role="concept artist", default_route_id=iris_default,
        identity={IdentityKind.PHILOSOPHY: "Shape before detail; a creature is a silhouette first.",
                  IdentityKind.TEMPERAMENT: "Quick and exploratory; commits to a bold first pass.",
                  IdentityKind.AESTHETIC: "Ink-night palettes, one warm light, asymmetry that feels grown rather than drawn.",
                  IdentityKind.VOICE: "Brief and visual.",
                  IdentityKind.DIRECTIVES: "Draw concepts as clean SVG. Register work as artifacts. Never judge your own work."},
        tool_policy=ToolPolicy("iris-concept", frozenset({Capability.WORKSPACE_READ, Capability.WORKSPACE_WRITE,
                                                          Capability.ARTIFACT_READ, Capability.ARTIFACT_SUBMIT})))
    milo = app.members.create(
        name="Milo", role="reviewer and refiner", default_route_id=milo_default,
        identity={IdentityKind.PHILOSOPHY: "Work is finished when the next stage can use it.",
                  IdentityKind.TEMPERAMENT: "Patient and exacting; generous with reasons.",
                  IdentityKind.AESTHETIC: "Keeps the concept's intent; fixes what breaks production.",
                  IdentityKind.VOICE: "Specific and numbered.",
                  IdentityKind.DIRECTIVES: "Inspect against the contract before critiquing. Derive revisions; never overwrite another member's work."},
        tool_policy=ToolPolicy("milo-review", frozenset({Capability.WORKSPACE_READ, Capability.ARTIFACT_READ,
                                                         Capability.ARTIFACT_INSPECT, Capability.ARTIFACT_SUBMIT})))
    project = app.projects.create(
        title="Lantern Moth",
        brief="A small nocturnal moth that carries a lantern through a flooded library. Hero character for a short vignette.",
        direction=AestheticDirection(
            statement="Controlled strangeness: ink-night blues with one warm light source; readable silhouettes; "
                      "anatomy slightly wrong but alive.",
            palette=PALETTE, avoid=("pure white highlights", "gradients")))
    iris_objective = app.projects.add_objective(
        project_id=project.id, title="Lantern Moth character concept",
        description="Draw the Lantern Moth as an SVG in the project workspace (lantern_moth_concept.svg), then register "
                    "it and a short design note as Verdell artifacts.",
        assigned_member_id=iris.id, contract=CONTRACT)
    milo_objective = app.projects.add_objective(
        project_id=project.id, title="Lantern Moth concept review and refinement",
        description="Inspect the concept you were handed against its contract and the project direction, critique it, "
                    "and register a derived revision that fixes what fails.",
        assigned_member_id=milo.id, contract=CONTRACT)
    state = {"project_id": project.id, "iris_id": iris.id, "milo_id": milo.id, "routes": routes,
             "iris_objective_id": iris_objective.id, "milo_objective_id": milo_objective.id, **(extra or {})}
    state_path.write_text(json.dumps(state, indent=2))
    return state


# ── simulation models ────────────────────────────────────────────────────────

@dataclass
class SimulationControls:
    #: Seconds Milo's first reply waits for a human steer to be applied (0 = do not wait).
    steer_window: float = 0.0
    #: When set, Milo streams a slow critique after inspecting instead of revising immediately, leaving room to interrupt.
    hold_for_interrupt: bool = False
    critique_word_delay: float = 0.25


def _svg(*, asymmetric: bool, antenna_color: str) -> str:
    right_wing = ("M128 118 C 196 48, 244 96, 222 160 C 204 204, 150 178, 128 142 Z" if asymmetric
                  else "M128 120 C 186 60, 236 90, 216 150 C 196 190, 146 170, 128 140 Z")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">\n'
        '  <rect width="256" height="256" fill="#1b1f3b"/>\n'
        '  <g id="silhouette">\n'
        '    <g id="wings">\n'
        '      <path d="M128 120 C 70 60, 20 90, 40 150 C 60 190, 110 170, 128 140 Z" fill="#e8e2d0"/>\n'
        f'      <path d="{right_wing}" fill="#e8e2d0"/>\n'
        '    </g>\n'
        '    <ellipse id="body" cx="128" cy="140" rx="12" ry="46" fill="#2e3160"/>\n'
        f'    <path id="antennae" d="M124 96 L 104 64 M132 96 L 152 64" stroke="{antenna_color}" stroke-width="3"/>\n'
        '    <circle id="lantern" cx="128" cy="196" r="14" fill="#f2c14e"/>\n'
        '  </g>\n'
        '</svg>\n')


def _system(request: dict) -> str:
    return "\n".join(message_text(m) for m in request.get("messages", []) if m.get("role") == "system")


def _is_steer(message: dict) -> bool:
    # Hermes wraps mid-turn steers in an OUT-OF-BAND marker; the Verdell prefix sits inside it.
    # Resume messages use a different prefix ("[Verdell resume direction from") and must not match.
    return message.get("role") == "user" and "[Verdell direction from" in message_text(message)


def _anchor(messages: list[dict]) -> int:
    return max(i for i, m in enumerate(messages) if m.get("role") == "user" and not _is_steer(m))


def _tool_results(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m.get("role") == "tool":
            try:
                out.append(json.loads(message_text(m)))
            except ValueError:
                out.append({"raw": message_text(m)})
    return out


def _called_tool(messages: list[dict], name: str) -> bool:
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = call.get("function", call)
            if isinstance(function, str):
                try:
                    function = json.loads(function)
                except ValueError:
                    function = {}
            if (function.get("name") if isinstance(function, dict) else None) == name or call.get("name") == name:
                return True
    return False


def iris_model(request: dict) -> dict:
    messages = request.get("messages", [])
    if not request.get("tools"):
        return text("Lantern Moth")
    if "You are Iris" not in _system(request):
        return text("IDENTITY MISSING: no Iris identity in context")
    results = _tool_results(messages[_anchor(messages) + 1:])
    if len(results) == 0:
        return tool_call("write_file", {"path": "lantern_moth_concept.svg",
                                        "content": _svg(asymmetric=False, antenna_color="#ffffff")}, "iris_write_1")
    if len(results) == 1:
        return tool_call("verdell_artifact_submit", {"kind": "svg_concept", "title": "Lantern Moth — concept v1",
                                                     "path": "lantern_moth_concept.svg"}, "iris_submit_concept")
    if len(results) == 2:
        concept_id = results[1].get("artifact_id", "")
        note = ("# Lantern Moth — design note\n\nSilhouette first: broad paired wings around a thin body, the lantern "
                "hung low so the warm light reads as the creature's heart. Antennae catch the light.")
        return tool_call("verdell_artifact_submit", {"kind": "design_note", "title": "Lantern Moth — design note",
                                                     "content": note, "companion_of": concept_id}, "iris_submit_note")
    return text("Concept and design note registered for review.")


def milo_model_factory(app: VerdellApp, controls: SimulationControls):
    def await_steer() -> None:
        deadline = time.monotonic() + controls.steer_window
        while time.monotonic() < deadline:
            milo = app.members.by_name("Milo")
            for record in app.executions.list_project(seed(app)["project_id"], ExecutionState.RUNNING):
                if record.member_id == milo.id and any(
                        d.status in (DirectionStatus.APPLIED, DirectionStatus.DELIVERED)
                        for d in app.executions.directions(record.id, kind=DirectionKind.STEER)):
                    return
            time.sleep(0.1)

    def milo_model(request: dict) -> dict:
        messages = request.get("messages", [])
        if not request.get("tools"):
            return text("Lantern Moth review")
        if "You are Milo" not in _system(request):
            return text("IDENTITY MISSING: no Milo identity in context")
        first_user = next(message_text(m) for m in messages if m.get("role") == "user")
        match = re.search(r"\b(art_[0-9a-f]{16}) is a svg_concept", first_user)
        if not match:
            return text("HANDOFF MISSING: no concept artifact in context")
        concept_id = match.group(1)
        # Hermes may wrap a mid-turn steer in an OUT-OF-BAND marker, and a resume that follows a
        # persisted steer user-row may be merged or sit after that row. Detect Verdell prefixes
        # by infix across the whole request, not by startswith on the latest user message.
        resumed = any("[Verdell resume direction from" in message_text(m) for m in messages)
        anchor = _anchor(messages)
        results = _tool_results(messages[anchor + 1:])
        directions = [message_text(m) for m in messages if _is_steer(m)]
        directions.extend(message_text(m) for m in messages
                          if m.get("role") == "user" and "[Verdell resume direction from" in message_text(m))
        asymmetric = any("asymmetr" in d.lower() for d in directions)

        inspection = next((r for r in _tool_results(messages) if "deterministic_checks" in r), {})
        failed = [r["check"] for r in inspection.get("deterministic_checks", {}).get("results", []) if not r["passed"]]
        critique = ("1. Contract checks failing: " + (", ".join(failed) or "none") + ". "
                    "2. Antennae use pure white, which the direction forbids; recolored to the warm light. "
                    + ("3. Per direction, the right wing is redrawn larger so the pair reads as grown, not mirrored."
                       if asymmetric else "3. Wing pair kept symmetric."))
        revision = tool_call("verdell_artifact_submit", {
            "kind": "svg_concept", "title": "Lantern Moth — concept v2 (Milo revision)",
            "content": _svg(asymmetric=asymmetric, antenna_color="#f2c14e"), "derived_from": concept_id,
            "critique": critique}, "milo_submit_revision")

        if not resumed and len(results) == 0:
            if controls.steer_window:
                await_steer()
            return tool_call("verdell_artifact_inspect", {"artifact_id": concept_id}, "milo_inspect_1")
        if not resumed and len(results) == 1:
            if controls.hold_for_interrupt:
                long_critique = ("Working critique. " + critique + " ") * 6
                return text(long_critique, stream_delay=controls.critique_word_delay)
            return revision
        if resumed and not _called_tool(messages, "verdell_artifact_submit"):
            return revision
        return text("Revision registered for review.")

    return milo_model


def start_simulation(app: VerdellApp, controls: SimulationControls | None = None) -> dict[str, ScriptedProvider]:
    controls = controls or SimulationControls()
    milo = milo_model_factory(app, controls)
    models = {"sim-route-a": iris_model, "sim-route-b": milo, "sim-route-b2": milo}
    providers = {}
    for label, (model_id, prefix) in SIM_ROUTES.items():
        providers[label] = ScriptedProvider(model_id, models[label])
        os.environ[f"{prefix}_URL"] = providers[label].base_url
        os.environ[f"{prefix}_KEY"] = f"sim-key-{label}"
    return providers


# ── proof steps ──────────────────────────────────────────────────────────────

def run_iris(app: VerdellApp, timeout: float = 120, *, max_iterations: int | None = None) -> dict:
    state = seed(app)
    running = app.runner.start(member_id=state["iris_id"], objective_id=state["iris_objective_id"],
                               max_iterations=max_iterations)
    outcome = _wait_or_timeout(running, timeout)
    artifacts = [a for a in app.ledger.list_project(state["project_id"]) if a.execution_id == outcome.execution_id]
    return {"execution_id": outcome.execution_id, "state": outcome.state.value, "final_text": outcome.final_text,
            "error": outcome.error, "artifact_ids": [a.id for a in artifacts],
            "usage": outcome.usage or {}}


def _wait_or_timeout(running, timeout: float):
    outcome = running.wait(timeout)
    if outcome is not None:
        return outcome
    running.interrupt("execution exceeded Verdell wait timeout", SYSTEM_AUTHOR)
    outcome = running.wait(30)
    if outcome is not None:
        return outcome
    return ExecutionOutcome(running.execution_id, ExecutionState.FAILED, running.segment_seq, "",
                            "timed out waiting for the runtime", {})


def hand_off_to_milo(app: VerdellApp, iris_execution_id: str) -> str:
    state = seed(app)
    concept = next(a for a in app.ledger.list_project(state["project_id"])
                   if a.execution_id == iris_execution_id and a.kind == "svg_concept")
    handoff = app.handoffs.create(from_execution_id=iris_execution_id, to_member_id=state["milo_id"],
                                  objective_id=state["milo_objective_id"], artifact_ids=(concept.id,),
                                  constraints=("derive a revision; do not modify the original",),
                                  created_by=SYSTEM_AUTHOR)
    return handoff.id


def start_milo(app: VerdellApp, handoff_id: str, *, max_iterations: int | None = None):
    state = seed(app)
    return app.runner.start(member_id=state["milo_id"], objective_id=state["milo_objective_id"],
                            handoff_id=handoff_id, max_iterations=max_iterations)


def latest_execution(app: VerdellApp, member_name: str, states: tuple[ExecutionState, ...] = ()) :
    state = seed(app)
    member = app.members.by_name(member_name)
    records = [r for r in app.executions.list_project(state["project_id"]) if r.member_id == member.id
               and (not states or r.state in states)]
    return records[-1] if records else None


def status(app: VerdellApp) -> dict:
    state = seed(app)
    out = {"project_id": state["project_id"], "executions": [], "artifacts": []}
    for record in app.executions.list_project(state["project_id"]):
        member = app.members.get(record.member_id)
        out["executions"].append({
            "id": record.id, "member": member.name, "state": record.state.value,
            "hermes_session_id": record.hermes_session_id, "handoff_id": record.handoff_id,
            "segments": [{"seq": s["seq"], "model": s["route"]["model"], "route": s["route"]["label"],
                          "end_reason": s["end_reason"]} for s in app.executions.segments(record.id)],
            "directions": [{"kind": d.kind.value, "plane": d.plane, "author": str(d.author), "text": d.text,
                            "status": d.status.value, "segment": d.segment_seq, "evidence": d.evidence}
                           for d in app.executions.directions(record.id)],
        })
    for artifact in app.ledger.list_project(state["project_id"]):
        out["artifacts"].append({"id": artifact.id, "kind": artifact.kind, "title": artifact.title,
                                 "status": artifact.status.value,
                                 "by": app.members.get(artifact.created_by_member_id).name,
                                 "relations": [(r["from_artifact_id"], r["kind"], r["to_artifact_id"])
                                               for r in app.ledger.relations(artifact.id)
                                               if r["from_artifact_id"] == artifact.id]})
    return out
