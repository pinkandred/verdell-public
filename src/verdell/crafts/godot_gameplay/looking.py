"""Looking at the evidence: the questions a gameplay capture must answer, and the agreement between paint and collision.

Measurement proves mechanics. It does not prove that the picture tells the player the truth — a room can pass every
mechanical check while its painting shows ground where the collision has a void. So before gameplay work can be handed
back as review-ready, the specialist looks at its own captured frames (through ``verdell_look``, natively or by the
vision route) and answers a checklist adapted to the mechanics in its contract, with a reason and the frame it read.

:func:`questions_for` adapts the checklist. :func:`collision_agreement` measures where the picture puts its surfaces
against where the collision is, as a hint for the looking (never as the verdict). :func:`agreement_strip` draws the
band around the collision line so the disagreement is visible at a glance. :func:`verdict_of` turns answers into a
verdict; ``uncertain`` stays uncertain.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

YES, NO, UNCERTAIN = "yes", "no", "uncertain"
PASSED, FAILED, OPEN = "passed", "failed", "open"
#: Answers that mean "I could not tell", however they were written.
_UNSURE = {"uncertain", "unsure", "unclear", "maybe", "cannot tell", "can't tell", "don't know", "unknown", "?"}
_YES = {"yes", "y", "true", "ok", "good", "pass"}
_NO = {"no", "n", "false", "bad", "fail"}


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    text: str
    #: Mechanics that need this question; "*" means every gameplay capture.
    mechanics: tuple[str, ...]
    #: What to look at for it.
    wants: str
    #: Whose craft fixes a "no" — the engineer's own work, or another craft's.
    owner: str = "gameplay"


#: Phrased so that "yes" is always the good answer.
QUESTIONS: tuple[Question, ...] = (
    Question("player_reads", "Is the player clearly distinguishable from the environment at gameplay scale?",
             ("*",), "any frame with the player in it"),
    Question("action_lane_clear", "Is the action lane free of decorative shapes that obscure the player, the takeoff, "
                                  "the route or the landing?", ("*",), "the widest frame of the space", owner="art"),
    Question("surface_reads", "Does the surface the player stands on read as the surface they stand on — feet on the "
                              "line, not sunk into it or floating above it?", ("*",), "the evidence board"),
    Question("edges_agree", "Does every collision-critical edge in the picture agree with the collision drawn on the "
                            "evidence board: no painted ground where the collision has a void, and no collision where "
                            "nothing is painted?", ("*",), "the evidence board and the agreement strip", owner="art"),
    Question("takeoff_clear", "Is the takeoff edge visually clear — can a player see where the ground ends before they "
                              "run at it?", ("traversal", "gated_gap", "jump"), "the frame at the decision point"),
    Question("destination_clear", "Is the far landing visible and readable as a destination before the player commits?",
             ("traversal", "gated_gap", "camera"), "the frame at the decision point"),
    Question("void_distinguishable", "Are void, takeoff, route and landing distinguishable at gameplay scale, in a "
                                     "glance, without depending on fine texture?",
             ("traversal", "gated_gap"), "the frame at the decision point"),
    Question("camera_frames_decision", "Does the camera frame everything the decision needs at the moment of "
                                       "commitment?", ("camera", "traversal", "gated_gap", "jump"),
             "the takeoff frame and the framing check"),
    Question("route_reads_solid", "Does the revealed surface look solid before the player is expected to trust it?",
             ("temporary_surface", "gated_gap"), "the frames before, during and after activation"),
    Question("state_agrees", "Does the visible state of the mechanic agree with its mechanical state at that moment "
                             "(dormant, resolving, active)?", ("temporary_surface",),
             "each state capture against the state timeline"),
    Question("animation_state_reads", "Does the drawn animation state match the gameplay state in every capture (no "
                                      "run pose in the air, no stuck or blank frame)?",
             ("animation_integration",), "one capture per state"),
    Question("attack_reads", "Do the active frames show the attack where its hitbox is?", ("melee_combat",),
             "the active-frame captures with the hitbox overlay"),
)


def questions_for(mechanics: list[str]) -> list[Question]:
    wanted = set(mechanics or [])
    return [q for q in QUESTIONS if "*" in q.mechanics or wanted & set(q.mechanics)]


def normalise(answer) -> str:
    text = str(answer).strip().lower()
    if text in _YES or answer is True:
        return YES
    if text in _NO or answer is False:
        return NO
    if text in _UNSURE or text.startswith(("uncertain", "unsure", "not sure", "cannot", "can't")):
        return UNCERTAIN
    return ""


def verdict_of(answers: dict) -> str:
    """``failed`` if any question is answered no, ``open`` if any is uncertain, else ``passed``."""
    states = {a.get("answer") for a in answers.values()}
    if NO in states:
        return FAILED
    if UNCERTAIN in states:
        return OPEN
    return PASSED


# ── what the picture says about the collision ────────────────────────────────
def active_at(telemetry: dict, when: float | None) -> dict[str, bool]:
    """Which collision bodies are solid at a moment: the inventory's state with every surface_on/off up to then."""
    state = {body["body"]: bool(body.get("active", True)) for body in (telemetry.get("inventory") or {}).get("collision", [])}
    if when is None:
        return state
    for event in telemetry.get("events", []):
        if event.get("type") in ("surface_on", "surface_off") and event.get("t", 0) <= when:
            state[event["body"]] = event["type"] == "surface_on"
    return state


