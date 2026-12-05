"""Reproducible playtests: run the real scene with scripted input, then measure what happened.

:func:`run_probe` launches Godot with ``playtest.gd`` (headless for measurement, on Verdell's off-screen studio output
when frames are captured). :func:`sequence` builds the standard input sequences. :func:`analyze` turns telemetry into
metrics — jumps, latency, run/stop/turn, flicker, falls and recovery, surface safety, state timelines, camera framing.
:func:`evidence_board` draws the collision, the regions and the player's actual trajectory over a captured frame.

Automated input proves mechanical behaviour. It does not prove that anything is fun; it tells a person where to look.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ... import hypr

log = logging.getLogger("verdell.gameplay")

PROBE = Path(__file__).with_name("playtest.gd")
STUDIO_OUTPUT = "VERDELL-STUDIO"
_RENDER_LOCK = threading.Lock()


class PlaytestError(RuntimeError):
    pass


# ── running ──────────────────────────────────────────────────────────────────
def godot_binary() -> str:
    return shutil.which("godot") or shutil.which("godot4") or ""


def render_display() -> str:
    """The off-screen workspace a rendered playtest opens on, or "" when frames cannot be captured without taking
    over Chris's screen."""
    if not hypr.available():
        return ""
    monitors = hypr.monitors()
    if not any(m.get("name") == STUDIO_OUTPUT for m in monitors):
        hypr.create_headless_output(STUDIO_OUTPUT)
        monitors = hypr.monitors()
    studio = next((m for m in monitors if m.get("name") == STUDIO_OUTPUT), None)
    return str((studio or {}).get("activeWorkspace", {}).get("name") or "") if studio else ""


def reimport(project: str | Path, *, timeout: float = 300.0) -> bool:
    """Make Godot import what the project's sources say now, so a capture shows the real art."""
    godot = godot_binary()
    if not godot:
        return False
    result = subprocess.run([godot, "--headless", "--path", str(project), "--import"], capture_output=True, text=True,
                            timeout=timeout, check=False)
    return result.returncode == 0


def run_probe(project: str | Path, config: dict, out_dir: str | Path, *, render: bool = False, fps: int = 60,
              timeout: float = 120.0) -> dict:
    """One playtest run. Returns the telemetry with ``errors`` (script errors the game printed) and ``rendered``."""
    project, out_dir = Path(project), Path(out_dir)
    godot = godot_binary()
    if not godot:
        raise PlaytestError("Godot is not installed on this machine")
    if not (project / "project.godot").is_file():
        raise PlaytestError(f"{project} is not a Godot project")
    out_dir.mkdir(parents=True, exist_ok=True)
    config = {**config, "out": str(out_dir), "physics_fps": fps, "render": bool(render)}
    config_path = out_dir / "config.json"
    config_path.write_text(json.dumps(config, indent=1), encoding="utf-8")
    command = [godot, "--path", str(project), "--fixed-fps", str(fps), "--audio-driver", "Dummy"]
    workspace = render_display() if render else ""
    if render and not workspace:
        config["render"] = False
        config_path.write_text(json.dumps(config, indent=1), encoding="utf-8")
    if not config["render"]:
        command.append("--headless")
    else:
        command += ["--resolution", "320x180"]
    command += ["-s", str(PROBE), "--", str(config_path)]
    env = {k: v for k, v in os.environ.items()}
    started = time.time()

    def launch() -> subprocess.CompletedProcess:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env, check=False)

    try:
        if config["render"]:
            with _RENDER_LOCK:
                name = _project_name(project)
                if name:
                    hypr.rule_to_workspace(re.escape(name), workspace, floating=True)
                focused = hypr.active_window_address()
                try:
                    result = launch()
                finally:
                    if focused and hypr.active_window_address() != focused:
                        hypr.focus_window(f"address:{focused}")
        else:
            result = launch()
    except subprocess.TimeoutExpired as exc:
        raise PlaytestError(f"the playtest did not finish within {timeout:g}s") from exc
    telemetry_path = out_dir / "telemetry.json"
    if not telemetry_path.is_file():
        raise PlaytestError("the playtest wrote no telemetry: " + _tail(result.stderr or result.stdout))
    telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
    if telemetry.get("error"):
        raise PlaytestError(telemetry["error"])
    telemetry["errors"] = script_errors(result.stderr or "")
    telemetry["rendered"] = bool(config["render"])
    telemetry["render_unavailable"] = bool(render and not config["render"])
    telemetry["elapsed"] = round(time.time() - started, 2)
    telemetry["telemetry_path"] = str(telemetry_path)
    return telemetry


