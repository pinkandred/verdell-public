"""Stand-ins for crystallization's outside world: a Google Images grid, a research browser, a fake Firefox."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from verdell.creative.research_browser import GridCapture, annotate, find_tiles, read_pixels

COLOURS = [(220, 40, 120), (30, 200, 180), (240, 190, 40), (90, 60, 200), (20, 20, 30), (200, 90, 30)]


def grid_image(path: Path, *, columns: int = 4, rows: int = 3, background=(255, 255, 255)) -> Path:
    """A Google-Images-shaped page: a header, equal columns with gutters, results of varying height."""
    from PIL import Image, ImageDraw

    width, height = 1280, 900
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, width, 50], fill=(240, 240, 240))
    column_width, gutter = 280, 30
    for c in range(columns):
        x = 20 + c * (column_width + gutter)
        y = 90
        for r in range(rows):
            h = 160 + ((c + r) % 3) * 40
            draw.rectangle([x, y, x + column_width, y + h], fill=COLOURS[(c * rows + r) % len(COLOURS)])
            y += h + 40
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


class FakeBrowser:
    """Context manager with ``capture_grid``: writes a synthetic grid per query, like the real browser does."""

    def __init__(self, cancel=None, *, fail_on: str = "") -> None:
        self.cancel = cancel
        self.fail_on = fail_on
        self.queries: list[str] = []
        self.started = self.stopped = False

    def __call__(self, cancel):
        self.cancel = cancel
        return self

    def __enter__(self):
        self.started = True
        return self

    def __exit__(self, *exc):
        self.stopped = True
        return False

    def capture_grid(self, query: str, destination: Path) -> GridCapture:
        if self.fail_on and self.fail_on in query:
            raise RuntimeError("simulated research failure")
        self.queries.append(query)
        grid_image(destination)
        tiles = tuple(find_tiles(read_pixels(destination)))
        annotated = annotate(destination, destination.with_name(destination.stem + "-numbered.png"), tiles)
        return GridCapture(query=query, page_url=f"https://www.google.com/search?tbm=isch&q={query}",
                           screenshot=destination, annotated=annotated, tiles=tiles)


def fake_firefox(bin_dir: Path) -> Path:
    """An executable named ``firefox`` (the Python interpreter under that name) that sleeps, for process-safety tests."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / "firefox"
    if not target.exists():
        os.symlink(sys.executable, target)
    return target


def start_fake_firefox(executable: Path, profile: Path, seconds: float = 30) -> subprocess.Popen:
    return subprocess.Popen([str(executable), "-c", f"import time; time.sleep({seconds})", "--profile", str(profile)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
