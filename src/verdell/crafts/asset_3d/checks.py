"""Before a 3D asset is made: the concept picture, the licence and the spend."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

APPROVING = ("A+", "A", "A-")


def _result(check, ok, found):
    return {"check": check, "ok": bool(ok), "found": found}


def white_background(image: Path) -> dict:
    """A concept for image-to-3D stands alone on plain white: the outer border must be near white all round."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(image), "-vf", "scale=256:256", "-pix_fmt", "gray",
                          "-f", "rawvideo", "-"], check=True, capture_output=True, timeout=120).stdout
    grey = np.frombuffer(raw[: 256 * 256], np.uint8).reshape(256, 256)
    border = np.concatenate([grey[:6].ravel(), grey[-6:].ravel(), grey[:, :6].ravel(), grey[:, -6:].ravel()])
    share = float((border > 235).mean())
    return _result("concept on plain white", share > 0.97, f"{share:.0%} of the border is white")


def no_barred_source(sources, nogen_paths) -> dict:
    """Nothing barred from generators (the project's nogen_paths, anything tagged NoAI) may feed one."""
    banned = [str(p).lower() for p in nogen_paths or []] + ["noai"]
    hits = [str(s) for s in sources or [] if any(b in str(s).lower() for b in banned)]
    return _result("licensing guard", not hits, "nothing barred" if not hits else
                   f"do not send to a generator: {', '.join(hits)}")


def spend_gate(concept_grade: str) -> dict:
    """No image-to-3D spend without an A-grade concept. Passing this is not leave to spend: spending stays the director's."""
    return _result("A-grade concept before any spend", concept_grade in APPROVING,
                   f"the concept is graded {concept_grade}" if concept_grade else "the concept has no grade")


def asset_checks(*, image: Path, sources=(), concept_grade: str = "", nogen_paths=()) -> list[dict]:
    return [white_background(image), no_barred_source([str(image), *sources], nogen_paths), spend_gate(concept_grade)]