def script_errors(stderr: str) -> list[str]:
    """Errors the game itself printed (script errors and engine errors that point into the project)."""
    seen, out = set(), []
    lines = stderr.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith(("SCRIPT ERROR", "ERROR:")) or "PLAYTEST" in line:
            continue
        where = lines[index + 1].strip() if index + 1 < len(lines) else ""
        text = f"{line.strip()} {where}".strip()
        if (line.startswith("SCRIPT ERROR") or "res://" in text) and text not in seen:
            seen.add(text)
            out.append(text[:300])
    return out[:20]


# ── sequences ────────────────────────────────────────────────────────────────
SEQUENCES = {
    "run_stop_turn": "settle; run right; release to stop; run right; turn left; release",
    "jumps": "settle; full jump in place; tapped jump; running full jump",
    "gap_sweep": "one run per takeoff offset around an edge: run, jump at edge+offset (past the edge uses coyote time), "
                 "hold jump until grounded or fallen. params: edge_x, direction (1/-1), offsets, fall_y",
    "fall_recovery": "walk off an edge into the void and wait for respawn and control. params: direction, fall_y",
    "activate_cross": "hold the activation until a watch condition, then run and jump across. params: activate, "
                      "hold_max, ready (expression on w), edge_x, direction",
    "cancel_activation": "hold the activation briefly, release, wait (the mechanic must return to its start state). "
                         "params: activate, hold",
    "activate_while_entering": "walk to the edge, hold the activation for `lead` seconds, then keep holding while "
                               "stepping off into the surface's area, so it resolves around a falling player. Choose "
                               "lead ≈ activation time − ~0.2 s. params: activate, edge_x, lead, direction",
    "reset_mid_mechanic": "start the activation, call the reset, then activate fully and reset again. params: activate, "
                          "reset (Node:method or action), hold",
}


