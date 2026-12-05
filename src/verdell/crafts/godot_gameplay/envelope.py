"""The movement envelope: what a controller's tunables imply, before anything runs.

Works from a flat ``{name: value}`` of exported tunables (from a playtest inventory or read from scripts). Names
vary between projects, so each role is found by pattern and the mapping is reported; an explicit ``roles`` mapping
wins. Formulas assume the common Godot controller shape: ``move_toward`` acceleration with delta, gravity added while
airborne, an upward jump velocity, optional fall gravity. The playtest measures what the game really does; a large
gap between the two is itself a finding (a hidden multiplier, a per-frame change without delta).
"""

from __future__ import annotations

import math
import re

#: role → name patterns, most specific first.
ROLE_PATTERNS: dict[str, tuple[str, ...]] = {
    "run_speed": (r"^(run|max|move|walk|top)_?speed$", r"^speed$", r"speed$"),
    "ground_acceleration": (r"^ground_?accel", r"^accel(eration)?$", r"^run_?accel", r"^move_?accel"),
    "air_acceleration": (r"^air_?accel", r"air_?control"),
    "deceleration": (r"^(stop|ground)_?(friction|decel)", r"^decel(eration)?$", r"^friction$", r"^brake"),
    "air_deceleration": (r"^air_?(friction|decel|drag)",),
    "turn_acceleration": (r"^turn_?(accel|speed)", r"^reverse_?accel"),
    "jump_velocity": (r"^jump_?(velocity|speed|force|impulse|strength)$",),
    "jump_height": (r"^jump_?height$",),
    "time_to_apex": (r"^(jump_)?time_?to_?(apex|peak)$",),
    "gravity": (r"^(rise_|jump_|up_)?gravity$",),
    "fall_gravity": (r"^fall_?gravity$", r"^gravity_?fall$", r"^fall_?gravity_?(mult|multiplier|scale)$",
                     r"^fall_?(mult|multiplier)$"),
    "jump_cut": (r"^jump_?cut", r"^(variable|release)_?jump", r"^short_?hop"),
    "coyote_time": (r"coyote",),
    "jump_buffer": (r"jump_?buffer", r"^buffer_?time$"),
    "max_fall_speed": (r"^(max|terminal)_?fall", r"^fall_?speed_?max$"),
    "activation_range": (r"activation_?(range|radius|distance)",),
}


def map_roles(tunables: dict, roles: dict | None = None) -> dict[str, str]:
    """``{role: tunable name}`` for the roles that can be found. ``tunables`` may be nested per node."""
    flat = flatten(tunables)
    mapping = {role: name for role, name in (roles or {}).items() if name in flat}
    for role, patterns in ROLE_PATTERNS.items():
        if role in mapping:
            continue
        for pattern in patterns:
            match = next((name for name in flat if re.search(pattern, name.split(".")[-1], re.IGNORECASE)
                          and isinstance(flat[name], (int, float)) and name not in mapping.values()), None)
            if match:
                mapping[role] = match
                break
    return mapping


def flatten(tunables: dict) -> dict:
    """``{"Player": {"gravity": 1}}`` → ``{"Player.gravity": 1}``; flat input is returned as it is."""
    if all(not isinstance(v, dict) for v in tunables.values()):
        return dict(tunables)
    flat = {}
    for node, values in tunables.items():
        if isinstance(values, dict):
            for name, value in values.items():
                flat[f"{node}.{name}" if node not in (".", "") else name] = value
        else:
            flat[node] = values
    return flat


