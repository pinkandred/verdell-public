"""How Verdell talks with Chris: a small personality and an attention mode. Presentation, never truth.

Five dimensions, each with three settings, cover the useful range without twenty sliders; a free-text instruction says
the rest in Chris's own words. Settings live in the product settings store: one global profile, and per project only
the dimensions that differ (everything unspecified inherits the global one). They are not project memory.

What this changes: Verdell's tone, length, organisation, initiative and how much it explains or challenges. What it
never changes: proof standards, permissions, safety, facts, evidence, destructive-action rules and project boundaries;
the compiled block says so, and nothing outside Verdell's own prompts reads it. Collective members keep their own voices.

The ADHD-friendly attention mode is not a diagnosis and is never mentioned to Chris as one. It asks for less friction:
short replies, one clear next action, strong prioritisation, fast recovery after a context switch (see
:mod:`verdell.steering.focus`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: dimension -> (low, middle, high). The middle is the default and adds nothing to a prompt.
DIMENSIONS: dict[str, tuple[str, str, str]] = {
    "length": ("concise", "balanced", "detailed"),
    "tone": ("restrained", "warm", "playful"),
    "formality": ("casual", "neutral", "formal"),
    "candor": ("gentle", "direct", "challenging"),
    "initiative": ("reactive", "balanced", "proactive"),
}
DEFAULTS = {name: values[1] for name, values in DIMENSIONS.items()}
INSTRUCTION_LIMIT = 400

#: One prompt phrase per non-default setting. Short on purpose: the compiled block is paid for on every turn.
_PHRASES = {
    ("length", "concise"): "Keep replies short; lead with the answer.",
    ("length", "detailed"): "Explain fully when it helps; include reasoning and trade-offs.",
    ("tone", "restrained"): "Calm, understated tone.",
    ("tone", "playful"): "Light, playful tone where it fits.",
    ("formality", "casual"): "Casual register.",
    ("formality", "formal"): "Formal register.",
    ("candor", "gentle"): "Gentle: suggest, don't push.",
    ("candor", "challenging"): "Challenge weak ideas and assumptions plainly.",
    ("initiative", "reactive"): "Answer what was asked; don't volunteer next steps.",
    ("initiative", "proactive"): "Propose the next step and flag risks unprompted.",
}

PRESETS: dict[str, dict] = {
    "balanced": {"label": "Balanced", "values": dict(DEFAULTS)},
    "technical_partner": {"label": "Calm technical partner",
                          "values": {**DEFAULTS, "length": "concise", "tone": "restrained", "candor": "direct"}},
    "warm_playful": {"label": "Warm and playful", "values": {**DEFAULTS, "tone": "playful", "formality": "casual"}},
    "straight_talker": {"label": "Straight talker",
                        "values": {**DEFAULTS, "length": "concise", "candor": "challenging", "initiative": "proactive"}},
}

ATTENTION_BLOCK = ("ATTENTION MODE (less friction): lead with the one next action, in a sentence. At most three short "
                   "points after it. Offer at most two options, never a menu. Keep implementation detail and agent "
                   "output summarised unless asked. Say what can wait. If Chris is picking something back up, orient "
                   "him in one line first. Never mention this mode or why it is on.")


@dataclass(frozen=True)
class Interaction:
    """The effective settings for one project (global, then the project's own differences)."""

    values: dict = field(default_factory=lambda: dict(DEFAULTS))
    instruction: str = ""
    adhd_mode: bool = False
    #: Which keys came from a project override (for the settings view).
    overridden: tuple[str, ...] = ()

    @property
    def is_default(self) -> bool:
        return self.values == DEFAULTS and not self.instruction and not self.adhd_mode

    def style_block(self) -> str:
        """The compact profile for Verdell's own prompts. Empty for defaults, so the common case costs nothing."""
        lines = [_PHRASES[(k, v)] for k, v in self.values.items() if (k, v) in _PHRASES]
        if self.instruction:
            lines.append(f"Chris's words: “{self.instruction}”")
        parts = []
        if lines:
            parts.append("HOW TO TALK WITH CHRIS (presentation only; it never changes facts, proof, permissions, "
                         "safety or what you may do): " + " ".join(lines))
        if self.adhd_mode:
            parts.append(ATTENTION_BLOCK)
        return "\n".join(parts)

    def as_dict(self) -> dict:
        return {**self.values, "instruction": self.instruction, "adhd_mode": self.adhd_mode}


def _clean(patch: dict, *, partial: bool) -> dict:
    """Validated settings from a request. ``partial`` keeps only the keys given (a project's differences)."""
    out: dict = {}
    preset = patch.get("preset")
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"unknown style {preset!r}; choose {', '.join(PRESETS)}")
        out.update(PRESETS[preset]["values"])
    for name, allowed in DIMENSIONS.items():
        if name in patch and patch[name] is not None:
            value = str(patch[name]).strip().lower()
            if value not in allowed:
                raise ValueError(f"{name} is one of {', '.join(allowed)}")
            out[name] = value
    if "instruction" in patch and patch["instruction"] is not None:
        text = " ".join(str(patch["instruction"]).split())
        if len(text) > INSTRUCTION_LIMIT:
            raise ValueError(f"keep the instruction under {INSTRUCTION_LIMIT} characters")
        out["instruction"] = text
    if "adhd_mode" in patch and patch["adhd_mode"] is not None:
        out["adhd_mode"] = bool(patch["adhd_mode"])
    if not partial:
        out = {**DEFAULTS, "instruction": "", "adhd_mode": False, **out}
    return out