def sequence(name: str, params: dict | None = None, *, actions: dict | None = None) -> list[list[dict]]:
    """Step lists for a named sequence (several for a sweep). ``actions`` maps left/right/jump to the project's names."""
    p = dict(params or {})
    a = {"left": "move_left", "right": "move_right", "jump": "jump", **(actions or {})}
    direction = int(p.get("direction", 1)) or 1
    go = a["right"] if direction > 0 else a["left"]
    back = a["left"] if direction > 0 else a["right"]
    fall_y = float(p.get("fall_y", 2000))
    settle = {"label": "settle", "for": float(p.get("settle", 0.5)), "shot": p["shot_start"]} if p.get("shot_start") \
        else {"label": "settle", "for": float(p.get("settle", 0.5))}
    if name == "run_stop_turn":
        return [[settle, {"label": "run", "hold": [go], "for": float(p.get("run", 1.0))},
                 {"label": "stop", "hold": [], "for": 0.6},
                 {"label": "run again", "hold": [go], "for": 0.8},
                 {"label": "turn", "hold": [back], "for": 0.8},
                 {"label": "release", "hold": [], "for": 0.5}]]
    if name == "jumps":
        return [[settle,
                 {"label": "full jump", "hold": [a["jump"]], "until": "not grounded", "max": 0.3},
                 {"until": "grounded", "max": 3.0}, {"hold": [], "for": 0.3},
                 {"label": "tapped jump", "hold": [a["jump"]], "for": 1 / 60},
                 {"hold": [], "until": "grounded", "max": 3.0}, {"for": 0.3},
                 {"label": "run-up", "hold": [go], "for": 0.6},
                 {"label": "running jump", "hold": [go, a["jump"]], "until": "not grounded", "max": 0.3},
                 {"until": "grounded", "max": 3.0}, {"label": "after", "hold": [], "for": 0.4}]]
    if name == "gap_sweep":
        if "edge_x" not in p:
            raise ValueError("gap_sweep needs edge_x (the takeoff edge's x)")
        edge = float(p["edge_x"])
        offsets = [float(o) for o in p.get("offsets", (-40, -20, -10, 0, 5, 10, 15, 20, 25, 30))]
        runs = []
        for offset in offsets:
            x = edge + direction * offset
            cond = f"x >= {x}" if direction > 0 else f"x <= {x}"
            steps = [dict(settle)]
            if p.get("start"):
                steps.append({"teleport": p["start"], "for": 0.3})
            steps += [{"label": f"run to {offset:+g}", "hold": [go], "until": cond, "max": 6.0},
                      {"label": "jump", "hold": [go, a["jump"]], "until": "not grounded", "max": 0.3},
                      {"hold": [go, a["jump"]], "until": f"grounded or y > {fall_y}", "max": 4.0},
                      {"label": "done", "hold": [], "for": 0.2}]
            runs.append(steps)
        return runs
    if name == "fall_recovery":
        return [[settle, {"label": "walk off", "hold": [go], "until": "not grounded", "max": 8.0},
                 {"label": "falling", "hold": [], "until": "grounded", "max": float(p.get("max", 5.0))},
                 {"label": "control", "hold": [go], "for": 0.3}, {"hold": [], "for": 0.3}]]
    activate = str(p.get("activate", "activate"))
    if name == "activate_cross":
        ready = str(p.get("ready", "true"))
        steps = [settle, {"label": "activate", "hold": [activate], "until": ready, "max": float(p.get("hold_max", 3.0))},
                 {"label": "recognise", "hold": [], "for": float(p.get("recognise", 0.0)) or 1 / 60,
                  **({"shot": p["shot_ready"]} if p.get("shot_ready") else {})}]
        if "edge_x" in p:
            x = float(p["edge_x"]) - direction * float(p.get("takeoff_before", 12))
            cond = f"x >= {x}" if direction > 0 else f"x <= {x}"
            steps += [{"label": "run-up", "hold": [go], "until": cond, "max": 6.0},
                      {"label": "jump", "hold": [go, a["jump"]], "until": "not grounded", "max": 0.3,
                       **({"shot": p["shot_jump"]} if p.get("shot_jump") else {})},
                      {"hold": [go, a["jump"]], "until": f"grounded or y > {fall_y}", "max": 4.0}]
        else:
            steps += [{"label": "cross", "hold": [go], "for": float(p.get("cross", 2.0))}]
        steps += [{"label": "arrived", "hold": [], "for": 0.4, **({"shot": p["shot_end"]} if p.get("shot_end") else {})}]
        return [steps]
    if name == "cancel_activation":
        return [[settle, {"label": "activate", "hold": [activate], "for": float(p.get("hold", 0.25))},
                 {"label": "cancel", "hold": [], "for": 0.6}]]
    if name == "activate_while_entering":
        if "edge_x" not in p:
            raise ValueError("activate_while_entering needs edge_x (the edge the player steps off)")
        x = float(p["edge_x"]) - direction * float(p.get("approach_gap", 20))
        cond = f"x >= {x}" if direction > 0 else f"x <= {x}"
        return [[settle, {"label": "approach", "hold": [go], "until": cond, "max": 6.0},
                 {"label": "stop", "hold": [], "until": "abs(vx) < 1", "max": 1.0},
                 {"label": "activate", "hold": [activate], "for": float(p.get("lead", 0.3))},
                 {"label": "step off while activating", "hold": [activate, go], "for": float(p.get("hold_max", 1.0))},
                 {"label": "after", "hold": [], "for": 1.5}]]
    if name == "reset_mid_mechanic":
        reset = str(p.get("reset", "reset"))
        do_reset = {"call": reset} if ":" in reset else {"tap": [reset]}
        return [[settle, {"label": "activate partly", "hold": [activate], "for": float(p.get("hold", 0.25))},
                 {"label": "reset mid activation", **do_reset, "hold": [], "for": 0.4},
                 {"label": "activate fully", "hold": [activate], "for": float(p.get("full", 1.5))},
                 {"label": "reset when active", **do_reset, "hold": [], "for": 0.4}]]
    raise ValueError(f"unknown sequence {name!r}; known: {', '.join(SEQUENCES)}")