def envelope(tunables: dict, *, player_height: float = 0.0, player_width: float = 0.0, roles: dict | None = None,
             physics_fps: int = 60) -> dict:
    """Computed movement envelope. Distances in px and, when the player's collision height is known, in ``ch``."""
    flat = flatten(tunables)
    mapping = map_roles(tunables, roles)
    value = lambda role: _num(flat.get(mapping.get(role, ""), None))  # noqa: E731
    speed = value("run_speed")
    accel = value("ground_acceleration")
    decel = value("deceleration") or accel
    air_accel = value("air_acceleration")
    gravity = value("gravity")
    jump_v = abs(value("jump_velocity") or 0.0)
    if not jump_v and value("jump_height") and value("time_to_apex"):
        gravity = 2 * value("jump_height") / value("time_to_apex") ** 2
        jump_v = gravity * value("time_to_apex")
    fall_g = value("fall_gravity")
    if fall_g and fall_g < 10 and gravity:  # a multiplier, not an acceleration
        fall_g = gravity * fall_g
    fall_g = fall_g or gravity
    missing = [r for r in ("run_speed", "gravity", "jump_velocity") if not value(r)
               and not (r in ("gravity", "jump_velocity") and jump_v and gravity)]
    result: dict = {"roles": mapping, "missing": missing, "physics_fps": physics_fps, "px": {}, "ch": {}}
    px = result["px"]
    if speed and accel:
        px["accel_time"] = round(0.9 * speed / accel, 3)
        # move_toward from +speed to -speed at the acceleration used while an input is held.
        px["turn_time"] = round(1.9 * speed / (value("turn_acceleration") or accel), 3)
    if speed and decel:
        px["stop_time"] = round(speed / decel, 3)
        px["stop_distance"] = round(speed * speed / (2 * decel), 1)
    if speed:
        px["run_speed"] = speed
    if accel and air_accel:
        px["air_control"] = round(air_accel / accel, 2)
    if gravity and jump_v:
        rise = jump_v / gravity
        height = jump_v * jump_v / (2 * gravity)
        fall = math.sqrt(2 * height / fall_g)
        px.update({"jump_velocity": jump_v, "gravity": gravity, "time_to_apex": round(rise, 3),
                   "jump_height": round(height, 1), "fall_ratio": round(fall / rise, 2), "airtime": round(rise + fall, 3)})
        if speed:
            px["jump_reach"] = round(speed * (rise + fall), 1)
            coyote = value("coyote_time")
            if coyote:
                # Coyote time lets the takeoff happen past the edge: it lengthens the distance a gap must beat.
                px["coyote_travel"] = round(speed * coyote, 1)
                px["gap_reach_with_coyote"] = round(speed * (rise + fall) + speed * coyote, 1)
    for role in ("coyote_time", "jump_buffer", "activation_range", "max_fall_speed"):
        if value(role):
            px[role] = value(role)
    if player_height:
        ch = result["ch"]
        for key in ("jump_height", "jump_reach", "stop_distance", "coyote_travel", "gap_reach_with_coyote",
                    "activation_range"):
            if key in px:
                ch[key] = round(px[key] / player_height, 2)
        if "run_speed" in px:
            ch["run_speed"] = round(px["run_speed"] / player_height, 2)
        result["player_height"] = player_height
    if player_width:
        result["player_width"] = player_width
    return result


def gap_verdict(gap_width: float, env: dict, *, player_width: float = 0.0) -> dict:
    """Whether a flat gap looks crossable from the envelope alone. The takeoff sweep is what decides."""
    px = env.get("px", {})
    reach = px.get("gap_reach_with_coyote") or px.get("jump_reach")
    if not reach:
        return {"known": False, "reason": "no run speed, gravity or jump velocity to compute reach from"}
    # A box keeps support until its far side leaves the edge and lands as soon as its near side reaches the far edge:
    # the centre only needs to travel gap - width. A capsule rolls off corners, so its centre travels about the gap.
    needed = max(0.0, gap_width - player_width) if player_width else gap_width
    return {"known": True, "gap": gap_width, "reach": reach, "needed_centre_travel": needed,
            "margin": round(reach - needed, 1), "crossable": reach >= needed,
            "note": "estimate from tunables; confirm with a gap_sweep playtest (shapes, snapping and coyote decide)"}


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