class InteractionSettings:
    """Global Verdell style, and each project's differences from it. Same API for LAB, the Collective and mobile."""

    GLOBAL = "interaction"

    def __init__(self, settings) -> None:
        self._settings = settings

    @staticmethod
    def _project_key(project_id: str) -> str:
        return f"interaction:project:{project_id}"

    def global_settings(self) -> dict:
        stored = self._settings.get(self.GLOBAL) or {}
        try:
            return _clean(stored if isinstance(stored, dict) else {}, partial=False)
        except ValueError:
            return _clean({}, partial=False)

    def put_global(self, patch: dict) -> dict:
        merged = {**self.global_settings(), **_clean(patch, partial=True)}
        self._settings.put(self.GLOBAL, merged)
        return merged

    def override(self, project_id: str) -> dict:
        if not (project_id or "").startswith("prj_"):
            return {}
        stored = self._settings.get(self._project_key(project_id)) or {}
        try:
            return _clean(stored if isinstance(stored, dict) else {}, partial=True)
        except ValueError:
            return {}

    def put_override(self, project_id: str, patch: dict) -> dict:
        """Set a project's differences. A key set to the global value, or to ``null`` via ``clear``, inherits again."""
        clear = set(patch.get("clear") or [])
        current = {k: v for k, v in {**self.override(project_id), **_clean(patch, partial=True)}.items()
                   if k not in clear}
        base = self.global_settings()
        # Only real differences are stored: nothing is duplicated from the global profile.
        current = {k: v for k, v in current.items() if base.get(k) != v}
        self._settings.put(self._project_key(project_id), current)
        return current

    def clear_override(self, project_id: str) -> None:
        self._settings.put(self._project_key(project_id), {})

    def effective(self, project_id: str = "") -> Interaction:
        merged = self.global_settings()
        override = self.override(project_id)
        merged.update(override)
        return Interaction(values={k: merged[k] for k in DIMENSIONS}, instruction=merged.get("instruction", ""),
                           adhd_mode=bool(merged.get("adhd_mode")), overridden=tuple(sorted(override)))

    def view(self, project_id: str = "") -> dict:
        effective = self.effective(project_id)
        return {"global": self.global_settings(), "override": self.override(project_id),
                "effective": effective.as_dict(), "overridden": list(effective.overridden),
                "dimensions": {k: list(v) for k, v in DIMENSIONS.items()},
                "presets": {k: {"label": p["label"], "values": p["values"]} for k, p in PRESETS.items()}}