#: Physics rates a playtest may actually run at. 0 is not a rate — it hangs Godot until the timeout.
SUPPORTED_FPS = (30, 60, 120)


def parse_fps(raw) -> list[int]:
    """Supported positive playtest rates, or a clear refusal. Never returns 0."""
    if raw is None or raw == "" or raw == []:
        values = [60]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        values = [raw]
    out = []
    allowed = ", ".join(str(n) for n in SUPPORTED_FPS)
    for item in values:
        try:
            n = int(item)
        except (TypeError, ValueError):
            raise ValueError(f"fps {item!r} is not an integer; supported rates: {allowed}") from None
        if n <= 0 or n not in SUPPORTED_FPS:
            raise ValueError(f"fps {n} is not a supported playtest rate. Use one or more of {allowed}; never 0 "
                             "(0 is not a frame rate and the probe will hang until timeout).")
        out.append(n)
    return out or [60]


def validate_playtest_request(args: dict) -> tuple[list[int], str]:
    """Refuse a malformed playtest before Godot launches. Returns ``(fps_list, sequence_name)``."""
    fps_list = parse_fps(args.get("fps"))
    name = str(args.get("sequence") or "")
    if name:
        if name not in SEQUENCES:
            raise ValueError(f"unknown sequence {name!r}; known: {', '.join(SEQUENCES)}")
        sequence(name, args.get("params") or {}, actions=args.get("actions") or {})
    elif not args.get("steps"):
        raise ValueError("give a sequence (" + ", ".join(SEQUENCES) + ") or steps with shot labels")
    return fps_list, name


