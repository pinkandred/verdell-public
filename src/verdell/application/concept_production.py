"""How Concept Phase chooses a real medium and an existing capability.

Concept Phase decides *what* needs to be manifested. This module inventories the cheapest
appropriate existing producer (a runtime image backend such as Codex, a Godot craft, native
writing) and selects one. It is not a second scheduler and not a new specialist.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..crafts.godot_gameplay import ID as GODOT_CRAFT, is_gameplay_work
from ..identity import VERDELL_ID

VISUAL, WRITING, GAMEPLAY, AUDIO, UI = "visual", "writing", "gameplay", "audio", "ui"

NATIVE_TEXT = "native.text"
FALLBACK_SVG = "fallback.svg"
GODOT_PROTOTYPE = "craft.godot_2d_gameplay_engineer"
RUNTIME_IMAGE_PREFIX = "runtime.image."

_RASTER = ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif")
_VISUAL_MEDIA = {"visual", "image", "film", "brand", "identity", "art"}
_WRITING_MEDIA = {"writing", "text", "narrative", "prose", "fiction", "screenplay"}
_AUDIO_MEDIA = {"audio", "music", "sound"}
_UI_MEDIA = {"ui", "interface", "product"}
_GAME_MEDIA = {"game", "gameplay"}

_RUNTIME_COST = {
    "openai-codex": 8,
    "codex": 8,
    "openai": 10,
    "krea": 12,
    "fal": 14,
    "xai": 15,
}


@dataclass(frozen=True, slots=True)
class ConceptCapability:
    """One way Concept Phase can make an artifact, discovered from existing systems."""

    id: str
    need: str
    form: str
    label: str
    fidelity: str
    cost: int
    available: bool
    producer: str
    unavailable_reason: str = ""
    supports_edit: bool = False
    backend: str = ""
    craft: str = ""

    def summary(self) -> dict:
        return {
            "id": self.id, "need": self.need, "form": self.form, "label": self.label,
            "fidelity": self.fidelity, "cost": self.cost, "available": self.available,
            "producer": self.producer, "unavailable_reason": self.unavailable_reason,
            "supports_edit": self.supports_edit, "backend": self.backend, "craft": self.craft,
        }


@dataclass(frozen=True, slots=True)
class ConceptChoice:
    capability: ConceptCapability
    fidelity_drop: bool = False
    preferred_id: str = ""
    note: str = ""
    edit: bool = False
    reference_ids: tuple[str, ...] = ()


def inventory(app, project_id: str = "") -> list[ConceptCapability]:
    """What can make a Concept Artifact here, now. Never starts production machinery."""
    out = [
        ConceptCapability(
            NATIVE_TEXT, WRITING, "text", "native writing", "native", 1, True, "text"),
        ConceptCapability(
            FALLBACK_SVG, VISUAL, "svg", "SVG study (last-resort visual sketch)", "low", 90, True,
            "svg"),
    ]
    out.extend(_runtime_images(app))
    godot = _godot_prototype(app, project_id)
    if godot is not None:
        out.append(godot)
    return out


def need_of(item: dict) -> str:
    """Which creative uncertainty this planned artifact is for. Not a project-type table."""
    medium = str(item.get("medium") or "").strip().lower()
    experience = str(item.get("experience") or "").strip().lower()
    kind = str(item.get("kind") or "").strip().lower()
    purpose = str(item.get("purpose") or item.get("uncertainty") or "").strip().lower()
    blob = " ".join((kind, purpose, medium, experience, str(item.get("title") or "")))
    if medium in _WRITING_MEDIA or experience == "read":
        return WRITING
    if medium in _AUDIO_MEDIA or experience == "hear":
        return AUDIO
    if medium in _UI_MEDIA:
        return UI
    if medium in _GAME_MEDIA or "gameplay" in kind or is_gameplay_work(blob):
        if experience == "play" or _interaction_uncertainty(blob):
            return GAMEPLAY
        return VISUAL
    if medium in _VISUAL_MEDIA or experience == "see":
        return VISUAL
    if str(item.get("form") or "").strip().lower() == "svg":
        return VISUAL
    if str(item.get("form") or "").strip().lower() == "text":
        return WRITING
    return WRITING


def select_capability(item: dict, capabilities: list[ConceptCapability], *, selected=(),
                      reason: str = "", exclude: tuple[str, ...] = ()) -> ConceptChoice:
    """Cheapest appropriate available capability for this planned artifact.
    """
    need = need_of(item)
    blocked = set(exclude)
    usable = [c for c in capabilities if c.id not in blocked]
    prior_ids = tuple(c.artifact_id for c in selected if getattr(c, "artifact_id", ""))
    want_edit = reason in {"reroll", "vary", "combine"} and bool(prior_ids)
    if need == WRITING:
        chosen = _first(usable, NATIVE_TEXT) or _cheapest(usable, form="text")
        if chosen is None:
            raise LookupError("native writing is not available for a writing concept")
        return ConceptChoice(chosen, reference_ids=prior_ids)
    if need == AUDIO:
        native = _best(usable, need=AUDIO, min_fidelity=("native", "high"))
        if native is not None:
            return ConceptChoice(native)
        text = _first(usable, NATIVE_TEXT)
        if text is None:
            raise LookupError("no way to concept audio")
        return ConceptChoice(
            text, fidelity_drop=True, preferred_id="audio.sketch",
            note="No real audio production path is available; this written sketch is not an audio artifact.")
    if need == GAMEPLAY:
        proto = _first(usable, GODOT_PROTOTYPE)
        if proto is not None and proto.available:
            return ConceptChoice(proto)
        visual = _best_visual(usable, want_edit=want_edit)
        if visual is not None:
            drop = proto is not None and not proto.available
            note = ""
            if drop:
                note = (f"{proto.label} is unavailable ({proto.unavailable_reason or 'not ready'}). "
                        "A visual mockup is not a playable proof.")
            elif proto is None:
                note = "No prototype-capable craft is assigned; a visual mockup is not a playable proof."
            return ConceptChoice(
                visual.capability, fidelity_drop=True, preferred_id=GODOT_PROTOTYPE,
                note=note or visual.note, edit=visual.edit, reference_ids=prior_ids)
        text = _first(usable, NATIVE_TEXT)
        if text is None:
            raise LookupError("no way to concept gameplay")
        return ConceptChoice(
            text, fidelity_drop=True, preferred_id=GODOT_PROTOTYPE,
            note="No prototype-capable path is available; prose is not a playable proof.")
    # visual / ui
    visual = _best_visual(usable, want_edit=want_edit)
    if visual is None:
        text = _first(usable, NATIVE_TEXT)
        if text is None:
            raise LookupError("no way to concept a visual")
        return ConceptChoice(
            text, fidelity_drop=True, preferred_id=RUNTIME_IMAGE_PREFIX.rstrip("."),
            note="No visual production path is available.")
    if visual.capability.id == FALLBACK_SVG:
        preferred = _preferred_image(capabilities)
        drop = preferred is not None and preferred.id != visual.capability.id
        note = visual.note
        if drop and not preferred.available:
            note = (f"A real image ({preferred.label}) is the right medium, but it is unavailable"
                    f"{': ' + preferred.unavailable_reason if preferred.unavailable_reason else ''}. "
                    "This SVG study is not equivalent to generated concept art.")
        elif drop:
            note = ("A real image was the right medium and could not be used. "
                    "This SVG study is not equivalent to generated concept art.")
        return ConceptChoice(
            visual.capability, fidelity_drop=drop, preferred_id=(preferred.id if preferred else ""),
            note=note, reference_ids=prior_ids)
    return replace(visual, reference_ids=prior_ids)


def image_prompt(project, proposal, item: dict, *, retain: str = "", direction: str = "",
                 selected=()) -> str:
    """A concrete generation/edit prompt. The craft is not a new specialist; this is the brief."""
    parts = [
        "Exploratory concept art: one clear study, not a finished production still and not a sheet of variants.",
        f"Subject: {item.get('title') or 'concept'}.",
        f"What it must reveal: {item.get('purpose') or 'whether this direction holds'}.",
    ]
    if proposal is not None:
        if getattr(proposal, "direction", ""):
            parts.append("Approved direction: " + proposal.direction)
        if getattr(proposal, "summary", ""):
            parts.append("Proposal: " + proposal.summary)
        creative = getattr(proposal, "creative", None) or {}
        if creative.get("proposition"):
            parts.append("Proposition: " + creative["proposition"])
    if project is not None:
        parts.append(f"Project: {project.title}. {project.brief}".strip())
        statement = getattr(getattr(project, "direction", None), "statement", "") or ""
        if statement:
            parts.append("Aesthetic: " + statement)
        palette = getattr(getattr(project, "direction", None), "palette", ()) or ()
        if palette:
            parts.append("Palette: " + ", ".join(palette))
    if retain:
        parts.append("Keep: " + retain)
    if direction:
        parts.append("Change: " + direction)
    if selected:
        parts.append("Carry forward from: " + "; ".join(
            f"{c.title}" + (f" ({c.purpose})" if getattr(c, "purpose", "") else "") for c in selected))
    parts.append("No watermark, no caption, no collage, no UI chrome unless the concept is an interface.")
    return "\n".join(parts)


def is_raster(media_type: str) -> bool:
    return (media_type or "").split(";")[0].strip().lower() in _RASTER


def offers_for_prompt(capabilities: list[ConceptCapability]) -> str:
    """What the planner may know: kinds of making, never provider names."""
    available = [c for c in capabilities if c.available]
    lines = []
    if any(c.producer == "image" and c.fidelity in {"native", "high"} for c in available):
        lines.append("- real generated or edited images (preferred for visual studies)")
    if any(c.id == GODOT_PROTOTYPE for c in available):
        lines.append("- a tiny playable prototype (only when interaction itself is the uncertainty)")
    lines.append("- native writing (outlines, passages, treatments)")
    if any(c.id == FALLBACK_SVG for c in available):
        lines.append("- an SVG sketch only as a last-resort visual, never equivalent to a real image")
    return "Available ways to make Concept Artifacts (Verdell chooses how; do not name tools):\n" + "\n".join(lines)


def _runtime_images(app) -> list[ConceptCapability]:
    rows = []
    try:
        backends = app.backend.image_backends()
    except Exception:
        return rows
    for backend in backends or ():
        ident = str(backend.get("id") or "").strip()
        if not ident:
            continue
        available = bool(backend.get("available"))
        reason = str(backend.get("unavailable_reason") or "")
        if not available and not reason:
            reason = "image backend is not authenticated or not configured"
        rows.append(ConceptCapability(
            id=RUNTIME_IMAGE_PREFIX + ident,
            need=VISUAL, form="image",
            label=str(backend.get("label") or ident) + " image generation",
            fidelity="high", cost=_RUNTIME_COST.get(ident, 16),
            available=available, producer="image", unavailable_reason=reason,
            supports_edit=bool(backend.get("supports_edit")),
            backend=ident))
    return rows


def _godot_prototype(app, project_id: str) -> ConceptCapability | None:
    crafts = getattr(app, "crafts", None)
    if crafts is None:
        return None
    members = crafts.members(GODOT_CRAFT, project_id or "")
    if not members:
        return ConceptCapability(
            GODOT_PROTOTYPE, GAMEPLAY, "prototype", "Godot 2D Gameplay Engineer prototype",
            "high", 30, False, "prototype",
            unavailable_reason="no Collective member is backed by the Godot 2D Gameplay Engineer",
            craft=GODOT_CRAFT)
    return ConceptCapability(
        GODOT_PROTOTYPE, GAMEPLAY, "prototype", "Godot 2D Gameplay Engineer prototype",
        "high", 30, True, "prototype", craft=GODOT_CRAFT, backend=members[0])


def _interaction_uncertainty(blob: str) -> bool:
    return any(token in blob for token in (
        "interact", "feel of", "feels", "playable", "prototype", "mechanic", "jump", "movement",
        "controller", "collision", "platform"))


def _first(capabilities: list[ConceptCapability], cap_id: str) -> ConceptCapability | None:
    return next((c for c in capabilities if c.id == cap_id and c.available), None)


def _cheapest(capabilities: list[ConceptCapability], *, form: str = "") -> ConceptCapability | None:
    pool = [c for c in capabilities if c.available and (not form or c.form == form)]
    return min(pool, key=lambda c: (c.cost, c.id)) if pool else None


def _best(capabilities: list[ConceptCapability], *, need: str,
          min_fidelity: tuple[str, ...] = ()) -> ConceptCapability | None:
    pool = [c for c in capabilities if c.available and c.need == need]
    if min_fidelity:
        pool = [c for c in pool if c.fidelity in min_fidelity]
    return min(pool, key=lambda c: (c.cost, c.id)) if pool else None


def _preferred_image(capabilities: list[ConceptCapability]) -> ConceptCapability | None:
    pool = [c for c in capabilities if c.form == "image" and c.fidelity in {"native", "high"}]
    if not pool:
        return None
    available = [c for c in pool if c.available]
    return min(available or pool, key=lambda c: (not c.available, c.cost, c.id))


def _best_visual(capabilities: list[ConceptCapability], *, want_edit: bool) -> ConceptChoice | None:
    images = [c for c in capabilities if c.available and c.form == "image" and c.fidelity in {"native", "high"}]
    if want_edit:
        editable = [c for c in images if c.supports_edit]
        if editable:
            chosen = min(editable, key=lambda c: (c.cost, c.id))
            return ConceptChoice(chosen, edit=True)
    if images:
        chosen = min(images, key=lambda c: (c.cost, c.id))
        return ConceptChoice(chosen, edit=want_edit and chosen.supports_edit)
    svg = _first(capabilities, FALLBACK_SVG)
    if svg is None:
        return None
    return ConceptChoice(svg)


def producer_member(app, capability: ConceptCapability, *, owner: str = "") -> str:
    """Who the artifact is attributed to. Concept Phase stays the orchestrator."""
    if capability.backend and capability.producer == "prototype":
        return capability.backend
    if owner:
        try:
            for member in app.members.list():
                if member.name == owner:
                    return member.id
        except Exception:
            pass
    return VERDELL_ID
