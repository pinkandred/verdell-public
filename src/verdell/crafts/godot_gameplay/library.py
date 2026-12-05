"""The Godot 2D Gameplay Engineer's working vocabulary, as data the tools use.

* :data:`MEASURES` — what can be tuned or observed about 2D play, each with a unit and where its value comes from
  (a tunable, the movement envelope computed from tunables, a playtest, or judgement that no number settles).
* :data:`FEEL` — feel words translated into provisional mechanical hypotheses. Ranges are starting points to test
  against, never truths: they are expressed relative to the player's collision height where scale matters.
* :data:`MECHANICS` — which measures matter for which kind of mechanic, so a Playability Contract carries only those.
* :data:`RECIPES` — the production recipes, step by step, with the checks and evidence each one requires.
* :data:`FAILURES` — the failure catalogue: symptom → likely causes → how to diagnose → how to repair.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TUNABLE, ENVELOPE, PLAYTEST, JUDGEMENT = "tunable", "envelope", "playtest", "judgement"


@dataclass(frozen=True, slots=True)
class Measure:
    key: str
    label: str
    unit: str
    source: str
    meaning: str


def _m(key: str, label: str, unit: str, source: str, meaning: str) -> tuple[str, Measure]:
    return key, Measure(key, label, unit, source, meaning)


MEASURES: dict[str, Measure] = dict([
    # ground movement
    _m("run_speed", "Maximum run speed", "ch/s", TUNABLE, "Top horizontal speed, in player collision heights per second."),
    _m("accel_time", "Time to full speed", "s", ENVELOPE, "From rest to 90% of run speed on the ground."),
    _m("stop_time", "Time to stop", "s", ENVELOPE, "From full speed to rest after releasing direction on the ground."),
    _m("stop_distance", "Stopping slide", "ch", ENVELOPE, "Distance slid after releasing direction at full speed."),
    _m("turn_time", "Turnaround time", "s", ENVELOPE, "From full speed one way to 90% of full speed the other way."),
    _m("input_latency", "Input to motion", "frames", PLAYTEST, "Physics frames from a press to the velocity changing."),
    _m("ground_flicker", "Ungrounded blips", "count", PLAYTEST, "Brief loss of floor contact without a jump (seams, steps, slopes)."),
    # jumping
    _m("jump_height", "Full jump height", "ch", ENVELOPE, "Apex above takeoff with the button held, in collision heights."),
    _m("min_jump_height", "Tapped jump height", "ch", PLAYTEST, "Apex of the shortest jump the controls allow."),
    _m("time_to_apex", "Time to apex", "s", ENVELOPE, "Rise time of a full jump."),
    _m("fall_ratio", "Fall vs rise time", "ratio", ENVELOPE, "Fall time over rise time for a flat jump; 1.0 is symmetric."),
    _m("airtime", "Airtime", "s", ENVELOPE, "Takeoff to landing on flat ground."),
    _m("jump_reach", "Running jump reach", "ch", ENVELOPE, "Horizontal distance of a full running jump on flat ground."),
    _m("coyote_time", "Coyote time", "s", TUNABLE, "Grace after leaving a ledge during which a jump still starts."),
    _m("jump_buffer", "Jump buffer", "s", TUNABLE, "Grace before landing during which a jump press is remembered."),
    _m("air_control", "Air control", "ratio", TUNABLE, "Air acceleration over ground acceleration."),
    _m("framerate_drift", "Frame-rate drift", "%", PLAYTEST, "Largest change in jump height or reach between 30, 60 and 120 Hz physics."),
    # traversal and space
    _m("gap_crossable_without_route", "Gap crossable unaided", "bool", PLAYTEST,
       "Whether any takeoff (including coyote) crosses a gap that should need a mechanic."),
    _m("crossing_margin", "Crossing margin", "ch", PLAYTEST, "How far past the far edge an ordinary crossing lands."),
    _m("landing_width", "Landing width", "player widths", TUNABLE, "Usable top of a landing, in player collision widths."),
    _m("destination_visible", "Destination visible before commit", "bool", PLAYTEST,
       "Takeoff, route and landing inside the camera view when the player must decide."),
    _m("camera_motion_in_jump", "Camera travel during a jump", "px", PLAYTEST, "How far the camera moves while airborne."),
    _m("fall_recovery_time", "Fall recovery", "s", PLAYTEST,
       "From dropping below the ledge you left to standing in control again (a jump's own rise does not count)."),
    _m("reset_clean", "Reset leaves a clean state", "bool", PLAYTEST, "After reset or respawn every mechanic is back to its start state."),
    # temporary surfaces and interactions
    _m("activation_time", "Activation to usable", "s", PLAYTEST, "From the activating input to the surface being solid."),
    _m("control_lock", "Control lock", "s", PLAYTEST, "Time the player cannot move during an activation."),
    _m("surface_on_inside_player", "Surface enabled inside player", "count", PLAYTEST, "Must be 0."),
    _m("surface_off_under_player", "Surface removed under player", "count", PLAYTEST, "Must be 0."),
    _m("cancel_clean", "Cancel leaves no partial state", "bool", PLAYTEST, "An interrupted activation leaves nothing half-active."),
    _m("collision_after_visual", "Collision never leads the visual", JUDGEMENT, JUDGEMENT,
       "The surface reads as solid before it is solid; judged on captured frames with the state timeline."),
    _m("activation_range", "Activation range", "ch", TUNABLE, "How far from the target the activation works."),
    # animation
    _m("blank_frames", "Blank frames in SpriteFrames", "count", PLAYTEST, "Empty atlas cells played as frames. Must be 0."),
    _m("animation_loops_correct", "Loop flags match intent", "bool", PLAYTEST, "Loops loop; one-shots do not."),
    _m("pivot_applied", "Pivot applied", "bool", PLAYTEST, "The sprite is drawn from the sheet's pivot (feet), consistently across animations."),
    _m("animation_blocks_input", "Animation delays control", "bool", PLAYTEST, "Input latency is higher in some animation state."),
    # combat
    _m("startup", "Startup", "frames", PLAYTEST, "Input to first active hit frame."),
    _m("active", "Active", "frames", PLAYTEST, "Frames the hitbox can connect."),
    _m("recovery", "Recovery", "frames", PLAYTEST, "Last active frame to regaining control."),
    _m("hitstop", "Hit-stop", "s", TUNABLE, "Freeze on a connecting hit."),
    _m("knockback", "Knockback", "ch", TUNABLE, "Distance a hit pushes the target."),
    _m("invulnerability", "Invulnerability", "s", TUNABLE, "Time after being hit when further hits are ignored."),
    _m("movement_commitment", "Movement commitment", "s", PLAYTEST, "Time an attack prevents turning or moving."),
    # judgement that stays human
    _m("reads_clearly", "Reads clearly at a glance", JUDGEMENT, JUDGEMENT,
       "Void, takeoff, route and landing are distinguishable in a still frame without fine texture."),
    _m("feel_matches_intent", "Feels like the intent", JUDGEMENT, JUDGEMENT,
       "Play matches the feel words. Numbers inform this; they never decide it."),
])


# ── feel vocabulary ──────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Feel:
    word: str
    means: str
    hypotheses: dict[str, tuple[float, float]]
    also: tuple[str, ...] = ()
    risk: str = ""


def _f(word, means, hypotheses, also=(), risk=""):
    return word, Feel(word, means, dict(hypotheses), tuple(also), risk)


#: Starting hypotheses per feel word. Units follow MEASURES ("ch" = player collision heights). Tune from evidence.
FEEL: dict[str, Feel] = dict([
    _f("immediate", "Control answers on the frame it is asked for.",
       {"input_latency": (0, 1), "accel_time": (0.0, 0.1), "turn_time": (0.0, 0.14)},
       ("No animation wind-up before motion; jump starts the tick it is pressed.",)),
    _f("responsive", "Starts, stops and turns follow the stick closely without being twitchy.",
       {"input_latency": (0, 2), "accel_time": (0.04, 0.15), "stop_time": (0.03, 0.12), "turn_time": (0.06, 0.2),
        "air_control": (0.5, 1.0)}),
    _f("weighty", "The body has mass: it builds and sheds speed visibly and lands with consequence.",
       {"accel_time": (0.15, 0.35), "stop_time": (0.12, 0.3), "fall_ratio": (0.55, 0.85), "air_control": (0.25, 0.6)},
       ("Landing squash or camera settle, never a control lock longer than ~0.1 s.",),
       "Weight turns into sluggishness when acceleration and input latency both grow."),
    _f("heavy", "Slow to move and slow to redirect; commitment is part of play.",
       {"accel_time": (0.25, 0.5), "stop_time": (0.2, 0.45), "turn_time": (0.35, 0.7), "jump_height": (0.8, 1.6),
        "fall_ratio": (0.5, 0.8), "air_control": (0.1, 0.4)},
       risk="Heavy must still be readable: telegraph commitment with animation, never with latency."),
    _f("floaty", "Long, slow airtime with generous correction.",
       {"time_to_apex": (0.45, 0.7), "fall_ratio": (0.9, 1.3), "air_control": (0.7, 1.0)},
       risk="Floaty is usually a complaint. Use deliberately (dreams, water, low gravity), never by default."),
    _f("committed", "Once chosen, a jump or action follows through; skill is in choosing.",
       {"air_control": (0.1, 0.45), "turn_time": (0.2, 0.45), "coyote_time": (0.05, 0.1)}),
    _f("forgiving", "Near misses count; human timing is absorbed.",
       {"coyote_time": (0.08, 0.15), "jump_buffer": (0.1, 0.18), "landing_width": (2.5, 99.0), "air_control": (0.45, 0.9),
        "fall_recovery_time": (0.0, 1.2)},
       ("Round ledge corners, generous landings, fast recovery after a fall.",)),
    _f("precise", "Exactly where you aim; small inputs make small, repeatable changes.",
       {"input_latency": (0, 1), "accel_time": (0.0, 0.08), "stop_time": (0.0, 0.08), "stop_distance": (0.0, 0.25),
        "air_control": (0.7, 1.0), "min_jump_height": (0.3, 0.8), "framerate_drift": (0.0, 2.0)}),
    _f("momentum-driven", "Speed is earned and carried; stopping and turning cost something.",
       {"accel_time": (0.3, 0.8), "stop_time": (0.2, 0.5), "turn_time": (0.3, 0.6), "air_control": (0.2, 0.5)},
       risk="Needs level space to pay off; in tight rooms it reads as slippery."),
    _f("deliberate", "Each move is chosen and readable; nothing happens by accident.",
       {"run_speed": (2.5, 5.0), "accel_time": (0.08, 0.2), "jump_height": (1.2, 2.2), "time_to_apex": (0.3, 0.42),
        "destination_visible": (1, 1)}),
    _f("twitchy", "Very fast response and very fast movement; mistakes are quick too.",
       {"run_speed": (7.0, 14.0), "accel_time": (0.0, 0.05), "turn_time": (0.0, 0.08), "time_to_apex": (0.18, 0.3),
        "air_control": (0.85, 1.0)},
       risk="Usually a complaint: twitchy often means acceleration or air control is too high for the camera and art."),
    _f("calm", "Unhurried and legible: the player has time to read the space and never feels rushed.",
       {"run_speed": (3.0, 5.5), "accel_time": (0.06, 0.2), "stop_time": (0.04, 0.16), "time_to_apex": (0.3, 0.45),
        "camera_motion_in_jump": (0.0, 24.0), "control_lock": (0.0, 0.2), "destination_visible": (1, 1)},
       ("No countdown pressure; fixed or slow camera; recognition beats instead of lockouts.",)),
    _f("confident", "The player trusts what they see: reach, landings and surfaces are learnable and consistent.",
       {"coyote_time": (0.08, 0.15), "jump_buffer": (0.1, 0.18), "landing_width": (2.5, 99.0), "ground_flicker": (0, 0),
        "framerate_drift": (0.0, 3.0), "destination_visible": (1, 1), "surface_on_inside_player": (0, 0),
        "surface_off_under_player": (0, 0), "reset_clean": (1, 1), "fall_recovery_time": (0.0, 1.2)},
       ("A miss must come from the player's timing, never from an unclear edge, hidden landing or late input.",)),
    _f("fast", "High traversal speed with the space to use it.",
       {"run_speed": (6.0, 12.0), "accel_time": (0.0, 0.12), "jump_reach": (4.0, 9.0)},
       risk="Speed needs camera look-ahead and longer sightlines, or players run into what they could not see."),
])

_FEEL_ALIASES = {"momentum": "momentum-driven", "momentum driven": "momentum-driven", "snappy": "responsive",
                 "tight": "precise", "gentle": "calm", "trustworthy": "confident", "readable": "deliberate",
                 "slow": "deliberate", "quick": "fast", "sluggish": "heavy", "loose": "floaty"}


def feel_words(text: str) -> list[str]:
    """Feel words named in free text ("calm confidence" → calm, confident), in the order they appear."""
    found: list[tuple[int, str]] = []
    lowered = (text or "").lower()
    for word in list(FEEL) + list(_FEEL_ALIASES):
        stem = {"confident": "confiden", "forgiving": "forgiv", "committed": "commit", "responsive": "respons",
                "deliberate": "deliberat", "immediate": "immediat", "precise": "precis"}.get(word, word)
        match = re.search(rf"\b{re.escape(stem)}\w*", lowered)
        if match:
            name = _FEEL_ALIASES.get(word, word)
            if name not in (n for _, n in found):
                found.append((match.start(), name))
    return [name for _, name in sorted(found)]


def combine_feel(words: list[str]) -> dict:
    """Intersect the hypotheses of several feel words; name conflicts instead of hiding them."""
    ranges: dict[str, tuple[float, float]] = {}
    sources: dict[str, list[str]] = {}
    conflicts = []
    for word in words:
        feel = FEEL.get(_FEEL_ALIASES.get(word, word))
        if feel is None:
            continue
        for key, (lo, hi) in feel.hypotheses.items():
            sources.setdefault(key, []).append(feel.word)
            if key not in ranges:
                ranges[key] = (lo, hi)
                continue
            clo, chi = ranges[key]
            nlo, nhi = max(clo, lo), min(chi, hi)
            if nlo > nhi:
                conflicts.append(f"{key}: {', '.join(sources[key][:-1])} want {clo:g}–{chi:g}, {feel.word} wants "
                                 f"{lo:g}–{hi:g}; decide which feeling wins for this mechanic")
            else:
                ranges[key] = (nlo, nhi)
    return {"ranges": ranges, "sources": sources, "conflicts": conflicts}


# ── mechanics ────────────────────────────────────────────────────────────────
MECHANICS: dict[str, dict] = {
    "ground_movement": {
        "label": "Run, stop and turn",
        "measures": ("run_speed", "accel_time", "stop_time", "stop_distance", "turn_time", "input_latency", "ground_flicker"),
        "expectations": ("Starts, stops and turns are deliberate and never skate.",),
        "evidence": ("envelope from tunables", "run/stop/turn playtest", "running-game screenshot"),
    },
    "jump": {
        "label": "Jump",
        "measures": ("jump_height", "min_jump_height", "time_to_apex", "fall_ratio", "airtime", "jump_reach",
                     "coyote_time", "jump_buffer", "air_control", "framerate_drift"),
        "expectations": ("Height and reach are consistent and learnable.", "Coyote time and buffering absorb human timing."),
        "evidence": ("envelope from tunables", "measured jump arc", "30/60/120 Hz comparison", "trajectory board"),
    },
    "traversal": {
        "label": "Traversal encounter",
        "measures": ("jump_reach", "landing_width", "crossing_margin", "destination_visible", "camera_motion_in_jump",
                     "fall_recovery_time", "reset_clean", "reads_clearly"),
        "expectations": ("An ordinary run-and-jump crosses with margin.", "The landing is visible before commitment.",
                         "A fall returns the player quickly to a clean state."),
        "evidence": ("takeoff sweep", "framing check at the decision point", "fall and reset playtest",
                     "screenshots of the decision frame"),
    },
    "gated_gap": {
        "label": "Gap that needs a mechanic",
        "measures": ("gap_crossable_without_route", "crossing_margin", "destination_visible", "reads_clearly"),
        "expectations": ("Before the mechanic, no takeoff (coyote included) crosses.",
                         "After the mechanic, an ordinary crossing works with margin."),
        "evidence": ("takeoff sweep with the mechanic off", "crossing with the mechanic on"),
    },
    "temporary_surface": {
        "label": "Temporary gameplay surface",
        "measures": ("activation_range", "activation_time", "control_lock", "surface_on_inside_player",
                     "surface_off_under_player", "cancel_clean", "reset_clean", "collision_after_visual"),
        "expectations": ("Collision never leads the readable visual.", "It never switches on inside the player.",
                         "It never switches off under the player or while it is their necessary landing.",
                         "Cancel, reset and respawn leave no partial state."),
        "evidence": ("state timeline", "interrupt and cancel playtests", "activation-while-falling playtest",
                     "screenshots of inactive, resolving and active states"),
    },
    "camera": {
        "label": "Camera that affects play",
        "measures": ("destination_visible", "camera_motion_in_jump", "reads_clearly"),
        "expectations": ("The next meaningful decision is on screen before commitment.",
                         "The camera does not move the landing during a jump."),
        "evidence": ("camera rect at decision points", "screenshots at takeoff"),
    },
    "checkpoint_recovery": {
        "label": "Checkpoint and recovery",
        "measures": ("fall_recovery_time", "reset_clean"),
        "expectations": ("A failure returns control within about a second.", "Every mechanic is back to its start state."),
        "evidence": ("fall playtest", "reset in the middle of each mechanic state"),
    },
    "animation_integration": {
        "label": "Sprite animation integration",
        "measures": ("blank_frames", "animation_loops_correct", "pivot_applied", "animation_blocks_input", "input_latency"),
        "expectations": ("Frame counts, loops and pivot come from the sheet's metadata.",
                         "Animation never delays input or physics."),
        "evidence": ("SpriteFrames check against metadata", "latency per animation state", "screenshots of each state"),
    },
    "melee_combat": {
        "label": "Melee attack",
        "measures": ("startup", "active", "recovery", "hitstop", "knockback", "invulnerability", "movement_commitment",
                     "feel_matches_intent"),
        "expectations": ("Hitboxes are active only on active frames.", "Hurtboxes and physical collision are separate."),
        "evidence": ("frame data from a playtest", "screenshots of active frames with hitboxes"),
    },
}

_MECHANIC_WORDS = {
    "ground_movement": r"\b(run|walk|movement|controller|stop|turn|accelerat)",
    "jump": r"\bjump",
    "traversal": r"\b(travers|crossing|platform|gap|ravine|ledge|landing)",
    "gated_gap": r"\b(uncrossable|impassable|reveal|bridge|route|only after|gated)",
    "temporary_surface": r"\b(temporary|bridge|reveal|appear|disappear|expire|withdraw|crumbl|moving platform)",
    "camera": r"\b(camera|framing|look-?ahead|dead ?zone)",
    "checkpoint_recovery": r"\b(checkpoint|respawn|reset|recover|fall)",
    "animation_integration": r"\b(sprite|animation|spriteframes|animatedsprite)",
    "melee_combat": r"\b(attack|combat|hitbox|hurtbox|melee|hit-?stop|knockback)",
}


def mechanics_in(text: str) -> list[str]:
    lowered = (text or "").lower()
    return [name for name, pattern in _MECHANIC_WORDS.items() if re.search(pattern, lowered)]


# ── recipes ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Recipe:
    id: str
    name: str
    when: str
    steps: tuple[str, ...]
    checks: tuple[str, ...]
    evidence: tuple[str, ...]
    pitfalls: tuple[str, ...] = field(default=())


RECIPES: dict[str, Recipe] = {r.id: r for r in (
    Recipe("controller", "A. Build a responsive side-scrolling controller",
           "A new player controller, or one that must be rebuilt.",
           ("Read the intent; name the feel words. `vocabulary` turns them into ranges.",
            "Draft a provisional Playability Contract (`contract`, mechanics ground_movement + jump).",
            "Implement the simplest thing: one CharacterBody2D script, _physics_process only, move_toward with delta for "
            "acceleration, gravity only while airborne, coyote and buffer timers, variable jump by cutting upward "
            "velocity on release. No state-machine framework for three states.",
            "Export every tunable (@export) with plain names: run_speed, ground_acceleration, air_acceleration, "
            "deceleration, jump_velocity, gravity, fall_gravity, coyote_time, jump_buffer_time.",
            "Check the input actions exist (`inspect`).",
            "`envelope`: compare computed height, apex time, reach, accel/stop/turn times with the contract before running.",
            "`playtest` run/stop/turn and jump sequences at 60 Hz; then at 30/60/120 Hz (fps [30,60,120]).",
            "Tune one cause at a time (`playtest` with `change`), rerun, compare.",
            "Capture a rendered run with the trajectory board; `accept` values; `handoff`."),
           ("inputs exist", "tunables exported", "movement in _physics_process with delta", "envelope within contract",
            "input latency ≤ 2 frames", "frame-rate drift ≤ 3%", "no ground flicker"),
           ("trajectory board on a real frame", "run/stop/turn and jump metrics", "accepted values"),
           ("Tuning gravity and jump velocity together hides which one changed the feel.",
            "Acceleration in _process makes movement frame-rate dependent.")),
    Recipe("traversal", "B. Build a traversal encounter",
           "A room or beat whose point is getting across something.",
           ("Contract first: what the player should feel, the gap, the landing, the camera expectation, the recovery.",
            "Graybox: plain collision rects that are the truth; art comes later and must agree with them.",
            "Camera: decide what must be visible at the decision point; check the camera rect contains takeoff, route "
            "and landing (`playtest` with `regions`).",
            "Collision: simple shapes; landings at least ~2.5 player widths; no decorative collision.",
            "Mechanic: implement only what the encounter needs.",
            "Recovery loop: fall → checkpoint in about a second; reset restores every mechanic.",
            "Repeated tests: takeoff sweep (`sequence` gap_sweep), ordinary crossing, fall, reset — keep them as the "
            "encounter's regression set.",
            "Integrate representative visuals; re-run the same set and look at captured frames: readability must survive."),
           ("gap sweep matches intent", "crossing margin ≥ 0.5 ch", "destination visible at decision point",
            "fall recovery ≤ 1.2 s", "reset clean"),
           ("decision-point screenshot", "trajectory board with collision overlay", "sweep table"),
           ("Coyote time extends reach past the edge; sweep past the edge, not only up to it.",)),
    Recipe("sprite_integration", "C. Integrate a sprite animation set",
           "Approved sprite sheets arrive for a character that already plays.",
           ("Import with verdell_godot import: it writes <sheet>.sprite.json, SpriteFrames without empty cells, a "
            "scene drawn from the pivot and lossless import settings.",
            "`inspect`: SpriteFrames frame counts equal the metadata's real frames (no blank trailing cells); loop "
            "flags match (idle/walk/run loop; attack/land/hurt/death do not); offset equals -pivot.",
            "Map gameplay states to animations in the controller; animation follows state, never the reverse.",
            "Keep the collision shape where it was: the sprite's visual extent is not collision.",
            "Keep input and physics full-rate; a 12 fps sheet only changes what is drawn.",
            "Playtest each transition (idle→run→jump→land→idle) and compare input latency with the pre-art run.",
            "Capture each state rendered in the actual scene."),
           ("frame count vs metadata", "loop flags", "pivot offset", "latency unchanged", "no stuck state"),
           ("screenshots of each state in the running scene", "latency before/after"),
           ("Scaling the AnimatedSprite2D without scaling the offset moves the feet off the collision.",)),
    Recipe("temporary_surface", "D. Implement a temporary gameplay surface",
           "A bridge, platform or route that appears, disappears or changes.",
           ("States explicit and few: dormant → activating (cancellable) → resolving → active → withdrawing → dormant.",
            "Visual state leads: the surface reads as solid before its collision switches on.",
            "Collision switches with the state, deferred (set_deferred) from physics code.",
            "Activation: broad range, clear condition, cancellation leaves nothing partial.",
            "Expiry is safety-gated: never while the player stands on it, or is airborne over it with it as the only "
            "valid landing; withdraw when the player is on stable ground.",
            "Never switch on inside the player: test activating while falling through its area.",
            "Reset and respawn restore dormant state, timers and visuals together.",
            "Repeatable tests: activate+cross, cancel mid-activation, reset in each state, activate while falling, "
            "expire while standing (`sequence` presets)."),
           ("surface_on_inside_player = 0", "surface_off_under_player = 0", "cancel clean", "reset clean",
            "collision after visual (judged on frames)"),
           ("state timeline", "screenshots: inactive, resolving, active", "safety counts"),
           ("A timer-only expiry will strand someone; gate on player state.",)),
    Recipe("tune_jump", "E. Tune a jump",
           "A jump works but does not match the intent.",
           ("Measure first: `envelope` and a jump `playtest` (full, tapped, running).",
            "Compare with the contract's ranges; say which measure is off and in which direction.",
            "Pick the cause: height and apex time come from jump_velocity and gravity together (h = v²/2g, t = v/g); "
            "to change height without changing time, change both; floatiness is usually fall time — add fall gravity.",
            "Change one cause per run (`playtest` with `change`), rerun the same sequence, `compare`.",
            "Recheck reach against the level's gaps — a jump change is a level change.",
            "`accept` the values with the reason."),
           ("jump height", "time to apex", "fall ratio", "reach vs gaps", "frame-rate drift"),
           ("before/after metrics", "trajectory board"),
           ("Raising jump velocity to fix floatiness makes it floatier and longer.",)),
    Recipe("feels_bad", "F. Debug \"it technically works but feels bad\"",
           "Someone says it plays wrong and nothing is broken.",
           ("Get the words: what feels bad, when. Translate to measures (`vocabulary`, `diagnose`).",
            "Measure the whole envelope and latency (`envelope`, `playtest`), not only the part named.",
            "Walk the causes in order of frequency: input latency → acceleration/deceleration → gravity/fall ratio → "
            "camera concealment → landing ambiguity (collision vs art) → animation holding control → recovery delay → "
            "unclear mechanic state.",
            "Capture frames at the moment it feels bad; look at them with the collision overlay.",
            "Fix one cause, rerun, compare; stop when the measured cause is inside the contract and the frames read.",
            "Say plainly what telemetry cannot settle and ask for a human play."),
           ("latency", "envelope", "flicker", "framing", "safety", "recovery"),
           ("diagnosis with measured cause", "before/after", "frames at the bad moment"),
           ("Changing several values at once makes the fix unrepeatable and the lesson lost.",)),
)}


# ── failures ─────────────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Failure:
    id: str
    symptom: str
    causes: tuple[str, ...]
    diagnose: tuple[str, ...]
    repair: tuple[str, ...]
    words: str


FAILURES: tuple[Failure, ...] = (
    Failure("sluggish", "Technically moves but feels sluggish",
            ("acceleration too low for the run speed (accel_time > ~0.2 s)", "input read in _process or behind an "
             "animation state", "deceleration so low the player overshoots and corrects", "run speed too low for room scale"),
            ("envelope accel_time / turn_time", "playtest input_latency per state", "compare run_speed in ch/s with the room width"),
            ("raise ground acceleration first; keep run speed", "read input in _physics_process every tick",
             "raise deceleration separately from acceleration"),
            "sluggish slow unresponsive laggy heavy delay mushy"),
    Failure("floaty", "Jump reaches the target but feels floaty",
            ("symmetric rise and fall (fall_ratio ≈ 1)", "time_to_apex > ~0.45 s", "air control near 1 with low gravity",
             "no variable jump, so every tap is a full hang"),
            ("envelope time_to_apex, fall_ratio", "playtest min_jump_height"),
            ("add fall gravity (fall faster than rise, ratio ~0.6–0.8)", "raise gravity and jump velocity together to keep "
             "height while shortening apex time", "cut upward velocity on release"),
            "floaty floats hang moon slow fall drifty"),
    Failure("camera_hides", "Camera hides the destination",
            ("look-ahead too small or pointing the wrong way", "vertical dead zone keeps the landing below frame",
             "camera limits clip the landing", "smoothing lags behind a fast run"),
            ("playtest with regions: destination_visible at the decision point", "camera rect events during the run-up"),
            ("frame the decision: fixed framing for a set piece, or look-ahead ≥ jump reach", "raise limits or change zone"),
            "camera hide hidden cant see landing off screen blind jump framing"),
    Failure("animation_delays_control", "Animation delays player control",
            ("movement gated on animation_finished", "landing or attack animation locks input", "velocity set from "
             "animation frames (root motion) instead of physics"),
            ("playtest input_latency in each state", "look for input checks inside animation callbacks"),
            ("drive animation from state; never gate movement on it", "shorten or make locks cancellable into movement"),
            "animation lag delay input wait land lock cant move"),
    Failure("collision_disagrees", "Visual platform and collision disagree",
            ("collision drawn from decorative art", "sprite offset or scale changed without collision", "art edge soft "
             "or lit differently from the collision edge", "one-way platforms with visible depth"),
            ("inspect collision rects; trajectory board over a real frame", "landing events: which body, where"),
            ("collision is the truth: simple shapes on the readable top edge", "move art to match collision, not the reverse",
             "give edges a consistent readable lip"),
            "collision mismatch fall through invisible wall edge standing on air float above"),
    Failure("visual_before_mechanical", "Mechanic activates visually before mechanically",
            ("collision switches after a long settle the visuals do not show", "deferred collision change a frame late "
             "with a flash that reads as ready"),
            ("state timeline: surface_on time vs visual state changes", "frames just before surface_on"),
            ("make the visual resolve state distinct from the ready state", "shorten settle, or show settling explicitly"),
            "looks solid fall through not ready yet"),
    Failure("mechanical_before_visual", "Mechanic activates mechanically before visually",
            ("collision enabled at the start of the reveal", "art hidden until after collision"),
            ("state timeline vs captured frames", "surface_on before the visual state that shows the surface"),
            ("switch collision only in the state whose visual shows a solid surface",),
            "invisible bridge walk on air before appears"),
    Failure("surface_vanishes_under_player", "Temporary platform disappears under the player",
            ("timer-only expiry", "expiry checks position but not airborne-over", "reset/respawn toggles collision "
             "without moving the player first"),
            ("playtest safety: surface_off_under_player, surface_off_while_airborne_above", "expire-while-standing sequence"),
            ("gate withdrawal on the player being on stable ground", "withdraw only after the player leaves the surface "
             "region for a short grace time"),
            "disappear vanish under fell through expire strand"),
    Failure("surface_on_inside_player", "Surface switches on inside the player",
            ("activation continues while the player walks or falls into the surface area",),
            ("playtest safety: surface_on_inside_player; activate-while-falling sequence",),
            ("cancel or delay activation while the player overlaps the surface area", "only allow activation from outside it"),
            "stuck inside pop embedded teleport up glitch"),
    Failure("framerate_dependent", "Controller works at one frame rate but changes at another",
            ("movement in _process", "velocity changes without delta", "lerp(a, b, k) with a constant k", "jump cut by a "
             "per-frame multiplier while held"),
            ("playtest fps [30, 60, 120]: framerate_drift", "search scripts for velocity changes without delta"),
            ("_physics_process with delta everywhere", "exponential decay: lerp(a, b, 1 - exp(-rate * delta))"),
            "frame rate fps different machine faster slower refresh 144hz"),
    Failure("blank_frames", "Imported sprites contain blank frames",
            ("SpriteFrames built from the full grid including empty cells", "hframes × vframes used as frame count"),
            ("inspect: SpriteFrames count vs metadata frames", "look for flicker at loop end"),
            ("rebuild SpriteFrames from the metadata's real frames (verdell_godot import does)",),
            "blink flicker empty frame invisible pop disappear sprite"),
    Failure("pivot_shift", "Pivot shifts between animations",
            ("centered=true on sheets with different frame sizes", "offsets set per animation by eye", "metadata pivot ignored"),
            ("inspect offsets vs metadata pivots", "screenshots of each state at the same position"),
            ("centered=false and offset = -pivot from each sheet's metadata", "one pivot convention (feet) for all sheets"),
            "jitter jump shift feet slide pivot origin offset"),
    Failure("stuck_state", "State machine gets stuck",
            ("a transition only on an event that can be missed (animation_finished when interrupted)", "no exit from a "
             "state on reset", "grounded check on the wrong frame"),
            ("playtest watch the state; interrupt in each state", "state timeline shows no exit"),
            ("derive state from physics each tick where possible", "every state has a timeout or a physics exit",
             "reset sets state explicitly"),
            "stuck frozen state never ends cant jump again"),
    Failure("stale_after_respawn", "Respawn leaves stale mechanic state",
            ("respawn moves the player but not the mechanic", "timers not reset", "visuals reset but collision not (or reverse)"),
            ("reset/respawn in every mechanic state; compare watch values with the start", "reset_clean"),
            ("one reset function restores player, mechanics, timers and visuals together", "call it from respawn too"),
            "respawn reset stale leftover still active after death"),
    Failure("zone_too_precise", "Interaction zone is too precise",
            ("small Area2D", "activation requires facing or exact position", "range measured from an edge the player "
             "cannot see"),
            ("activation from a sweep of positions", "activation_range in collision heights"),
            ("broad range around the obvious place", "show the in-range state in the world"),
            "hunt pixel exact spot cant activate where"),
    Failure("developer_knowledge", "Gameplay works only because the developer knows what to do",
            ("the needed action is not signalled", "the gap looks crossable (or uncrossable) when it is not",
             "the mechanic's state is not visible"),
            ("gap sweep with the mechanic off", "screenshots at the decision point with no prior knowledge",
             "ask a fresh player; note hesitations"),
            ("make the world say it: in-range cue, visibly impossible gap, visibly solid route", "match geometry to the read"),
            "confusing unclear dont know what to do tutorial explain skip bypass cheese"),
    Failure("gap_bypassed", "A gap meant to need a mechanic can be jumped without it",
            ("gap narrower than running jump reach plus coyote travel", "landing edge rounded or wide enough to catch a "
             "short jump"),
            ("gap_sweep sequence with the mechanic off: any landing on the far side", "envelope jump_reach vs gap width"),
            ("widen the gap (preferred when art allows) or lower the far landing; never shorten the jump for one room",
             "if the room must stay, lower coyote/reach only after checking every other gap"),
            "skip bypass cheese jump across without shortcut uncrossable"),
    Failure("slow_recovery", "Failure costs too much time",
            ("respawn threshold far below the screen", "death animation locks control", "reset does not return to the "
             "encounter start"),
            ("playtest fall: fall_recovery_time; time spent off screen",),
            ("respawn when the player leaves the visible play band", "checkpoint at the encounter start"),
            "slow respawn waiting dead time long fall"),
    Failure("ground_flicker", "Player briefly ungrounded on flat ground",
            ("small steps between collision pieces", "rounded shapes over seams", "floor snap too short", "slopes above floor_max_angle"),
            ("playtest ground_flicker events and their positions",),
            ("merge collision pieces or align tops exactly", "raise floor_snap_length a few pixels"),
            "flicker jitter bump seam stutter jump animation on flat"),
)


def diagnose(symptom: str, limit: int = 4) -> list[Failure]:
    words = set(re.findall(r"[a-z]+", (symptom or "").lower()))
    scored = []
    for failure in FAILURES:
        vocabulary = set(re.findall(r"[a-z]+", (failure.words + " " + failure.symptom).lower()))
        score = len(words & vocabulary)
        if score:
            scored.append((score, failure))
    return [f for _, f in sorted(scored, key=lambda pair: -pair[0])[:limit]]
