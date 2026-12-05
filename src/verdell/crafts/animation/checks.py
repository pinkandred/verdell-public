"""Measurements on a source clip for mocap: the clip rules, read from the pixels.

One figure on a plain light background, filmed by a locked side camera, is what makes these measurable: whatever
differs from the background is the figure or what it holds.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

WIDTH = 480
#: How far a pixel must differ from the background (grey levels) to belong to the figure.
FIGURE = 25
MIN_FPS = 24.0
#: A foot that stays on the floor and travels further than this share of the figure's height has slid.
SLIDE_SHARE = 0.12
#: The figure's height in the world, to put a slide in centimetres. Approximate: the caller may give the real one.
FIGURE_CM = 165.0


def frames_of(video: Path) -> tuple[np.ndarray, float, int]:
    """Every frame as grey at :data:`WIDTH`, the frame rate, and the source width."""
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,avg_frame_rate",
         "-of", "json", str(video)], check=True, capture_output=True, text=True, timeout=120).stdout)["streams"][0]
    top, bottom = probe["avg_frame_rate"].split("/")
    height = max(2, round(probe["height"] * WIDTH / probe["width"] / 2) * 2)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={WIDTH}:{height}", "-pix_fmt",
                          "gray", "-f", "rawvideo", "-"], check=True, capture_output=True, timeout=600).stdout
    count = len(raw) // (WIDTH * height)
    frames = np.frombuffer(raw[:count * WIDTH * height], np.uint8).reshape(count, height, WIDTH).astype(np.int16)
    return frames, float(top) / float(bottom or 1), int(probe["width"])


def _ranges(numbers: list[int]) -> str:
    out, start = [], None
    for i, n in enumerate(numbers):
        start = n if start is None else start
        if i + 1 == len(numbers) or numbers[i + 1] != n + 1:
            out.append(str(n) if start == n else f"{start}-{n}")
            start = None
    return ", ".join(out)


def _feet(figure: np.ndarray, floor: int, size: int) -> list[tuple[float, int]]:
    """``(centre column, lowest row)`` of each separate shape touching the strip just above the floor."""
    top, bottom = max(0, floor - max(3, size // 16)), min(figure.shape[0], floor + max(3, size // 25))
    band = figure[top:bottom]
    columns = np.flatnonzero(band.any(axis=0))
    if not columns.size:
        return []
    feet = []
    for run in np.split(columns, np.flatnonzero(np.diff(columns) > 3) + 1):
        if run.size < 4:
            continue
        rows = np.flatnonzero(band[:, run[0]:run[-1] + 1].any(axis=1))
        feet.append(((float(run[0]) + float(run[-1])) / 2, top + int(rows[-1])))
    return feet


def slides(figure: np.ndarray, scale: float, figure_cm: float) -> list[dict]:
    """Stretches where a foot stays down and keeps travelling one way."""
    rows = np.flatnonzero(figure[0].any(axis=1))
    if not rows.size:
        return []
    floor, size = int(rows[-1]), int(rows[-1] - rows[0] + 1)
    on_floor = max(2, size // 50)
    chains: list[dict] = []
    done: list[dict] = []
    for number in range(len(figure)):
        feet = [(x, y) for x, y in _feet(figure[number], floor, size) if y >= floor - on_floor]
        alive = []
        for x, y in feet:
            near = min(chains, key=lambda c: abs(c["x"] - x), default=None)
            if near is not None and abs(near["x"] - x) < size * 0.12:
                chains.remove(near)
                step = x - near["x"]
                moving = abs(step) > size * 0.006
                if moving and (near["travel"] == 0 or step * near["travel"] > 0):
                    alive.append({**near, "x": x, "travel": near["travel"] + step, "end": number,
                                  "start": near["start"] if near["travel"] else number - 1, "still": 0})
                    continue
                if not moving and near["still"] < 1:
                    alive.append({**near, "x": x, "still": near["still"] + 1})
                    continue
                done.append(near)
            alive.append({"x": x, "travel": 0.0, "start": number, "end": number, "still": 0})
        done += chains
        chains = alive
    out = []
    for chain in done + chains:
        if abs(chain["travel"]) >= size * SLIDE_SHARE:
            out.append({"from_frame": chain["start"], "to_frame": chain["end"],
                        "pixels": round(abs(chain["travel"]) * scale),
                        "about_cm": round(abs(chain["travel"]) / size * figure_cm)})
    return sorted(out, key=lambda s: s["from_frame"])


def clip_checks(video: Path, *, figure_cm: float = FIGURE_CM) -> list[dict]:
    """Each clip rule that can be measured, as ``{check, ok, found}``."""
    frames, fps, source_width = frames_of(video)
    h, w = frames.shape[1:]
    corner = (slice(0, h // 8), slice(0, w // 8)), (slice(0, h // 8), slice(-w // 8, None))
    drift = max(float(np.abs(frames[(slice(None), *c)] - frames[(0, *c)]).mean(axis=(1, 2)).max()) for c in corner)
    first_corner = np.concatenate([frames[(0, *c)].ravel() for c in corner])
    level, spread = float(np.median(first_corner)), float(first_corner.std())
    backdrop = np.full((h, w), level)
    figure = np.abs(frames - backdrop) > FIGURE
    edges = {"top": figure[:, :2, :], "left": figure[:, :, :2], "right": figure[:, :, -2:]}
    touching = {side: [int(n) for n in np.flatnonzero(area.any(axis=(1, 2)))] for side, area in edges.items()}
    cut = [f"{side} edge in frames {_ranges(numbers)}" for side, numbers in touching.items() if numbers]
    found = slides(figure, source_width / w, figure_cm)
    first, last = figure[0], figure[-1]
    union = float((first | last).sum()) or 1.0
    match = float((first & last).sum()) / union
    return [
        {"check": "frame rate at least 24 fps", "ok": fps >= MIN_FPS - 0.1, "found": f"{fps:.1f} fps, "
         f"{len(frames)} frames"},
        {"check": "locked camera", "ok": drift < 4.0, "found": f"top corners change by up to {drift:.1f} grey levels"},
        {"check": "plain light background", "ok": level > 140 and spread < 12,
         "found": f"corner grey {level:.0f}, spread {spread:.1f}"},
        {"check": "whole figure and blade in frame", "ok": not cut, "found": "; ".join(cut) or "never touches an edge"},
        {"check": "feet do not slide", "ok": not found, "found": "; ".join(
            f"a foot stays down and travels {s['pixels']} px (about {s['about_cm']} cm) in frames "
            f"{s['from_frame']}-{s['to_frame']}" for s in found) + " (a very low step measures the same: look at those frames)" if found
         else "no foot travels while down"},
        {"check": "ends in the starting pose", "ok": match > 0.9, "found": f"first and last silhouettes overlap "
         f"{match:.2f}"},
    ]


def measurements(video: Path) -> str:
    """The clip rules as lines for a reviewer, when the clip is the kind they can be measured on; else empty."""
    results = clip_checks(video)
    if not next(r for r in results if r["check"] == "plain light background")["ok"]:
        return ""
    return ("Measured from every frame of this clip (frame numbers start at 0):\n"
            + "\n".join(f"- {'PASS' if r['ok'] else 'FAIL'} {r['check']}: {r['found']}" for r in results))


def foot_closeups(video: Path, folder: Path, stem: str, limit: int = 3) -> list[tuple[Path, str]]:
    """Every single frame of each stretch where a foot may be sliding, cropped to the floor, so it can be looked at."""
    frames, _, source_width = frames_of(video)
    h, w = frames.shape[1:]
    level = float(np.median(frames[0, : h // 8, : w // 8]))
    figure = np.abs(frames - level) > FIGURE
    rows = np.flatnonzero(figure[0].any(axis=1))
    if not rows.size:
        return []
    floor, size = int(rows[-1]), int(rows[-1] - rows[0] + 1)
    # Crop the bottom third of the figure, as shares of the height so any source size works.
    top, bottom = max(0.0, (floor - size * 0.3) / h), min(1.0, (floor + size * 0.06) / h)
    out = []
    for number, slide in enumerate(slides(figure, source_width / w, FIGURE_CM)[:limit], 1):
        first = max(0, slide["from_frame"] - 1)
        last = min(len(frames) - 1, slide["to_frame"] + 1, first + 15)
        count = last - first + 1
        target = folder / f"{stem}-feet-{number}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
                        f"select='between(n\\,{first}\\,{last})',crop=iw:ih*{bottom - top:.4f}:0:ih*{top:.4f},"
                        f"scale=640:-2,tile=2x{-(-count // 2)}:padding=4", "-frames:v", "1", "-q:v", "3", str(target)],
                       check=True, capture_output=True, timeout=300)
        out.append((target, f"every frame from {first} to {last}, feet and floor only, read left to right then down: "
                            "a foot that moves sideways while it stays on the floor line is sliding"))
    return out
