"""The Playability Contract: what a piece of gameplay must do, compactly, before and after it is built.

A contract is drafted from the intent (its feel words and the mechanics it names), carries only the measures that
matter for those mechanics, and turns feel words into provisional ranges. It is adapted to the task — overrides
replace ranges, regions name what the camera must show — and evaluated against what the envelope and playtests
observed. Judgement measures are never passed by numbers: they are listed for looking and for a human play.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .library import FEEL, JUDGEMENT, MEASURES, MECHANICS, combine_feel, feel_words, mechanics_in

#: Measures whose acceptable value does not depend on feel: a safe mechanic always meets them.
INVARIANTS: dict[str, tuple[float, float]] = {
    "surface_on_inside_player": (0, 0), "surface_off_under_player": (0, 0), "cancel_clean": (1, 1),
    "reset_clean": (1, 1), "blank_frames": (0, 0), "animation_loops_correct": (1, 1), "pivot_applied": (1, 1),
    "animation_blocks_input": (0, 0), "ground_flicker": (0, 0), "framerate_drift": (0, 5), "input_latency": (0, 2),
}


@dataclass(slots=True)
class PlayabilityContract:
    title: str
    intent: str
    feel: list[str]
    mechanics: list[str]
    measures: dict[str, dict]
    regions: dict[str, list[float]] = field(default_factory=dict)
    decision_point: str = ""
    expectations: list[str] = field(default_factory=list)
    success: list[str] = field(default_factory=list)
    failure_conditions: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    provisional: bool = True

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "PlayabilityContract":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in known})

    def text(self) -> str:
        lines = [f"Playability Contract — {self.title}" + (" (provisional)" if self.provisional else ""),
                 f"Intent: {self.intent}"]
        if self.feel:
            lines.append("Feel: " + ", ".join(self.feel))
        lines.append("Mechanics: " + ", ".join(MECHANICS[m]["label"] for m in self.mechanics if m in MECHANICS))
        for key, spec in self.measures.items():
            rng = spec.get("range")
            shown = "judged by looking/playing" if spec.get("source") == JUDGEMENT else \
                (f"{_fmt(rng[0])}–{_fmt(rng[1])} {spec.get('unit', '')}".strip() if rng else "record")
            lines.append(f"- {spec.get('label', key)}: {shown}" + (f" ({spec['why']})" if spec.get("why") else ""))
        if self.regions:
            lines.append("Must be visible together" + (f" at {self.decision_point}" if self.decision_point else "") + ": "
                         + ", ".join(self.regions))
        for heading, items in (("Success", self.success), ("Failure", self.failure_conditions),
                               ("Evidence", self.evidence), ("Conflicts", self.conflicts)):
            if items:
                lines.append(f"{heading}: " + "; ".join(items))
        return "\n".join(lines)


def draft(*, title: str, intent: str, mechanics: list[str] | None = None, feel: list[str] | None = None,
          overrides: dict | None = None, regions: dict | None = None, decision_point: str = "",
          expectations: list[str] | None = None, success: list[str] | None = None,
          failure_conditions: list[str] | None = None, evidence: list[str] | None = None,
          drop: list[str] | None = None) -> PlayabilityContract:
    words = [w for w in (feel or feel_words(intent)) if w in FEEL] or feel_words(" ".join(feel or []))
    chosen = [m for m in (mechanics or mechanics_in(intent)) if m in MECHANICS]
    if not chosen:
        raise ValueError("name the mechanic(s): " + ", ".join(MECHANICS))
    combined = combine_feel(words)
    keys: list[str] = []
    for mechanic in chosen:
        keys += [k for k in MECHANICS[mechanic]["measures"] if k not in keys]
    for key in (overrides or {}):
        if key in MEASURES and key not in keys:
            keys.append(key)
    keys = [k for k in keys if k not in set(drop or ())]
    measures = {}
    for key in keys:
        measure = MEASURES[key]
        spec = {"label": measure.label, "unit": measure.unit, "source": measure.source}
        if key in INVARIANTS:
            spec["range"] = list(INVARIANTS[key])
            spec["why"] = "safety invariant"
        if key in combined["ranges"]:
            lo, hi = combined["ranges"][key]
            if key in INVARIANTS:
                ilo, ihi = INVARIANTS[key]
                lo, hi = max(lo, ilo), min(hi, ihi)
            spec["range"] = [lo, hi]
            spec["why"] = "hypothesis from " + ", ".join(dict.fromkeys(combined["sources"][key]))
        if key == "gap_crossable_without_route":
            spec["range"], spec["why"] = [0, 0], "the gap must need the mechanic"
        if key == "destination_visible":
            spec["range"] = [1, 1]
        measures[key] = spec
    for key, value in (overrides or {}).items():
        if key not in measures:
            continue
        if isinstance(value, dict):
            measures[key].update(value)
        elif isinstance(value, (list, tuple)) and len(value) == 2:
            measures[key]["range"], measures[key]["why"] = [float(value[0]), float(value[1])], "set for this task"
        else:
            measures[key]["range"], measures[key]["why"] = [float(value), float(value)], "set for this task"
    expected = list(expectations or [])
    for mechanic in chosen:
        expected += [e for e in MECHANICS[mechanic]["expectations"] if e not in expected]
    wanted_evidence = list(evidence or [])
    for mechanic in chosen:
        wanted_evidence += [e for e in MECHANICS[mechanic]["evidence"] if e not in wanted_evidence]
    if "screenshots from the running game" not in wanted_evidence:
        wanted_evidence.insert(0, "screenshots from the running game")
    failures = list(failure_conditions or [])
    failures += [f"{MEASURES[k].label} outside {INVARIANTS[k][0]:g}–{INVARIANTS[k][1]:g}"
                 for k in measures if k in INVARIANTS and INVARIANTS[k] == (0, 0)]
    failures += [FEEL[w].risk for w in words if FEEL[w].risk]
    return PlayabilityContract(
        title=title, intent=intent, feel=words, mechanics=chosen, measures=measures,
        regions={k: [float(x) for x in v] for k, v in (regions or {}).items()}, decision_point=decision_point,
        expectations=expected, success=list(success or ["every measured value inside its range",
                                                         "judgement items looked at on captured frames and played"]),
        failure_conditions=failures, evidence=wanted_evidence, conflicts=combined["conflicts"])


def evaluate(contract: PlayabilityContract, observed: dict) -> dict:
    """Each measure against what was observed: pass, fail, unmeasured, or judge (needs looking or playing)."""
    rows = []
    for key, spec in contract.measures.items():
        row = {"measure": key, "label": spec.get("label", key), "unit": spec.get("unit", ""), "range": spec.get("range")}
        if spec.get("source") == JUDGEMENT:
            row["status"] = "judge"
        elif key not in observed or observed[key] is None:
            row["status"] = "unmeasured"
        else:
            value = observed[key]
            row["observed"] = value
            numeric = float(value) if isinstance(value, (int, float, bool)) else None
            rng = spec.get("range")
            if rng is None or numeric is None:
                row["status"] = "recorded"
            else:
                row["status"] = "pass" if rng[0] - 1e-9 <= numeric <= rng[1] + 1e-9 else "fail"
        rows.append(row)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("pass", "fail", "unmeasured", "judge", "recorded")}
    return {"rows": rows, "counts": counts, "failed": [r for r in rows if r["status"] == "fail"]}


def _fmt(value) -> str:
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)
