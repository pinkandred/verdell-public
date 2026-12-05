"""Static checks of a Godot project, before and after gameplay work — the craft rules that can be read from files.

Nothing here runs Godot. What it reads: ``project.godot`` (input actions, main scene, physics rate), gameplay scripts
(exported tunables, tunables that are not exported, movement outside ``_physics_process``, frame-rate hazards),
scenes (collision shapes, decorative collision polygons, cameras) and sprite animation resources (SpriteFrames frame
counts against the metadata Verdell's import writes, blank atlas regions, loop flags, pivot offsets).
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from .envelope import ROLE_PATTERNS

PASS, FAIL, WARN, INFO = "pass", "fail", "warn", "info"
_SKIP_DIRS = {"addons", ".godot", ".import", "_reference", "node_modules", ".git"}
_EXPORT = re.compile(r"^\s*@export(?:_\w+(?:\([^)]*\))?)?\s+var\s+(\w+)\s*(?::\s*[\w\[\]]+)?\s*:?=\s*([^#\n]+)", re.M)
_PLAIN_VAR = re.compile(r"^(?:var|const)\s+(\w+)\s*(?::\s*\w+)?\s*:?=\s*(-?\d+(?:\.\d+)?)\s*(?:#.*)?$", re.M)
_FUNC = re.compile(r"^func\s+(\w+)\s*\(", re.M)
_LOOPING = {"idle", "walk", "run", "fall", "airborne", "hover", "wall_slide", "breathe", "swim", "climb"}
_ONE_SHOT = {"attack", "heavy_attack", "land", "hurt", "death", "die", "jump_takeoff", "dash", "dodge", "dodge_back"}


def stale_imports(root: str | Path) -> list[dict]:
    """Assets whose source has changed since Godot last imported them — the running game still draws the old one.

    Godot keeps the imported copy under ``.godot/imported`` with a ``.md5`` companion recording the source's hash.
    A source whose hash no longer matches is drawn from a stale texture until the project is reimported.
    """
    import hashlib

    root = Path(root)
    out = []
    for marker in sorted(root.rglob("*.import")):
        if set(marker.relative_to(root).parts[:-1]) & _SKIP_DIRS:
            continue
        source = marker.with_suffix("")
        if not source.is_file():
            continue
        text = marker.read_text(encoding="utf-8", errors="replace")
        imported = re.search(r'^path="res://(\.godot/imported/[^"]+)"', text, re.M)
        rel = str(source.relative_to(root))
        if not imported:
            if "path=" not in text:
                out.append({"source": rel, "status": "never imported"})
            continue
        cached = root / imported.group(1)
        checksum = cached.with_suffix(".md5")
        if not cached.is_file():
            out.append({"source": rel, "status": "never imported"})
            continue
        if not checksum.is_file():
            continue
        recorded = re.search(r'source_md5="([0-9a-f]+)"', checksum.read_text(encoding="utf-8", errors="replace"))
        if recorded and recorded.group(1) != hashlib.md5(source.read_bytes()).hexdigest():
            out.append({"source": rel, "status": "stale", "imported": str(cached.relative_to(root))})
    return out


def finding(check: str, status: str, message: str, where: str = "") -> dict:
    return {"check": check, "status": status, "message": message, **({"where": where} if where else {})}


def inspect_project(root: str | Path, *, expected_actions: list[str] | None = None) -> dict:
    root = Path(root)
    config = root / "project.godot"
    if not config.is_file():
        return {"project": str(root), "findings": [finding("project", FAIL, "no project.godot in this folder")]}
    text = config.read_text(encoding="utf-8", errors="replace")
    findings: list[dict] = []
    actions = input_actions(text)
    main_scene = _setting(text, "run/main_scene")
    findings += _action_findings(actions, expected_actions)
    scripts = [p for p in _files(root, ".gd")]
    tunables: dict[str, dict] = {}
    for script in scripts:
        rel = str(script.relative_to(root))
        source = script.read_text(encoding="utf-8", errors="replace")
        exported = {name: _literal(value) for name, value in _EXPORT.findall(source)}
        if exported:
            tunables[rel] = exported
        findings += _script_findings(rel, source, exported)
    scenes = [p for p in _files(root, ".tscn")]
    for scene in scenes:
        findings += _scene_findings(str(scene.relative_to(root)), scene.read_text(encoding="utf-8", errors="replace"))
    findings += sprite_findings(root)
    stale = stale_imports(root)
    if stale:
        findings.append(finding("stale_imports", FAIL, "the running game does not draw these files as they are now: "
                                + ", ".join(f"{s['source']} ({s['status']})" for s in stale[:6])
                                + ". Reimport the project before judging anything you capture."))
    else:
        findings.append(finding("stale_imports", PASS, "every imported asset matches its source"))
    counts = {s: sum(1 for f in findings if f["status"] == s) for s in (FAIL, WARN, PASS, INFO)}
    return {"project": str(root), "name": _setting(text, "config/name"), "main_scene": main_scene,
            "physics_fps": int(_setting(text, "common/physics_ticks_per_second") or 60),
            "inputs": actions, "scripts": [str(p.relative_to(root)) for p in scripts],
            "scenes": [str(p.relative_to(root)) for p in scenes], "tunables": tunables, "findings": findings,
            "counts": counts}


def input_actions(project_text: str) -> dict[str, int]:
    """``{action: bound event count}`` from the [input] section of project.godot."""
    section = re.search(r"^\[input\]\s*$(.*?)(?=^\[|\Z)", project_text, re.M | re.S)
    if not section:
        return {}
    actions = {}
    for match in re.finditer(r"^(\w+)=\{(.*?)\}\s*$", section.group(1), re.M | re.S):
        actions[match.group(1)] = len(re.findall(r"Object\(InputEvent", match.group(2)))
    return actions


def _action_findings(actions: dict[str, int], expected: list[str] | None) -> list[dict]:
    out = []
    for action in expected or []:
        if action not in actions:
            out.append(finding("input_actions", FAIL, f"input action {action!r} is not defined in project.godot"))
        elif actions[action] == 0:
            out.append(finding("input_actions", FAIL, f"input action {action!r} has no bound key or button"))
    if expected and not out:
        out.append(finding("input_actions", PASS, "expected input actions exist and are bound: " + ", ".join(expected)))
    if not actions:
        out.append(finding("input_actions", WARN, "the project defines no input actions; gameplay reads raw keys"))
    return out


def _script_findings(rel: str, source: str, exported: dict) -> list[dict]:
    out = []
    body = _function_bodies(source)
    is_body = re.search(r"^extends\s+CharacterBody2D", source, re.M) is not None
    if is_body:
        if "move_and_slide" in body.get("_process", ""):
            out.append(finding("physics_tick", FAIL, "move_and_slide is called from _process: movement depends on the "
                                                    "render frame rate; move in _physics_process", rel))
        velocity_in_process = re.search(r"velocity\.[xy]?\s*[+\-*/]?=", body.get("_process", ""))
        if velocity_in_process:
            out.append(finding("physics_tick", FAIL, "velocity changes in _process; do it in _physics_process with delta", rel))
        physics = body.get("_physics_process", "")
        for line in physics.splitlines():
            stripped = line.strip()
            if re.match(r"velocity\.[xy]\s*[+\-]=", stripped) and "delta" not in stripped:
                out.append(finding("frame_rate", WARN, f"velocity accumulates without delta: `{stripped}`", rel))
            if re.search(r"\blerp[f]?\(", stripped) and "delta" not in stripped and "velocity" in stripped:
                out.append(finding("frame_rate", WARN, f"lerp on velocity with a constant weight is frame-rate dependent: "
                                                       f"`{stripped}`", rel))
        roles_found = {role for role, patterns in ROLE_PATTERNS.items()
                       if any(re.search(p, name, re.I) for name in exported for p in patterns)}
        for role in ("run_speed", "ground_acceleration", "gravity", "jump_velocity", "coyote_time", "jump_buffer"):
            if role not in roles_found and not (role == "jump_velocity" and "jump_height" in roles_found):
                hidden = [name for name, _ in _PLAIN_VAR.findall(source)
                          if any(re.search(p, name, re.I) for p in ROLE_PATTERNS.get(role, ()))]
                if hidden:
                    out.append(finding("tunables_exposed", WARN, f"{role} is a plain variable ({hidden[0]}); export it so "
                                                                 "it can be tuned and measured", rel))
                elif role in ("coyote_time", "jump_buffer") and "jump" in source:
                    out.append(finding("tunables_exposed", WARN, f"no {role.replace('_', ' ')} found in a jumping controller",
                                       rel))
                elif role in ("run_speed", "gravity", "jump_velocity") and "move_and_slide" in source:
                    out.append(finding("tunables_exposed", WARN, f"no exported {role} found", rel))
        if exported and not any(f["check"] == "tunables_exposed" for f in out):
            out.append(finding("tunables_exposed", PASS, "movement tunables are exported: " + ", ".join(sorted(exported)[:12]),
                               rel))
    if re.search(r"await\s+\$?\w*\.?animation_finished", source) and re.search(r"velocity|move_and_slide", source):
        out.append(finding("animation_gates_control", WARN, "a controller awaits animation_finished: check that the "
                                                           "animation never holds input or physics", rel))
    return out


def _scene_findings(rel: str, text: str) -> list[dict]:
    out = []
    for match in re.finditer(r'\[node name="([^"]+)" type="CollisionPolygon2D"[^\]]*\](.*?)(?=^\[|\Z)', text, re.M | re.S):
        points = re.search(r"polygon = PackedVector2Array\(([^)]*)\)", match.group(2))
        count = len(points.group(1).split(",")) // 2 if points else 0
        if count > 24:
            out.append(finding("collision_simple", WARN, f"collision polygon {match.group(1)!r} has {count} points: "
                                                        "collision traced from artwork is rarely readable truth", rel))
    for match in re.finditer(r'\[node name="([^"]+)" type="Camera2D"[^\]]*\](.*?)(?=^\[|\Z)', text, re.M | re.S):
        props = match.group(2)
        if "position_smoothing_enabled = true" in props and "position_smoothing_speed" not in props:
            out.append(finding("camera", INFO, f"camera {match.group(1)!r} smooths at the default speed; check the "
                                              "landing stays visible during a running jump", rel))
    for match in re.finditer(r'\[node name="([^"]+)" type="AnimatedSprite2D"[^\]]*\](.*?)(?=^\[|\Z)', text, re.M | re.S):
        props = match.group(2)
        if "offset = " not in props and "centered = false" not in props:
            out.append(finding("pivot", INFO, f"AnimatedSprite2D {match.group(1)!r} is centered with no offset: "
                                             "sheets with different frame sizes will shift the feet", rel))
    return out


# ── sprite animation resources ───────────────────────────────────────────────
def sprite_findings(root: Path) -> list[dict]:
    """SpriteFrames against the sheet metadata Verdell's import writes, and against the texture's pixels."""
    out = []
    for meta_path in _files(root, ".sprite.json"):
        rel = str(meta_path.relative_to(root))
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except ValueError:
            out.append(finding("sprite_metadata", FAIL, "sprite metadata is not valid JSON", rel))
            continue
        godot = meta.get("godot") or {}
        frames_res = root / str(godot.get("sprite_frames", "")).removeprefix("res://") if godot.get("sprite_frames") else \
            meta_path.with_name(meta_path.name.replace(".sprite.json", "_frames.tres"))
        if not frames_res.is_file():
            out.append(finding("sprite_frames", WARN, "sprite metadata has no SpriteFrames resource beside it", rel))
            continue
        out += check_sprite_frames(root, frames_res, meta)
    return out


def check_sprite_frames(root: Path, frames_path: Path, meta: dict) -> list[dict]:
    rel = str(frames_path.relative_to(root))
    text = frames_path.read_text(encoding="utf-8", errors="replace")
    regions = [tuple(int(float(v)) for v in m.groups())
               for m in re.finditer(r"region = Rect2\(([-\d.]+),\s*([-\d.]+),\s*([-\d.]+),\s*([-\d.]+)\)", text)]
    out = []
    empty = list((meta.get("qa") or {}).get("empty") or [])
    real = [f for f in meta.get("frames") or [] if not (f.get("index", 0) < len(empty) and empty[f.get("index", 0)])]
    expected = len(real) if meta.get("frames") else None
    if expected is not None:
        if len(regions) != expected:
            grid = int(meta.get("columns") or 1) * int(meta.get("rows") or 1)
            why = " (the whole grid, blank cells included)" if len(regions) == grid and grid != expected else ""
            out.append(finding("sprite_frame_count", FAIL, f"SpriteFrames plays {len(regions)} frames; the sheet has "
                                                          f"{expected} real frames{why}", rel))
        else:
            out.append(finding("sprite_frame_count", PASS, f"{expected} frames, no blank grid cells", rel))
    texture = re.search(r'\[ext_resource type="Texture2D" path="res://([^"]+)"', text)
    if texture and regions:
        blank = _blank_regions(root / texture.group(1), regions)
        if blank is None:
            out.append(finding("sprite_blank_frames", INFO, "texture not readable; blank frames not checked", rel))
        elif blank:
            out.append(finding("sprite_blank_frames", FAIL, f"frames {blank} are fully transparent", rel))
        else:
            out.append(finding("sprite_blank_frames", PASS, "every frame has visible pixels", rel))
    animation = (meta.get("godot") or {}).get("animation") or meta.get("animation") or ""
    loop_match = re.search(r'"loop":\s*(true|false)', text)
    if loop_match and animation:
        looped = loop_match.group(1) == "true"
        base = animation.lower()
        should = True if base in _LOOPING else False if base in _ONE_SHOT else None
        if should is not None and looped != should:
            out.append(finding("sprite_loop", FAIL, f"“{animation}” is {'looping' if looped else 'one-shot'}; it should "
                                                    f"{'loop' if should else 'play once'}", rel))
        elif should is not None:
            out.append(finding("sprite_loop", PASS, f"“{animation}” {'loops' if looped else 'plays once'} as it should", rel))
    pivot = meta.get("pivot") or (meta.get("godot") or {}).get("pivot")
    scene = frames_path.with_name(frames_path.name.replace("_frames.tres", ".tscn"))
    if pivot and scene.is_file():
        scene_text = scene.read_text(encoding="utf-8", errors="replace")
        offset = re.search(r"offset = Vector2\(([-\d.]+),\s*([-\d.]+)\)", scene_text)
        centered = "centered = false" in scene_text
        if offset and centered and (int(float(offset.group(1))), int(float(offset.group(2)))) == (-int(pivot["x"]), -int(pivot["y"])):
            out.append(finding("sprite_pivot", PASS, f"drawn from the pivot ({pivot['x']}, {pivot['y']})",
                               str(scene.relative_to(root))))
        else:
            out.append(finding("sprite_pivot", FAIL, f"the scene does not draw from the sheet's pivot ({pivot['x']}, "
                                                    f"{pivot['y']}): centered must be false and offset the negative pivot",
                               str(scene.relative_to(root))))
    return out


def _blank_regions(texture: Path, regions: list[tuple[int, int, int, int]]) -> list[int] | None:
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(texture.read_bytes())).convert("RGBA")
    except Exception:
        return None
    alpha = image.getchannel("A")
    blank = []
    for index, (x, y, w, h) in enumerate(regions):
        box = alpha.crop((x, y, x + w, y + h))
        if box.getbbox() is None:
            blank.append(index)
    return blank


# ── helpers ──────────────────────────────────────────────────────────────────
def _files(root: Path, suffix: str):
    for path in sorted(root.rglob(f"*{suffix}")):
        if not (set(path.relative_to(root).parts[:-1]) & _SKIP_DIRS):
            yield path


def _setting(text: str, key: str) -> str:
    match = re.search(rf'^{re.escape(key)}="?([^"\n]*)"?\s*$', text, re.M)
    return match.group(1) if match else ""


def _literal(value: str):
    value = value.strip()
    try:
        return float(value) if "." in value else int(value)
    except ValueError:
        return value.strip('"')


def _function_bodies(source: str) -> dict[str, str]:
    bodies = {}
    matches = list(_FUNC.finditer(source))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(source)
        bodies[match.group(1)] = source[match.end():end]
    return bodies