# ── analysis ─────────────────────────────────────────────────────────────────
def analyze(telemetry: dict, *, actions: dict | None = None, regions: dict | None = None,
            reset_watch: list[str] | None = None) -> dict:
    a = {"left": "move_left", "right": "move_right", "jump": "jump", **(actions or {})}
    frames = telemetry.get("frames") or []
    events = telemetry.get("events") or []
    inventory = telemetry.get("inventory") or {}
    fps = int(inventory.get("physics_fps") or telemetry.get("config", {}).get("physics_fps") or 60)
    shape = next(iter(inventory.get("player_shapes") or []), {})
    height = float((shape.get("rect") or [0, 0, 0, 0])[3]) or 0.0
    width = float((shape.get("rect") or [0, 0, 0, 0])[2]) or 0.0
    t_index = {round(f[0], 4): i for i, f in enumerate(frames)}

    def frame_at(t: float) -> list | None:
        i = t_index.get(round(t, 4))
        if i is None:
            i = min(range(len(frames)), key=lambda k: abs(frames[k][0] - t)) if frames else None
        return frames[i] if i is not None else None

    presses = [e for e in events if e["type"] == "press"]
    releases = [e for e in events if e["type"] == "release"]

    def held_at(action: str, t: float) -> bool:
        last_press = max((e["t"] for e in presses if e["action"] == action and e["t"] <= t), default=None)
        if last_press is None:
            return False
        return not any(e["action"] == action and last_press < e["t"] <= t for e in releases)

    # jumps
    jumps = []
    for index, event in enumerate(events):
        if event["type"] != "jump_start":
            continue
        after = events[index + 1:]
        apex = next((e for e in after if e["type"] == "apex"), None)
        end = next((e for e in after if e["type"] in ("land", "teleport", "end", "jump_start")), None)
        takeoff = event["position"]
        base_y = takeoff[1] - (event.get("velocity", [0, 0])[1] / fps)  # recorded one tick after leaving the floor
        jump = {"t": round(event["t"], 3), "takeoff": [round(takeoff[0], 1), round(takeoff[1], 1)],
                "airborne_start": bool(event.get("airborne")), "held_to_apex": bool(apex and held_at(a["jump"], apex["t"]))}
        if apex:
            jump["height_px"] = round(base_y - apex["position"][1], 1)
            jump["time_to_apex"] = round(apex["t"] - event["t"] + 1 / fps, 3)
        if end and end["type"] == "land":
            jump["airtime"] = round(end["t"] - event["t"] + 1 / fps, 3)
            jump["distance_px"] = round(end["position"][0] - takeoff[0], 1)
            jump["landed_at"] = [round(end["position"][0], 1), round(end["position"][1], 1)]
            jump["landed_on"] = end.get("on", "")
        elif end and end["type"] == "teleport":
            jump["fell"] = True
        jumps.append(jump)
    full = [j for j in jumps if j.get("held_to_apex") and "height_px" in j]
    tapped = [j for j in jumps if not j.get("held_to_apex") and "height_px" in j]
    metrics: dict = {"physics_fps": fps, "player_height_px": height, "player_width_px": width, "jumps": jumps}
    if full:
        best = max(full, key=lambda j: j["height_px"])
        metrics["jump_height_px"] = best["height_px"]
        metrics["time_to_apex"] = best.get("time_to_apex")
        if best.get("airtime"):
            metrics["airtime"] = best["airtime"]
            metrics["fall_ratio"] = round((best["airtime"] - best["time_to_apex"]) / best["time_to_apex"], 2)
        running = [j for j in full if abs(j.get("distance_px", 0)) > 1 and abs(j["takeoff"][1] - j.get("landed_at", [0, j["takeoff"][1]])[1]) < 4]
        if running:
            metrics["jump_reach_px"] = max(abs(j["distance_px"]) for j in running)
    if tapped:
        metrics["min_jump_height_px"] = min(j["height_px"] for j in tapped)

    # latency: jump press → jump start; move press → velocity responds
    latencies = []
    for press in presses:
        frame = frame_at(press["t"])
        if frame is None:
            continue
        if press["action"] == a["jump"] and frame[5]:
            start = next((e for e in events if e["type"] == "jump_start" and e["t"] >= press["t"]), None)
            if start and start["t"] - press["t"] < 0.3:
                latencies.append(max(0, round((start["t"] - press["t"]) * fps) - 1))
        elif press["action"] in (a["left"], a["right"]):
            sign = 1 if press["action"] == a["right"] else -1
            base = frame[3]
            later = next((f for f in frames if f[0] > press["t"] and (f[3] - base) * sign > 0.5), None)
            if later is not None and later[0] - press["t"] < 0.3:
                latencies.append(max(0, round((later[0] - press["t"]) * fps) - 1))
    if latencies:
        metrics["input_latency"] = max(latencies)
        metrics["input_latency_all"] = latencies

    # run / stop / turn from the holds
    speeds = [abs(f[3]) for f in frames if f[5]]
    top = max(speeds) if speeds else 0.0
    if top > 1:
        metrics["run_speed_px"] = round(top, 1)
        for press in presses:
            if press["action"] not in (a["left"], a["right"]):
                continue
            frame = frame_at(press["t"])
            if frame is None or not frame[5]:
                continue
            sign = 1 if press["action"] == a["right"] else -1
            if abs(frame[3]) < 5 and "accel_time" not in metrics:
                hit = next((f for f in frames if f[0] > press["t"] and f[3] * sign >= 0.9 * top), None)
                if hit:
                    metrics["accel_time"] = round(hit[0] - press["t"], 3)
            elif frame[3] * sign <= -0.9 * top and "turn_time" not in metrics:
                hit = next((f for f in frames if f[0] > press["t"] and f[3] * sign >= 0.9 * top), None)
                if hit:
                    metrics["turn_time"] = round(hit[0] - press["t"], 3)
        for release in releases:
            if release["action"] not in (a["left"], a["right"]) or "stop_time" in metrics:
                continue
            frame = frame_at(release["t"])
            if frame is None or not frame[5] or abs(frame[3]) < 0.9 * top or \
                    held_at(a["left"], release["t"]) or held_at(a["right"], release["t"]):
                continue
            stop = next((f for f in frames if f[0] > release["t"] and abs(f[3]) < 1), None)
            if stop:
                metrics["stop_time"] = round(stop[0] - release["t"], 3)
                metrics["stop_distance_px"] = round(abs(stop[1] - frame[1]), 1)

    # ground flicker: floor lost and regained within a few ticks with no jump
    flicker = []
    for index, event in enumerate(events):
        if event["type"] != "leave_ground":
            continue
        land = next((e for e in events[index + 1:] if e["type"] in ("land", "jump_start", "teleport")), None)
        if land and land["type"] == "land" and land["t"] - event["t"] <= 5 / fps:
            flicker.append([round(v, 1) for v in event["position"]])
    metrics["ground_flicker"] = len(flicker)
    if flicker:
        metrics["ground_flicker_at"] = flicker[:10]

    # falls and recovery
    recoveries = []
    for index, event in enumerate(events):
        if event["type"] != "teleport" or event.get("t", 0) <= 0:
            continue
        leaving = [e for e in events[:index] if e["type"] in ("leave_ground", "jump_start")]
        lost = leaving[-1]["t"] if leaving else None
        regained = next((e["t"] for e in events[index + 1:] if e["type"] == "land"), None)
        if lost is not None and not any(e["type"] == "call" and lost <= e["t"] <= event["t"] for e in events):
            # The fall begins where the player drops below the ledge they left: a jump into a void should not be
            # charged for its own rising arc.
            ledge_y = (leaving[-1].get("position") or [0, 0])[1]
            below = next((f[0] for f in frames if f[0] > lost and f[2] > ledge_y + 4), lost)
            control = regained if regained is not None else event["t"]
            recoveries.append({"left_ground": round(lost, 3), "below_the_ledge": round(below, 3),
                               "respawned": round(event["t"], 3), "control": round(control, 3),
                               "seconds": round(control - below, 3)})
    if recoveries:
        metrics["falls"] = recoveries
        metrics["fall_recovery_time"] = max(r["seconds"] for r in recoveries)

    # surface safety and state timelines
    metrics["surface_on_inside_player"] = sum(1 for e in events if e["type"] == "unsafe_surface_on_inside_player")
    metrics["surface_off_under_player"] = sum(1 for e in events if e["type"] == "unsafe_surface_off_under_player")
    metrics["surface_off_while_airborne_above"] = sum(1 for e in events if e["type"] == "surface_off_while_airborne_above")
    unsafe = [e for e in events if e["type"].startswith("unsafe_") or e["type"] == "surface_off_while_airborne_above"]
    if unsafe:
        metrics["unsafe_events"] = unsafe[:10]
    timeline: dict[str, list] = {}
    start_values = dict(telemetry.get("watch_start") or {})
    for event in events:
        if event["type"] == "watch":
            timeline.setdefault(event["label"], []).append([round(event["t"], 3), event["to"]])
            start_values.setdefault(event["label"], event["from"])
        elif event["type"] in ("surface_on", "surface_off"):
            timeline.setdefault("surface:" + event["body"], []).append([round(event["t"], 3), event["type"] == "surface_on"])
    if timeline:
        metrics["timeline"] = timeline
    metrics["script_errors"] = len(telemetry.get("errors") or [])

    # reset and cancel: the watched state is back where it started shortly after
    def value_at(label: str, t: float):
        value = start_values.get(label, (telemetry.get("watch_final") or {}).get(label))
        for when, to in timeline.get(label, []):
            if when <= t:
                value = to
        return value

    labels = [l for l in (reset_watch or list(start_values)) if l in start_values]
    for kind, markers in (("reset_clean", [e["t"] for e in events if e["type"] == "call" or
                                           (e["type"] == "press" and "reset" in e.get("action", ""))]),
                          ("cancel_clean", [e["t"] for e in events if e["type"] == "step" and "cancel" in e.get("label", "")])):
        if markers and labels:
            dirty = [f"{l} is {value_at(l, t + 0.35)!r} at {t + 0.35:.2f}s, started {start_values[l]!r}"
                     for t in markers for l in labels if value_at(l, t + 0.35) != start_values[l]]
            metrics[kind] = 0 if dirty else 1
            if dirty:
                metrics[kind + "_detail"] = dirty[:6]

    # camera
    cameras = [(e["t"], e["rect"]) for e in events if e["type"] == "camera"]
    if cameras:
        def camera_at(t: float):
            rect = cameras[0][1]
            for when, r in cameras:
                if when <= t:
                    rect = r
            return rect
        moves = []
        for jump in jumps:
            end_t = jump["t"] + (jump.get("airtime") or 0)
            if jump.get("airtime"):
                a0, a1 = camera_at(jump["t"]), camera_at(end_t)
                moves.append(max(abs(a1[0] - a0[0]), abs(a1[1] - a0[1])))
        if moves:
            metrics["camera_motion_in_jump"] = round(max(moves), 1)
        if regions:
            decisions = [j["t"] for j in jumps] or [e["t"] for e in events if e["type"] == "step"
                                                     and re.search(r"decid|takeoff|ready|recogn", e.get("label", ""))]
            checks = []
            for t in decisions or [0.0]:
                rect = camera_at(t)
                hidden = [name for name, r in regions.items() if not _contains(rect, r)]
                checks.append({"t": round(t, 3), "camera": rect, "hidden": hidden})
            metrics["framing"] = checks[:10]
            metrics["destination_visible"] = 0 if any(c["hidden"] for c in checks) else 1
    if height:
        for key in ("jump_height", "min_jump_height", "jump_reach", "stop_distance"):
            if f"{key}_px" in metrics:
                metrics[key] = round(metrics[f"{key}_px"] / height, 2)
        if "run_speed_px" in metrics:
            metrics["run_speed"] = round(metrics["run_speed_px"] / height, 2)
    return metrics


