"""Project genesis: how Verdell turns a creative seed into a direction worth approving.

Recovered from old Verdell's ``echo_core/orchestration/product.py`` (``_read_brief``, ``_probes``, ``_inspect_grid``,
``_visual_artifact``, ``_synthesize``, ``redirect_references``, ``describe_constellation``, the Aesthetic/Swatch
models and the proposal/casting prompts). The judgement is the old judgement; the calls now run as Verdell
executions on the Hermes runtime (``runner.complete_once``), and pictures reach the looking model as real images.

Genesis is retrieval, then judgement, in that order. The model never names a reference: it writes searches, Google
Images answers them, a model that can see looks at the numbered grid, and only a numbered result that was actually
drawn can become a reference. The Collective and the first move are proposed against the direction the references
suggest, rather than having a mood board bolted onto a finished plan.

What is new here, and why:

* **Seed reading.** A coherent creative seed is enough to start. The front door asks at most one question, and only
  when the answer would change the direction and cannot be inferred; otherwise Verdell makes an informed first
  proposal. (The Hermes migration had lost this and Verdell interviewed Chris before doing anything.)
* **Controlled strangeness.** ``strangeness`` (0 grounded … 3 far) is reference *distance*, not randomness: the search
  plan names the obvious first-page images for the brief and is forbidden from searching them, and at higher levels
  every search must reach into a distant domain with a bridge to the brief Verdell can state.
* **Prime Artifacts.** Synthesis names the few references the direction cannot do without, with why.
* **Open-web research** through Hermes's web tools, when it would sharpen the proposal (a genre's design lessons, a
  movement's history), kept short and cited.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

log = logging.getLogger("verdell.genesis")

#: Retrieval handles are how the machine keeps track. They have no business inside a paragraph about an aesthetic.
_INTERNAL_ID = re.compile(r"\b(?:gimg|art|ref)\s*[:_]\s*[A-Za-z0-9-]{6,}\b")

STRANGENESS_LABELS = ("grounded", "curious", "strange", "far")
DEFAULT_STRANGENESS = 1

#: A finished search's screenshots are kept this long for evidence, then reclaimed. The picks are cut out within the
#: same research run (minutes), and what a screenshot evidenced — query, result number, rectangle — is recorded as
#: text in each reference's provenance. Old Verdell let 110 MB build up with a day's grace.
GRID_TTL_SECONDS = 3_600

#: One marker per kind of judgement, at the top of its prompt, so a scripted simulation provider (and a reader of a
#: transcript) can tell which judgement a request is.
MARKERS = {
    "seed reading": "CREATIVE SEED READING",
    "brief constraints": "BRIEF CONSTRAINTS",
    "web research": "OPEN WEB RESEARCH",
    "search plan": "VISUAL SEARCH PLAN",
    "grid inspection": "GRID INSPECTION",
    "synthesis": "CONSTELLATION SYNTHESIS",
    "proposal": "PROJECT PROPOSAL COMPOSITION",
    "direction": "PROPOSAL DIRECTION",
}

_STUDIO = ("You are Verdell, the creative studio itself: a creative collaborator with taste, not an intake form. "
           "Answer with exactly one JSON object that matches the schema you are given. No prose around it.")


def without_ids(text: str) -> str:
    return re.sub(r"\s{2,}", " ", _INTERNAL_ID.sub("", text or "")).strip()


def _text(value) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _label(text: str) -> str:
    """A short card label from a longer sentence, for when the model omits one."""
    opening = re.split(r"[:.;]", (text or "").strip(), maxsplit=1)[0]
    opening = re.sub(r"^(contributes|provides|offers|supplies)\s+", "", opening, flags=re.I)
    words = opening.split()
    return " ".join(words[:8]) if words else "a reference"


# ── schemas ──────────────────────────────────────────────────────────────────
class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class SeedReading(_Loose):
    """The front door's judgement about what Chris just said."""

    kind: Literal["seed", "chat"] = "chat"
    reason: str = ""
    brief: str = ""
    first_read: str = ""
    question: str = ""
    visual: bool = True
    web_research: str = ""

    @field_validator("reason", "brief", "first_read", "question", "web_research", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class Probe(_Loose):
    """One search Verdell wants to run, and what it hopes to find there."""

    query: str = Field(min_length=1, max_length=200)
    fallback: str = ""
    seeking: str = ""
    role: str = "anchor"
    bridge: str = ""

    @field_validator("fallback", "seeking", "role", "bridge", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class SearchPlan(_Loose):
    creative: bool = False
    reason: str = ""
    obvious: list[str] = Field(default_factory=list, max_length=12)
    probes: list[Probe] = Field(default_factory=list, max_length=12)

    @field_validator("reason", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)

    @field_validator("obvious", mode="before")
    @classmethod
    def strings(cls, value):
        return [str(v) for v in value] if isinstance(value, list) else []


class VisualPick(_Loose):
    """One image the looking model actually saw in a Google Images grid.

    ``index`` is the number Verdell drew on the picture it was shown. It is the whole locator: the rectangle that
    number belongs to is already known, so the chosen picture is cut out of the capture rather than described back.
    A number that was never drawn is not a selection, and is dropped.
    """

    index: int = Field(ge=1, le=200)
    title: str = Field(min_length=1, max_length=200)
    source_label: str = ""
    visual: str = ""
    contribution: str = ""
    grounding: str = ""
    interpretation: str = ""
    hypothesis: str = ""
    role: str = "wildcard"

    @field_validator("source_label", "visual", "contribution", "grounding", "interpretation", "hypothesis", "role",
                     mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class VisualReading(_Loose):
    blocked: bool = False
    picks: list[VisualPick] = Field(default_factory=list, max_length=8)

    @field_validator("picks", mode="before")
    @classmethod
    def valid_picks(cls, value):
        """One malformed pick is dropped; the other pictures Verdell chose still count."""
        if not isinstance(value, list):
            return []
        kept = []
        for item in value:
            try:
                kept.append(item if isinstance(item, VisualPick) else VisualPick.model_validate(item))
            except (ValidationError, TypeError):
                continue
        return kept


class Swatch(_Loose):
    """One proposed project colour: what it is called, what it is, what it is for."""

    name: str = Field(min_length=1, max_length=60)
    hex: str = Field(min_length=1, max_length=9)
    role: str = ""

    @field_validator("role", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)

    @field_validator("hex", mode="before")
    @classmethod
    def normalised_colour(cls, value):
        """``#0af`` and ``1A0B2E`` are colours. "deep purple" is prose, and is refused rather than guessed at."""
        text = str(value or "").strip().lstrip("#").upper()
        if len(text) == 3 and all(c in "0123456789ABCDEF" for c in text):
            text = "".join(c * 2 for c in text)
        if len(text) != 6 or not all(c in "0123456789ABCDEF" for c in text):
            raise ValueError("a swatch needs a hex colour")
        return f"#{text}"


#: Every dimension a direction may speak to, in the order a collaborator reads them. Only the ones that genuinely
#: apply to a project are filled; a text adventure has no camera.
AESTHETIC_DIMENSIONS = (
    ("summary", "Direction"), ("palette", "Palette"), ("shape", "Shape language"), ("silhouette", "Silhouette"),
    ("texture", "Texture and material"), ("composition", "Composition"), ("lighting", "Light"),
    ("motion", "Motion and animation"), ("camera", "Camera"), ("environment", "Environment and spatial logic"),
    ("typography", "Typography"), ("density", "Density and contrast"), ("motifs", "Recurring motifs"),
    ("atmosphere", "Atmosphere"), ("avoid", "Avoid"),
)


class Aesthetic(_Loose):
    """The direction synthesized from the constellation, dimension by dimension."""

    summary: str = ""
    palette: str = ""
    #: The prose palette made concrete. Synthesised from the whole constellation, never taken from one reference.
    swatches: list[Swatch] = Field(default_factory=list, max_length=10)
    shape: str = ""
    silhouette: str = ""
    texture: str = ""
    composition: str = ""
    lighting: str = ""
    motion: str = ""
    camera: str = ""
    environment: str = ""
    typography: str = ""
    density: str = ""
    motifs: str = ""
    atmosphere: str = ""
    avoid: str = ""

    @field_validator(*[key for key, _ in AESTHETIC_DIMENSIONS], mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)

    @field_validator("swatches", mode="before")
    @classmethod
    def only_renderable_colours(cls, value):
        """Drop a swatch whose colour will not render; keep the rest of the direction."""
        if not isinstance(value, list):
            return []
        kept = []
        for item in value:
            try:
                kept.append(item if isinstance(item, Swatch) else Swatch.model_validate(item))
            except (ValidationError, TypeError):
                continue
        return kept

    def rendered(self) -> str:
        lines = [f"{label}: {getattr(self, key)}" for key, label in AESTHETIC_DIMENSIONS if getattr(self, key)]
        if self.swatches:
            colours = "; ".join(f"{s.name} {s.hex}" + (f" — {s.role}" if s.role else "") for s in self.swatches)
            lines.insert(min(2, len(lines)), f"Proposed palette: {colours}")
        return "\n".join(lines)


class Constraint(_Loose):
    """One thing the work must do, or must not do, for Chris's brief to hold."""

    text: str = Field(min_length=1, max_length=400)
    kind: Literal["must", "avoid"] = "must"
    origin: str = "brief"

    @field_validator("origin", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value) or "brief"

    @field_validator("kind", mode="before")
    @classmethod
    def known_kind(cls, value):
        return "avoid" if str(value or "").strip().lower() in {"avoid", "must_not", "must not", "not"} else "must"


class BriefReading(_Loose):
    constraints: list[Constraint] = Field(default_factory=list, max_length=14)


class PrimeChoice(_Loose):
    id: str = ""
    why: str = ""

    @field_validator("id", "why", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class Synthesis(_Loose):
    """What the current references, taken together, propose."""

    relationship: str = ""
    aesthetic: Aesthetic = Aesthetic()
    constraint_conflict: str = ""
    primes: list[PrimeChoice] = Field(default_factory=list, max_length=6)

    @field_validator("relationship", "constraint_conflict", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class ReferenceDirection(_Loose):
    """What Chris just said about the proposal and its references, resolved to real ids."""

    keep: list[str] = Field(default_factory=list, max_length=16)
    remove: list[str] = Field(default_factory=list, max_length=16)
    direction: str = ""
    preserve: str = ""
    reset: bool = False
    strangeness: int = 0

    @field_validator("direction", "preserve", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)

    @field_validator("strangeness", mode="before")
    @classmethod
    def step(cls, value):
        try:
            return max(-1, min(2, int(value)))
        except (TypeError, ValueError):
            return 0


class ResearchNotes(_Loose):
    notes: str = ""
    sources: list[dict] = Field(default_factory=list, max_length=8)

    @field_validator("notes", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class MemberDraft(_Loose):
    name: str = Field(min_length=1, max_length=60)
    role: str = Field(min_length=1, max_length=80)
    specialty: str = ""
    personality: str = ""
    philosophy: str = ""
    voice: str = ""
    reason: str = ""
    tension: str = ""

    @field_validator("specialty", "personality", "philosophy", "voice", "reason", "tension", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class FirstObjective(_Loose):
    title: str = ""
    outcome: str = ""

    @field_validator("title", "outcome", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)


class ProposalDraft(_Loose):
    title: str = Field(min_length=1, max_length=90)
    summary: str = Field(min_length=1, max_length=900)
    proposition: str = ""
    direction: str = ""
    members: list[MemberDraft] = Field(min_length=2, max_length=5)
    first_objective: FirstObjective = FirstObjective()
    approach: list[str] = Field(default_factory=list, max_length=6)
    production: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("proposition", "direction", mode="before")
    @classmethod
    def optional_text(cls, value):
        return _text(value)

    @field_validator("approach", "production", mode="before")
    @classmethod
    def lines(cls, value):
        if isinstance(value, str):
            value = [part.strip(" -•\t") for part in value.split("\n")]
        return [str(v).strip() for v in (value or []) if str(v).strip()] if isinstance(value, list) else []

    @field_validator("members", mode="before")
    @classmethod
    def valid_members(cls, value):
        if not isinstance(value, list):
            return value
        kept, seen = [], set()
        for item in value:
            try:
                member = item if isinstance(item, MemberDraft) else MemberDraft.model_validate(item)
            except (ValidationError, TypeError):
                continue
            if member.name.casefold() in seen:
                continue
            seen.add(member.name.casefold())
            kept.append(member)
        return kept[:5]


# ── structured calls ─────────────────────────────────────────────────────────
class StructuredCallFailed(RuntimeError):
    pass


class ModelBusy(StructuredCallFailed):
    """The route answered with a rate limit or kept retrying past the call's deadline. Worth one patient retry."""


#: How long to wait before retrying a call the model's provider refused as rate-limited.
BUSY_PAUSE = 60.0


def extract_json_object(text: str) -> dict | None:
    from ..application.proposals import extract_json_object as _extract

    return _extract(text)


class Genesis:
    """The judgement half of crystallization. Stateless: every input it needs is passed in.

    ``ask(system, message, *, role, route, images, timeout, policy, max_iterations, purpose) -> str`` is one model
    call. In the app it is a Verdell execution on the runner; tests script it.
    """

    def __init__(self, ask: Callable[..., str], *, reasoning_role: str = "conversation",
                 looking_route=None, direction_role: str = "conversation") -> None:
        self.ask = ask
        self.reasoning_role = reasoning_role
        self.looking_route = looking_route
        self.direction_role = direction_role
        self.busy_pause = BUSY_PAUSE

    def _json(self, prompt: str, schema: type[BaseModel], *, purpose: str, role: str | None = None, route=None,
              images: tuple[str, ...] = (), timeout: float = 180, validate=None, policy=None,
              max_iterations: int = 1):
        prompt = f"{MARKERS.get(purpose, purpose.upper())}\n\n{prompt}"
        message = prompt + "\n\nRequired response schema (JSON): " + json.dumps(schema.model_json_schema())
        last = ""
        waited = False
        attempt = 0
        while attempt < 2:
            attempt += 1
            started = time.time()
            try:
                text = self.ask(_STUDIO, message, role=role or self.reasoning_role, route=route, images=images,
                                timeout=timeout, policy=policy, max_iterations=max_iterations, purpose=purpose)
            except ModelBusy as exc:
                if waited:
                    raise
                waited = True
                attempt -= 1
                log.info("genesis %s: the model is busy (%s); waiting %.0fs before one more try", purpose, exc,
                         self.busy_pause)
                time.sleep(self.busy_pause)
                continue
            try:
                data = extract_json_object(text)
                if data is None:
                    raise ValueError("no JSON object in the reply")
                parsed = schema.model_validate(data)
                if validate is not None:
                    problem = validate(parsed)
                    if problem:
                        raise ValueError(problem)
                log.info("genesis %s answered in %.1fs", purpose, time.time() - started)
                return parsed
            except (ValueError, ValidationError) as exc:
                last = str(exc)[:400]
                log.info("genesis %s: invalid answer (attempt %d): %s", purpose, attempt, last)
                message = (prompt + "\n\nYour previous answer could not be used (" + last + "). Return the complete, "
                           "shorter JSON object only.\n\nRequired response schema (JSON): "
                           + json.dumps(schema.model_json_schema()))
        raise StructuredCallFailed(f"{purpose}: {last or 'no usable answer'}")

    # ── the seed ─────────────────────────────────────────────────────────────
    def read_seed(self, transcript: str, latest: str) -> SeedReading:
        return self._json(
            "Chris just wrote to you at the studio's front door. Decide whether this is a creative seed you should "
            "start shaping now, or ordinary conversation.\n"
            "- kind=seed when Chris describes something he wants to make — a game, a world, a film, a piece of "
            "music, a product, a series of images, a story — with enough intent to act on: a medium or form plus at "
            "least one defining quality (a mood, a mechanic, a style, a subject, a constraint). A single sentence can "
            "be a seed. \"A 2D sidescroller with weighty melee combat and a psychedelic aesthetic\" is a seed.\n"
            "- kind=chat for greetings, questions, requests for help with something that is not a creative project, "
            "tests, or a still-formless poke (\"I want to make something\").\n"
            "- A seed does not need a world, a protagonist, a tone or a combat feel spelled out. Those are yours to "
            "propose. Never withhold creative action because the idea could be described in more detail.\n"
            "- brief: the idea in Chris's own terms, gathered from the whole conversation (his words, not yours).\n"
            "- first_read: 2-4 sentences in your own voice, spoken to Chris: what you think the idea really is — the "
            "tension or collision that makes it interesting, and the angle you are going to try first. Concrete and "
            "opinionated. Do NOT ask him prerequisite questions. Do NOT list options. Say you're going to look for "
            "references and come back with a proposal.\n"
            "- question: empty unless one answer would change the direction completely AND cannot reasonably be "
            "inferred. At most one. You still proceed without waiting for it.\n"
            "- visual: whether the work has a look, feel, sound or form Chris will judge by eye or ear.\n"
            "- web_research: one short phrase naming what open-web research would sharpen the proposal (a genre's "
            "design lessons, a movement's history, how something works), or empty if none is needed.\n\n"
            f"Conversation so far:\n{transcript}\n\nChris's latest message:\n{latest}",
            SeedReading, purpose="seed reading", role=self.direction_role, timeout=120)

    # ── constraints ──────────────────────────────────────────────────────────
    def read_brief(self, brief: str, existing: list[dict], direction: str = "") -> list[dict]:
        """Name the hard constraints, and carry them until Chris changes them."""
        current = render_constraints(existing)
        reading = self._json(
            "Read this creative brief and name the constraints that must hold for it to still be the thing Chris "
            "asked for. A constraint is something he would notice being broken: a required quality, a genre "
            "mechanic, an audience, a material, a scope limit, or something ruled out.\n"
            "- kind is must or avoid.\n- Keep each one short and in Chris's own terms.\n"
            "- Six or fewer. Only the load-bearing ones; a mood word is not a constraint unless he insisted on it.\n"
            + ("- These are already being held. Carry every one forward unchanged unless the latest direction "
               "genuinely changes or lifts it, and mark any you change with origin 'revision'. Do not quietly drop "
               "one.\n" + current + "\n" if current else "")
            + "The brief: " + brief + ("\nChris's latest direction: " + direction if direction else ""),
            BriefReading, purpose="brief constraints", timeout=120)
        return [item.model_dump() for item in reading.constraints]

    # ── open-web research ────────────────────────────────────────────────────
    def research_web(self, brief: str, focus: str, *, policy, timeout: float = 240) -> dict:
        notes = self._json(
            "Use your web search tools (two or three searches at most, then stop) to sharpen a creative proposal. "
            f"Research focus: {focus}\nThe idea: {brief}\n"
            "Return notes of at most 140 words: concrete facts, precedents, design lessons or history a creative "
            "team would actually use, not general encyclopedia prose. Cite up to five sources as "
            "{\"title\": ..., \"url\": ...}. If search is unavailable, return empty notes.",
            ResearchNotes, purpose="web research", role=self.direction_role, timeout=timeout, policy=policy,
            max_iterations=8)
        sources = [{"title": _text(s.get("title"))[:160], "url": _text(s.get("url"))[:400]}
                   for s in notes.sources if isinstance(s, dict) and _text(s.get("url")).startswith("http")]
        return {"notes": notes.notes.strip()[:1500], "sources": sources[:5], "focus": focus}

    # ── searches ─────────────────────────────────────────────────────────────
    def plan_searches(self, brief: str, *, direction: str = "", kept: list[dict] = (), constraints: list[dict] = (),
                      strangeness: int = DEFAULT_STRANGENESS, previous_queries: list[str] = (),
                      rejected: list[str] = (), count: int = 4) -> SearchPlan:
        level = max(0, min(3, int(strangeness)))
        held = "\n".join(f"- {item['title']} ({item.get('contribution') or 'kept by Chris'})" for item in kept)
        distance = {
            0: "Grounded: mostly anchors clearly tied to the intent, one adjacency, and one wildcard.",
            1: "Curious: anchors and adjacencies, with at least two wildcards.",
            2: "Strange: at most one anchor. The rest reach into distant domains — scientific and medical imagery, "
               "industrial processes, ritual and costume, organisms, printing techniques, archival ephemera, "
               "subcultures, architecture — each joined to the brief by a quality you can name.",
            3: "Far: every search is a wildcard. No query may contain the medium, genre or style words of the brief. "
               "Each must have a bridge: one sentence saying which quality from that distant domain the brief needs.",
        }[level]
        return self._json(
            "You are writing Google Images searches for the visual exploration of a creative project. First judge "
            "whether visual references would materially help. They help whenever the result has a look, feel, form, "
            "atmosphere or motion Chris will judge by eye. Restraint is not an exception: a typographic or austere "
            "piece is making visual decisions too. Say creative=false only for work with no such surface at all "
            "(code, data, analysis, administration); then return no probes.\n"
            f"If they would help, write exactly {count} Google Images queries.\n"
            "Rules:\n"
            "- obvious: first list the 3-6 images anyone would search first for this brief — the first-page "
            "clichés. None of your queries may be one of them or a near restatement of one.\n"
            "- These are visual searches, not collection selections. Do not aim a query at a museum, archive or "
            "institutional catalogue.\n"
            "- Do not search the medium itself over and over. A game project should reach into real-world objects, "
            "materials, print processes, clothing, architecture, organisms, tools, light, ritual or ephemera, not "
            "only other games.\n"
            "- Each query is a concrete visual phrase of 2-6 words: an object, a material, a place, a technique, a "
            "texture, a kind of light, a movement's artefacts. Not a sentence and not the brief reworded.\n"
            "- The searches together should give the project different kinds of help: e.g. one for weight or "
            "silhouette, one for colour interaction, one for surface and print texture, one for movement or light.\n"
            "- role is anchor (clearly connected), adjacency (a step or two away) or wildcard (genuinely far).\n"
            "- seeking names the one dimension you want: palette, shape language, silhouette, composition, texture, "
            "light, motion, camera, typography, atmosphere or spatial logic.\n"
            "- bridge: for adjacency and wildcard searches, one short sentence on what that domain gives this brief.\n"
            "- fallback: a 2-3 word phrasing for when the first finds nothing; empty if the query is already short.\n"
            f"Reference distance for this attempt — {STRANGENESS_LABELS[level]}. {distance}\n"
            "The idea: " + brief
            + ("\nChris's direction for this attempt (this outranks everything above except the constraints): "
               + direction if direction else "")
            + ("\nConstraints that hold whatever you search for:\n" + render_constraints(constraints)
               if constraints else "")
            + ("\nAlready held in the constellation, do not duplicate:\n" + held if held else "")
            + ("\nAlready searched on earlier attempts — do not repeat these or near-variants:\n- "
               + "\n- ".join(previous_queries[-16:]) if previous_queries else "")
            + ("\nReferences Chris or a reroll threw out — do not look for more of the same:\n- "
               + "\n- ".join(rejected[-12:]) if rejected else ""),
            SearchPlan, purpose="search plan", timeout=150,
            validate=lambda plan: "" if (not plan.creative or plan.probes) else "creative=true needs probes")

    # ── looking ──────────────────────────────────────────────────────────────
    def inspect_grid(self, capture, brief: str, *, direction: str = "", constraints: list[dict] = (),
                     strangeness: int = DEFAULT_STRANGENESS, probe: Probe | None = None) -> VisualReading:
        """Ask a model that can see to look at the actual numbered screenshot."""
        if not capture.tiles:
            return VisualReading()
        numbers = ", ".join(str(tile.index) for tile in capture.tiles)
        rules = render_constraints(constraints)
        return self._json(
            "Inspect this Google Images result grid visually. The attached image is a screenshot of the real search "
            f"results for: {capture.query}\n"
            + (f"This search was looking for {probe.seeking or 'a quality'} ({probe.role})"
               + (f": {probe.bridge}" if probe.bridge else "") + ".\n" if probe else "")
            + "You MUST use what you can actually see. Do not describe a grid you have not seen. Source is "
            "provenance, never a reason to select an image.\n"
            f"Every result has a pink number drawn in its top-left corner. Those numbers are: {numbers}.\n"
            "If the screenshot is a CAPTCHA, unusual-traffic or consent page, set blocked=true and return no picks.\n"
            "Select at most 3 of the most creatively useful images. Favour distinctive, unexpected visual "
            "possibilities over the most typical result"
            + (", and at this distance prefer the stranger pictures when they still carry the quality" if strangeness
               >= 2 else "")
            + ". Pick different pictures, not several numbers on one.\n"
            "Keep every text field under 25 words.\n"
            "For each pick: index (the pink number, only from the list above), a short title, source_label (the site "
            "name printed under that result, copied exactly, or empty if unreadable), visual (what is in the "
            "picture), contribution (2-6 words: the ONE thing it is here for, e.g. 'silhouette weight', 'split-fountain "
            "colour'), grounding (only what you can see in that one picture), interpretation (your reading of it), "
            "hypothesis, role (anchor/adjacency/wildcard).\n"
            "hypothesis: the quality this picture could give the project — a form, a material, a colour "
            "relationship, a way light behaves, a silhouette, a rhythm, a spatial logic, an atmosphere, or a mechanic "
            "that relationship suggests. Do not propose that the thing in the picture be put into the work: the "
            "subject is where the quality was found, not what to build.\n"
            "The idea: " + brief + ("\nChris's direction for this attempt: " + direction if direction else "")
            + (f"\nConstraints:\n{rules}" if rules else ""),
            VisualReading, purpose="grid inspection", route=self.looking_route, role="vision",
            images=(str(capture.annotated or capture.screenshot),), timeout=300)

    @staticmethod
    def pick_to_reference(capture, pick: VisualPick, *, image_path: Path) -> dict:
        """One chosen result as a reference record: what Google showed, where, and Verdell's reading, kept apart."""
        tile = capture.tile(pick.index)
        label = pick.source_label.strip()
        return {
            "origin": "discovered",
            "title": pick.title.strip()[:160],
            "medium": "image",
            "source": "Google Images",
            "source_label": label,
            "source_url": capture.page_url,
            "query": capture.query,
            "result_number": pick.index,
            "result_rect": [tile.x, tile.y, tile.width, tile.height] if tile else [],
            "original_page_unresolved": True,
            "attribution": ("One result cut out of a Google Images grid Verdell searched and looked at. "
                            + (f"Google displayed {label!r} beneath it; that label has not been followed, and the "
                               "original page is unresolved." if label else
                               "The original page behind it is unresolved.")),
            "visual": pick.visual,
            "contribution": pick.contribution or _label(pick.hypothesis or pick.visual),
            "grounding": pick.grounding or pick.visual,
            "interpretation": pick.interpretation,
            "hypothesis": pick.hypothesis,
            "role": (pick.role or "wildcard").split()[0].lower(),
            "image_path": str(image_path),
        }

    # ── synthesis ────────────────────────────────────────────────────────────
    def synthesize(self, brief: str, *, references: list[dict], constraints: list[dict] = (), direction: str = "",
                   research_notes: str = "", project_kind: str = "") -> Synthesis:
        """What the current references propose together, derived only from the current set."""
        listing = "\n".join(
            f"- id {item['id']}: {item['title']}"
            + (f" [{item.get('source_label')}]" if item.get("source_label") else "")
            + f" — here for {item.get('contribution') or 'Chris brought it'}"
            + (f"; seen: {item['visual']}" if item.get("visual") else "")
            + (f"; read as: {item['interpretation']}" if item.get("interpretation") else "")
            + (f"; suggests: {item['hypothesis']}" if item.get("hypothesis") else "")
            for item in references)
        rules = render_constraints(constraints)
        ids = {item["id"] for item in references}
        synthesis = self._json(
            "Say what these references propose when taken together, for this project.\n"
            "- relationship: which quality comes from where, and what their collision produces that no single "
            "reference gives. Name references by title, only ones in this list.\n"
            "- aesthetic: the direction this implies, dimension by dimension, in terms a collaborator — an artist, "
            "an animator, a level designer — could work from tomorrow. Fill ONLY the dimensions that genuinely apply "
            "to this project (a game needs silhouette, motion and camera; a poster does not need camera). Be "
            "concrete: name shapes, proportions, materials, print processes, light behaviour, frame rates, camera "
            "rules. Let avoid name what the direction rules out, including the obvious clichés of the genre.\n"
            "- aesthetic.swatches: four to seven actual colours for this project, each with a name, a hex value like "
            "#1A0B2E, and the role it plays (e.g. 'player silhouette', 'danger telegraph', 'ambient ground'). Derive "
            "them from the colour relationships across the constellation as a whole — never by sampling one "
            "reference. Keep aesthetic.palette as prose: why these colours belong together and how they interact.\n"
            "- primes: the 2-4 references this direction cannot do without — the Prime Artifacts a collaborator "
            "should look at first. Use the ids exactly as listed. why: one sentence on what would be lost without it. "
            "Not simply the most attractive.\n"
            "- Every constraint below still governs. If the references pull against one, say so in "
            "constraint_conflict and keep the constraint.\n"
            + (f"Constraints:\n{rules}\n" if rules else "")
            + (f"What open-web research found:\n{research_notes}\n" if research_notes else "")
            + (f"The project is: {project_kind}\n" if project_kind else "")
            + "The idea: " + brief + ("\nChris's latest direction: " + direction if direction else "")
            + "\nThe references:\n" + listing,
            Synthesis, purpose="synthesis", timeout=240,
            validate=lambda s: "" if s.aesthetic.summary or s.aesthetic.palette else "the aesthetic is empty")
        primes = [p for p in synthesis.primes if p.id in ids][:4]
        if not primes and references:
            # A direction always has anchors; if the ids came back wrong, the kept and anchor references stand in.
            ranked = sorted(references, key=lambda r: (not r.get("kept"), r.get("role") != "anchor"))
            primes = [PrimeChoice(id=r["id"], why=r.get("hypothesis") or r.get("contribution") or "") for r in ranked[:2]]
        return synthesis.model_copy(update={
            "relationship": without_ids(synthesis.relationship),
            "constraint_conflict": without_ids(synthesis.constraint_conflict),
            "primes": primes,
            "aesthetic": Aesthetic.model_validate({key: value if isinstance(value, list) else without_ids(value)
                                                   for key, value in synthesis.aesthetic.model_dump().items()}),
        })

    # ── the proposal ─────────────────────────────────────────────────────────
    def compose(self, brief: str, *, synthesis: dict | None, references: list[dict], constraints: list[dict] = (),
                direction: str = "", preserve: str = "", research: dict | None = None, previous: dict | None = None,
                reroll: bool = False, research_note: str = "", production_available: str = "") -> ProposalDraft:
        aesthetic = Aesthetic.model_validate((synthesis or {}).get("aesthetic") or {}).rendered()
        prime_ids = {p.get("id") for p in (synthesis or {}).get("primes", [])}
        refs = "\n".join(f"- {'PRIME ' if r['id'] in prime_ids else ''}{r['title']}: {r.get('contribution')}"
                         + (f" — {r['hypothesis']}" if r.get("hypothesis") else "") for r in references)
        prior = ""
        if previous:
            members = ", ".join(f"{m.get('name')} ({m.get('role')})" for m in previous.get("members", []))
            prior = (f"\nThe current proposal (what Chris is reacting to):\nTitle: {previous.get('title')}\n"
                     f"Proposition: {previous.get('proposition') or previous.get('summary')}\n"
                     f"Collective: {members}\nFirst objective: {(previous.get('first_objective') or {}).get('title', '')}")
        change = ""
        if reroll and not direction:
            change = ("\nThis is a REROLL. Keep Chris's core idea and his constraints, and propose a genuinely "
                      "different way into it: a new title, a different creative proposition or emphasis, a "
                      "Collective that is at least half new people (different roles or a different creative "
                      "tension), and a different first objective. Do not paraphrase the current proposal.")
        elif direction:
            change = ("\nThis is a REVISION under Chris's direction. Apply the direction fully. Preserve what he "
                      "wants kept" + (f" ({preserve})" if preserve else "") + " and whatever the direction does "
                      "not touch. Let the title, proposition, Collective and first objective change wherever the "
                      "direction reaches them.")
        return self._json(
            "Prepare Verdell's project proposal for Chris: something substantial to react to, not a questionnaire and "
            "not an execution plan.\n"
            "- title: an evocative working title for the project (not the genre words).\n"
            "- summary: 2-3 sentences, at most 70 words: what this is and what makes it worth making.\n"
            "- proposition: the core creative idea in one or two sentences — the collision or rule the whole project "
            "grows from, specific enough to disagree with.\n"
            "- direction: one sentence naming the aesthetic direction in plain words.\n"
            "- members: the smallest purpose-built Collective for THIS project (usually 3, at most 4). Invent people "
            "for this project with distinct, memorable names. Each: role (a specific creative role, not 'Researcher' "
            "or 'Coder'), specialty (the craft they bring), personality (temperament and working style), philosophy "
            "(what they believe about the work), voice (how they talk), reason (why they belong in this project, "
            "tied to the direction and references), tension (who they will productively disagree with, and about "
            "what). Grounded in craft, not quirky decoration. Never name providers, models or companies. If the work "
            "has visual production, exactly one member should be the one who makes images and animation; if it "
            "is a game, one member builds it in Godot.\n"
            "- first_objective: the first concrete creative outcome worth accomplishing (title and outcome). Where "
            "the brief is visual it should produce real work — a character sheet that exists, a playable greybox "
            "room, an animated attack — not a document describing one.\n"
            "- approach: 2-4 steps for how the Collective gets there, each under 30 words, as creative work (not 'call "
            "a model').\n"
            "- production: 1-3 short lines on how the work gets made: what images and animation are produced, "
            "what is built in Godot, what is written. Product words only.\n"
            "- The references are influences on the direction, not a list of objects that must appear in the work. "
            "Do not require the subject of a reference picture to appear unless Chris asked for it.\n"
            + (f"Constraints from Chris's brief, which every part must honour:\n{render_constraints(constraints)}\n"
               if constraints else "")
            + (f"Open-web research notes:\n{research['notes']}\n" if research and research.get("notes") else "")
            + (f"The aesthetic direction the references suggest:\n{aesthetic}\n" if aesthetic else "")
            + (f"How the references combine: {(synthesis or {}).get('relationship')}\n"
               if (synthesis or {}).get("relationship") else "")
            + (f"The reference constellation:\n{refs}\n" if refs else "")
            + (f"About the research: {research_note}\n" if research_note else "")
            + (f"What the studio can produce here: {production_available}\n" if production_available else "")
            + "Chris's idea, in his words: " + brief
            + prior + change
            + ("\nCHRIS'S DIRECTION (apply this): " + direction if direction else ""),
            ProposalDraft, purpose="proposal", timeout=240,
            validate=lambda p: _proposal_problem(p, previous if (reroll and not direction) else None))

    # ── direction about an open proposal ─────────────────────────────────────
    def resolve_direction(self, text: str, references: list[dict], proposal: dict) -> ReferenceDirection:
        """Resolve what Chris said against the proposal and references he can see: ordinals, praise, rejection."""
        listing = "\n".join(f"{index + 1}. {item['id']} | {item['title']} | here for {item.get('contribution')}"
                            + (" | PRIME" if item.get("prime") else "") + (" | kept" if item.get("kept") else "")
                            for index, item in enumerate(references))
        resolved = self._json(
            "Chris is giving direction about a project proposal and the references in front of him. Resolve what "
            "he means.\n"
            "- keep: ids he wants held exactly as they are, including any he praises.\n"
            "- remove: ids he rejects (\"those are too obvious\" about specific ones, \"lose the second one\").\n"
            "- direction: what the next version should be, in your own words, including any quality he liked and "
            "wants carried over even if the reference itself goes.\n"
            "- preserve: what of the current proposal he wants kept (the combat idea, the title, a member), or empty.\n"
            "- reset: true only if he wants the whole constellation started again.\n"
            "- strangeness: +1 if he asks for stranger, less obvious, less predictable, further out references or "
            "ideas; +2 if emphatically; -1 if he asks for more grounded, more literal, less weird; otherwise 0.\n"
            "Unmentioned references are neither kept nor removed.\n"
            f"The proposal: {proposal.get('title')} — {proposal.get('proposition') or proposal.get('summary')}\n"
            f"The references, in the order shown:\n{listing or '(none)'}\n"
            f"Chris said: {text}",
            ReferenceDirection, purpose="direction", role=self.direction_role, timeout=120)
        known = {item["id"] for item in references}
        heuristic = strangeness_hint(text)
        return resolved.model_copy(update={
            "keep": [i for i in resolved.keep if i in known],
            "remove": [i for i in resolved.remove if i in known],
            "strangeness": resolved.strangeness or heuristic,
        })


def _proposal_problem(proposal: ProposalDraft, previous: dict | None) -> str:
    if len(proposal.members) < 2:
        return "a Collective needs at least two members"
    if not proposal.first_objective.title:
        return "the proposal needs a first objective"
    banned = re.compile(r"\b(claude|gpt|openai|anthropic|deepseek|codex|gemini|llama|hermes)\b", re.I)
    blob = " ".join(f"{m.name} {m.role} {m.personality} {m.philosophy} {m.voice}" for m in proposal.members)
    if banned.search(blob):
        return "members must not be named after providers or models"
    if previous:
        old_names = {str(m.get("name", "")).casefold() for m in previous.get("members", [])}
        new_names = {m.name.casefold() for m in proposal.members}
        if proposal.title.casefold() == str(previous.get("title", "")).casefold():
            return "a reroll needs a new title"
        if len(old_names & new_names) > len(new_names) // 2:
            return "a reroll needs at least half the Collective to be new people"
    return ""


_STRANGER = re.compile(r"\b(strange[r]?|weird(er)?|too obvious|less obvious|less predictable|unpredictable|go further|"
                       r"further out|more surprising|unexpected|odd(er)?|bizarre|wilder)\b", re.I)
_GROUNDED = re.compile(r"\b(less weird|less strange|more grounded|too weird|too strange|more literal|more obvious|"
                       r"tone it down|more conventional)\b", re.I)


def strangeness_hint(text: str) -> int:
    """A deterministic floor under the model's reading: "make it stranger" always moves the dial."""
    if _GROUNDED.search(text or ""):
        return -1
    if _STRANGER.search(text or ""):
        return 1
    return 0


def render_constraints(constraints) -> str:
    """The brief's hard edges, in Chris's terms, for every downstream pass."""
    lines = []
    for item in constraints or ():
        mark = "MUST NOT" if item.get("kind") == "avoid" else "MUST"
        note = "" if item.get("origin", "brief") == "brief" else " (from a later instruction)"
        lines.append(f"- {mark}: {item['text']}{note}")
    return "\n".join(lines)


def describe_direction(creative: dict, *, artifact_label=None) -> str:
    """The approved creative direction as project context: provenance first, judgement second.

    Ported from old Verdell's ``describe_constellation``. Members now can look at the pictures themselves
    (``verdell_look``), so the note that collaborators receive only text is replaced by how to use the images.
    """
    if not creative:
        return ""
    references = creative.get("references") or []
    primes = [r for r in references if r.get("prime")]
    others = [r for r in references if not r.get("prime")]

    def line(item: dict) -> str:
        ident = f" (artifact {item['artifact_id']})" if item.get("artifact_id") else ""
        where = item.get("source_label") or item.get("source") or ""
        parts = [f"- {item.get('title')}{ident}" + (f" — found via {where}" if where else ""),
                 f"  Contributes: {item.get('contribution')}"]
        if item.get("prime") and item.get("prime_reason"):
            parts.append(f"  Why it is Prime: {item['prime_reason']}")
        if item.get("grounding"):
            parts.append(f"  Seen: {item['grounding']}")
        if item.get("interpretation"):
            parts.append(f"  Verdell reads it as: {item['interpretation']}")
        if item.get("hypothesis"):
            parts.append(f"  What it suggests, as one influence among these: {item['hypothesis']}")
        return "\n".join(parts)

    aesthetic = Aesthetic.model_validate(creative.get("aesthetic") or {}).rendered()
    blocks = [
        ("Creative proposition: " + creative["proposition"]) if creative.get("proposition") else "",
        ("Approved aesthetic direction:\n" + aesthetic) if aesthetic else "",
        ("Prime Artifacts — the anchors this direction was built from:\n" + "\n".join(line(r) for r in primes))
        if primes else "",
        ("The rest of the reference constellation:\n" + "\n".join(line(r) for r in others)) if others else "",
        ("How the references combine: " + creative["relationship"]) if creative.get("relationship") else "",
        ("Constraints from Chris's brief that still hold:\n" + render_constraints(creative.get("constraints")))
        if creative.get("constraints") else "",
    ]
    concept = creative.get("concept") or {}
    if concept.get("established"):
        titles = ", ".join(concept.get("titles") or []) or "approved Concept Artifacts"
        ids = concept.get("artifact_ids") or []
        id_line = (" Look at them (verdell_look with artifact "
                   + ", ".join(ids) + ").") if ids else ""
        blocks.append(
            "Established concept direction — what this actually became, approved before production:\n"
            f"{titles}. {concept.get('summary') or ''}{id_line} "
            "Rejected concept experiments are historical only; do not treat them as the direction.")
    if references:
        blocks.append(
            "How to use them: these references are influences on the direction, not a list of things that must "
            "appear in the work. What they offer is form, material, texture, colour relationships, light, "
            "silhouette, rhythm, spatial organisation, movement and atmosphere. A reference has been used when the "
            "work is better for it, not when the thing it depicts has been placed in the work. Look at a Prime "
            "Artifact (verdell_look with its artifact id) before making visual decisions, and pass Prime Artifacts "
            "to image production as style references when a result should carry their qualities.")
    return "\n\n".join(block for block in blocks if block)


def prune_grids(directory: Path, *, ttl: float = GRID_TTL_SECONDS, keep: set[str] = frozenset(),
                now: float | None = None) -> tuple[int, int]:
    """Reclaim finished research screenshots. Never a directory a running research still uses."""
    import shutil

    directory = Path(directory)
    if not directory.is_dir():
        return 0, 0
    moment = time.time() if now is None else now
    removed = freed = 0
    for job in directory.iterdir():
        if not job.is_dir() or job.name in keep:
            continue
        try:
            newest = max((p.stat().st_mtime for p in job.rglob("*")), default=job.stat().st_mtime)
        except OSError:
            continue
        if moment - newest < ttl:
            continue
        size = sum(p.stat().st_size for p in job.rglob("*") if p.is_file())
        shutil.rmtree(job, ignore_errors=True)
        removed += 1
        freed += size
    return removed, freed
