"""The five level checks and the licensing guard, run on a snapshot taken from the editor (see ``collector.py``).

The snapshot is plain data, so the same checks judge a real level and a planted fault.
"""

from __future__ import annotations

#: A gap bigger than this under an object, with nothing it rests on, is floating.
FLOAT_CM = 2.0
#: Actors tagged so are meant to hang in the air (the frozen moth, leaf and seeds are canon).
FLOATS_TAG = "floats"
#: One mesh filling more of the gameplay frame than this hides the game.
FRAME_SHARE = 0.20
SCALE_TOLERANCE = 0.15
NOAI_TAG = "noai"


def _result(check: str, problems: list[str], clean: str) -> dict:
    return {"check": check, "ok": not problems, "found": "; ".join(problems) or clean}


def _where(p) -> str:
    return "(" + ", ".join(f"{v:.0f}" for v in p) + ")"


def _tags(actor: dict) -> set[str]:
    return {str(t).lower() for t in actor.get("tags") or []}


def no_floating(snapshot: dict) -> dict:
    problems = []
    for actor in snapshot.get("actors") or []:
        gap = actor.get("ground_gap_cm")
        if FLOATS_TAG in _tags(actor) or not actor.get("grounded", True):
            continue
        if gap is None:
            problems.append(f"{actor['name']} at {_where(actor['location'])} has nothing under it at all")
        elif gap > FLOAT_CM:
            problems.append(f"{actor['name']} at {_where(actor['location'])} floats {gap:.0f} cm above what is under it")
    return _result("no floating objects", problems, f"{len(snapshot.get('actors') or [])} objects, none floating")


def route_walkable(snapshot: dict) -> dict:
    legs = snapshot.get("route")
    if not legs:
        return _result("route walkable", ["no route was given or measured"], "")
    first = next((leg for leg in legs if not leg.get("ok")), None)
    problems = [] if first is None else [
        f"the route breaks between {first['from']} and {first['to']} at {_where(first['at'])}"
        + (f", blocked by {first['by']}" if first.get("by") else "")]
    return _result("route walkable", problems, f"{len(legs)} legs, all open at the player's size")


def camera_clear(snapshot: dict) -> dict:
    samples = snapshot.get("frame_share")
    if not samples:
        return _result("nothing blocks the gameplay camera", ["the gameplay camera was not sampled"], "")
    problems = [f"at route point {s['point']} {s['actor']} fills {s['share']:.0%} of the frame" for s in samples
                if s["share"] > FRAME_SHARE]
    return _result("nothing blocks the gameplay camera", problems, f"{len(samples)} points sampled, all clear")


def scale_against_table(snapshot: dict, table: dict) -> dict:
    """``table``: actor name or tag to its height in centimetres, from the approved object table."""
    wanted = {str(k).lower(): float(v) for k, v in (table or {}).items()}
    problems, checked = [], 0
    for actor in snapshot.get("actors") or []:
        keys = [actor["name"].lower(), *_tags(actor)]
        height = next((wanted[k] for k in keys if k in wanted), None)
        if height is None or not height:
            continue
        checked += 1
        ratio = actor["height_cm"] / height
        if abs(ratio - 1) > SCALE_TOLERANCE:
            problems.append(f"{actor['name']} is {actor['height_cm']:.0f} cm tall, the table says {height:.0f} cm "
                            f"({ratio:.1f} times)")
    if not checked:
        problems.append("no object in the level matched a row of the object table")
    return _result("scale matches the table", problems, f"{checked} objects within {SCALE_TOLERANCE:.0%}")


def cameras_saved(snapshot: dict, required) -> dict:
    have = set(snapshot.get("cameras") or [])
    problems = [f"fixed camera {name} is not saved in the level" for name in required or [] if name not in have]
    if not required:
        problems = ["no fixed camera is named for this level"]
    return _result("every fixed camera is saved", problems, f"{len(required or [])} named cameras present")


def licensing_guard(snapshot: dict, camera: str, nogen_paths) -> dict:
    """Run before a shot leaves the machine. Fails when anything in view must never reach a generator."""
    visible = (snapshot.get("shot_visible") or {}).get(camera)
    if visible is None:
        return _result("licensing guard", [f"what camera {camera} sees was not listed, so the shot may not be sent"], "")
    banned = [str(p).lower() for p in nogen_paths or []]
    actors = {a["name"]: a for a in snapshot.get("actors") or []}
    problems = []
    for name in visible:
        actor = actors.get(name) or {}
        paths = [str(p) for p in actor.get("assets") or []]
        hit = next((p for p in paths if any(b in p.lower() for b in banned)), "")
        if hit or NOAI_TAG in _tags(actor):
            problems.append(f"{name} is in view of {camera} and uses {hit or 'an asset tagged NoAI'}: do not send this "
                            "shot to any image or 3D generator; hide it first")
    return _result("licensing guard", problems, f"nothing in view of {camera} is barred from generators")


def level_checks(snapshot: dict, *, table: dict | None = None, cameras=()) -> list[dict]:
    return [no_floating(snapshot), route_walkable(snapshot), camera_clear(snapshot),
            scale_against_table(snapshot, table or {}), cameras_saved(snapshot, list(cameras))]