def framerate_drift(by_fps: dict[int, dict]) -> dict:
    """Largest relative change in jump height, reach and run speed across physics rates, against 60 Hz. Apex time is
    listed per rate but does not count: at 30 Hz it can only move in 33 ms steps."""
    base = by_fps.get(60) or next(iter(by_fps.values()), {})
    worst, rows = 0.0, {}
    for fps, metrics in by_fps.items():
        row = {}
        # Times are quantised to ticks (33 ms at 30 Hz), so they are reported but do not count as drift.
        for key in ("jump_height_px", "jump_reach_px", "run_speed_px"):
            if base.get(key) and metrics.get(key):
                change = abs(metrics[key] - base[key]) / abs(base[key]) * 100
                row[key] = [metrics[key], round(change, 1)]
                worst = max(worst, change)
        if metrics.get("time_to_apex"):
            row["time_to_apex"] = metrics["time_to_apex"]
        rows[fps] = row
    return {"framerate_drift": round(worst, 1), "by_fps": rows}


def _contains(outer: list, inner: list, margin: float = 0.0) -> bool:
    return (inner[0] >= outer[0] - margin and inner[1] >= outer[1] - margin
            and inner[0] + inner[2] <= outer[0] + outer[2] + margin and inner[1] + inner[3] <= outer[1] + outer[3] + margin)