def surfaces_and_voids(inventory: dict, *, tolerance: float = 6.0, active: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Collision-critical horizontal spans from a playtest inventory: the tops of active bodies, and the gaps between
    tops that sit at the same level (a void the player can fall through)."""
    tops = []
    for body in inventory.get("collision", []):
        for shape in body.get("shapes", []):
            x, y, w, h = shape["rect"]
            if w <= 0 or h <= 0:
                continue
            solid = (active or {}).get(body["body"], bool(body.get("active", True)))
            tops.append({"body": body["body"], "x0": float(x), "x1": float(x + w), "top": float(y), "active": solid})
    solid = sorted([t for t in tops if t["active"]], key=lambda t: t["x0"])
    voids = []
    for left, right in zip(solid, solid[1:]):
        if abs(left["top"] - right["top"]) <= tolerance and right["x0"] - left["x1"] > 8:
            voids.append({"x0": left["x1"], "x1": right["x0"], "top": (left["top"] + right["top"]) / 2,
                          "between": [left["body"], right["body"]]})
    return solid, voids


def shot_event(telemetry: dict, shot_path: str | Path) -> dict:
    name = Path(shot_path).name
    return next((e for e in telemetry.get("events", []) if e.get("type") == "shot"
                 and Path(e.get("path", "")).name == name), {})


def collision_agreement(shot_path: str | Path, telemetry: dict, *, camera: list | None = None,
                        at: float | None = None) -> dict:
    """Where the picture puts a surface edge, against where the collision is.

    For every column of a span, the strongest horizontal brightness step near the collision level is found. A surface
    span should have one close to its top; a void span should have none. What comes back is a measurement and a hint —
    the answer is still the specialist's, after looking.
    """
    try:
        from PIL import Image
        frame = Image.open(io.BytesIO(Path(shot_path).read_bytes())).convert("L")
    except Exception as exc:  # pragma: no cover - a missing capture is reported, never guessed at
        return {"measured": False, "why": f"could not read the capture ({exc})"}
    inventory = telemetry.get("inventory") or {}
    event = shot_event(telemetry, shot_path)
    when = event.get("t") if at is None else at
    rect = camera or event.get("camera") or (inventory.get("camera") or {}).get("visible") \
        or [0, 0, frame.width, frame.height]
    sx, sy = frame.width / rect[2], frame.height / rect[3]
    pixels = frame.load()
    surfaces, voids = surfaces_and_voids(inventory, active=active_at(telemetry, when))
    if not surfaces:
        return {"measured": False, "why": "the playtest found no collision shapes to compare the picture with"}

    def edge_near(world_x: float, world_top: float, window: float = 16.0):
        """The offset (px, + = below the collision line) of the strongest brightness step near the collision top."""
        column = int(round((world_x - rect[0]) * sx))
        if column < 1 or column >= frame.width - 1:
            return None
        top = (world_top - rect[1]) * sy
        best, best_step = None, 0.0
        for offset in range(int(-window * sy), int(window * sy) + 1):
            y = int(round(top + offset))
            if y < 2 or y >= frame.height - 2:
                continue
            step = abs((pixels[column, y + 2] + pixels[column, y + 1]) - (pixels[column, y - 1] + pixels[column, y - 2]))
            if step > best_step:
                best, best_step = offset / sy, step
        return (best, best_step) if best_step >= 24 else None

    def sample(span: dict) -> list:
        width = span["x1"] - span["x0"]
        step = max(4.0, width / 60)
        return [edge_near(x, span["top"]) for x in _frange(span["x0"] + 4, span["x1"] - 4, step)]

    surface_rows, void_rows = [], []
    for span in surfaces:
        found = [f for f in sample(span) if f]
        offsets = sorted(f[0] for f in found)
        columns = max(1, len(list(_frange(span["x0"] + 4, span["x1"] - 4, max(4.0, (span["x1"] - span["x0"]) / 60)))))
        surface_rows.append({"body": span["body"], "x": [span["x0"], span["x1"]], "top": span["top"],
                             "columns_with_a_visible_edge": round(len(found) / columns, 2),
                             "median_offset_px": round(offsets[len(offsets) // 2], 1) if offsets else None})
    for span in voids:
        found = [f for f in sample(span) if f]
        columns = max(1, len(list(_frange(span["x0"] + 4, span["x1"] - 4, max(4.0, (span["x1"] - span["x0"]) / 60)))))
        share = len(found) / columns
        # Where in the void the picture keeps drawing a surface.
        solid_x = [x for x, f in zip(_frange(span["x0"] + 4, span["x1"] - 4,
                                             max(4.0, (span["x1"] - span["x0"]) / 60)), sample(span)) if f]
        void_rows.append({"between": span["between"], "x": [span["x0"], span["x1"]], "top": span["top"],
                          "columns_that_look_like_a_surface": round(share, 2),
                          "looks_solid_from_x": round(min(solid_x), 1) if solid_x else None,
                          "looks_solid_to_x": round(max(solid_x), 1) if solid_x else None})
    hints = []
    for row in surface_rows:
        if row["columns_with_a_visible_edge"] < 0.5:
            hints.append(f"{row['body']}: only {row['columns_with_a_visible_edge']:.0%} of its top has a visible edge in "
                         "the picture — the player may not see where it is")
        elif row["median_offset_px"] is not None and abs(row["median_offset_px"]) > 4:
            hints.append(f"{row['body']}: the painted edge sits {row['median_offset_px']:+.0f} px from its collision top")
    for row in void_rows:
        if row["columns_that_look_like_a_surface"] > 0.25:
            hints.append(f"the void between {' and '.join(row['between'])} (x {row['x'][0]:.0f}–{row['x'][1]:.0f}) looks "
                         f"like a surface across {row['columns_that_look_like_a_surface']:.0%} of it"
                         + (f", from x {row['looks_solid_from_x']:.0f} to {row['looks_solid_to_x']:.0f}"
                            if row["looks_solid_from_x"] is not None else "")
                         + " — the picture may be promising ground that is not there")
    return {"measured": True, "capture": str(shot_path), "at": when, "surfaces": surface_rows, "voids": void_rows,
            "hints": hints,
            "note": "A hint from brightness steps, not a verdict: look at the agreement strip and the board and decide."}


def agreement_strip(shot_path: str | Path, telemetry: dict, *, camera: list | None = None, band: float = 60.0,
                    at: float | None = None) -> bytes:
    """The band around the collision line, magnified, with collision spans drawn under the picture: green where the
    collision says solid, red where it says void."""
    from PIL import Image, ImageDraw

    frame = Image.open(io.BytesIO(Path(shot_path).read_bytes())).convert("RGB")
    inventory = telemetry.get("inventory") or {}
    event = shot_event(telemetry, shot_path)
    when = event.get("t") if at is None else at
    rect = camera or event.get("camera") or (inventory.get("camera") or {}).get("visible") \
        or [0, 0, frame.width, frame.height]
    sx, sy = frame.width / rect[2], frame.height / rect[3]
    surfaces, voids = surfaces_and_voids(inventory, active=active_at(telemetry, when))
    level = min((s["top"] for s in surfaces), default=rect[1] + rect[3] / 2)
    top = int(max(0, (level - rect[1]) * sy - band * sy * 0.5))
    height = int(min(frame.height - top, band * sy))
    crop = frame.crop((0, top, frame.width, top + height))
    scale = max(1, int(1100 / max(1, frame.width)) + 1)
    crop = crop.resize((frame.width * scale, height * scale), Image.NEAREST)
    strip = Image.new("RGB", (crop.width, crop.height + 34), (18, 24, 30))
    strip.paste(crop, (0, 0))
    draw = ImageDraw.Draw(strip)
    to_x = lambda world: (world - rect[0]) * sx * scale  # noqa: E731
    for span in surfaces:
        draw.rectangle([to_x(span["x0"]), crop.height + 6, to_x(span["x1"]), crop.height + 16], fill=(60, 220, 130))
        draw.line([to_x(span["x0"]), (span["top"] - rect[1]) * sy * scale - top * scale,
                   to_x(span["x1"]), (span["top"] - rect[1]) * sy * scale - top * scale], fill=(60, 255, 140), width=2)
    for span in voids:
        draw.rectangle([to_x(span["x0"]), crop.height + 6, to_x(span["x1"]), crop.height + 16], fill=(230, 70, 70))
    draw.text((8, crop.height + 20), "under the picture: green = collision (solid) · red = void. The painted edge should "
                                     "follow the green and stop at the red.", fill=(225, 230, 235))
    buffer = io.BytesIO()
    strip.save(buffer, "PNG")
    return buffer.getvalue()


def _frange(start: float, stop: float, step: float):
    value = start
    while value <= stop:
        yield value
        value += step