# ── evidence ─────────────────────────────────────────────────────────────────
def evidence_board(shot_path: str | Path, telemetry: dict, metrics: dict, *, regions: dict | None = None,
                   title: str = "") -> bytes:
    """A captured frame with collision (green), switchable surfaces (amber), regions that must stay visible (blue),
    the player's actual path (white on the ground, cyan in the air), apexes, landings, respawns and unsafe events
    (red), and the key numbers underneath."""
    from PIL import Image, ImageDraw

    frame = Image.open(io.BytesIO(Path(shot_path).read_bytes())).convert("RGBA")
    shot_event = next((e for e in telemetry.get("events", []) if e.get("type") == "shot"
                       and Path(e.get("path", "")).name == Path(shot_path).name), {})
    cam = shot_event.get("camera") or (telemetry.get("inventory", {}).get("camera") or {}).get("visible") \
        or [0, 0, frame.width, frame.height]
    sx, sy = frame.width / cam[2], frame.height / cam[3]
    to_screen = lambda x, y: ((x - cam[0]) * sx, (y - cam[1]) * sy)  # noqa: E731
    overlay = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for body in telemetry.get("inventory", {}).get("collision", []):
        switchable = any(e.get("body") == body["body"] for e in telemetry.get("events", [])
                         if e["type"] in ("surface_on", "surface_off")) or not body.get("active", True)
        for shape in body.get("shapes", []):
            x, y, w, h = shape["rect"]
            color = (255, 200, 60, 255) if switchable else (60, 255, 140, 255)
            draw.rectangle([to_screen(x, y), to_screen(x + w, y + h)], outline=color, width=3)
    for name, (x, y, w, h) in (regions or {}).items():
        draw.rectangle([to_screen(x, y), to_screen(x + w, y + h)], outline=(90, 160, 255, 255), width=2)
        draw.text(to_screen(x + 4, y + 4), name, fill=(150, 200, 255, 255))
    frames = telemetry.get("frames", [])
    for previous, current in zip(frames, frames[1:]):
        if abs(current[1] - previous[1]) > 100 or abs(current[2] - previous[2]) > 100:
            continue
        color = (255, 255, 255, 230) if current[5] else (80, 230, 255, 255)
        draw.line([to_screen(previous[1], previous[2]), to_screen(current[1], current[2])], fill=color, width=2)
    for event in telemetry.get("events", []):
        position = event.get("position") or event.get("to")
        if not position or event["type"] not in ("apex", "land", "teleport", "unsafe_surface_on_inside_player",
                                                 "unsafe_surface_off_under_player", "surface_off_while_airborne_above"):
            continue
        x, y = to_screen(*position[:2])
        if event["type"] == "apex":
            draw.ellipse([x - 4, y - 4, x + 4, y + 4], outline=(255, 230, 90, 255), width=2)
        elif event["type"] == "land":
            draw.line([x - 6, y, x + 6, y], fill=(255, 255, 255, 255), width=3)
        else:
            draw.line([x - 8, y - 8, x + 8, y + 8], fill=(255, 70, 70, 255), width=3)
            draw.line([x - 8, y + 8, x + 8, y - 8], fill=(255, 70, 70, 255), width=3)
    board = Image.alpha_composite(frame, overlay)
    lines = [title] if title else []
    numbers = [f"{k.replace('_', ' ')} {metrics[k]}" for k in
               ("jump_height_px", "time_to_apex", "jump_reach_px", "run_speed_px", "accel_time", "stop_time",
                "input_latency", "fall_recovery_time", "ground_flicker", "surface_on_inside_player",
                "surface_off_under_player", "destination_visible") if k in metrics]
    for start in range(0, len(numbers), 6):
        lines.append("   ".join(numbers[start:start + 6]))
    lines.append("green collision · amber switchable surface · blue must-see region · white ground path · cyan air "
                 "path · yellow apex · red respawn/unsafe")
    footer = Image.new("RGBA", (board.width, 18 * len(lines) + 12), (18, 24, 30, 255))
    fdraw = ImageDraw.Draw(footer)
    for index, line in enumerate(lines):
        fdraw.text((10, 6 + 18 * index), line, fill=(230, 235, 240, 255))
    out = Image.new("RGBA", (board.width, board.height + footer.height))
    out.paste(board, (0, 0))
    out.paste(footer, (0, board.height))
    buffer = io.BytesIO()
    out.convert("RGB").save(buffer, "PNG")
    return buffer.getvalue()


def assemble_video(out_dir: str | Path, *, fps: float) -> Path | None:
    frames_dir = Path(out_dir) / "video"
    if not frames_dir.is_dir() or not shutil.which("ffmpeg") or not any(frames_dir.glob("*.jpg")):
        return None
    target = Path(out_dir) / "playtest.mp4"
    result = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", f"{fps:g}", "-i",
                             str(frames_dir / "%05d.jpg"), "-pix_fmt", "yuv420p", "-vf", "scale=960:-2",
                             "-c:v", "libx264", "-crf", "26", str(target)], capture_output=True, text=True, timeout=180)
    return target if result.returncode == 0 and target.is_file() else None


def _project_name(project: Path) -> str:
    try:
        match = re.search(r'config/name="([^"]+)"', (project / "project.godot").read_text(encoding="utf-8"))
        return match.group(1) if match else ""
    except OSError:
        return ""


def _tail(text: str) -> str:
    return (text or "").strip()[-600:]
