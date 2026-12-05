"""Google Images in a Firefox that is unmistakably Verdell's, never on Chris's screen, always cleaned up.

Recovered from old Verdell's ``echo_core/google_images.py``. What it does is unchanged: search Google Images in a
normal Firefox (never an automation browser, which Google blocks), capture the result grid, find the separate result
tiles in the pixels, number them for the model that looks, and cut the chosen ones out one at a time. The whole
screenshot is evidence of the search, never the reference.

How it does it changed, for Chris's sake, and each change was measured on this machine:

* **Its own Firefox, not a window in Chris's.** Old Verdell opened a window in Chris's own Firefox profile, so the
  research window lived inside his browser process and cleanup had to close windows by address and guess which
  processes were safe to signal. Here every search is a separate Firefox process with Verdell's own profile folder
  (``<data>/research/browser/profile``), ``--no-remote --new-instance`` so it can neither reach nor receive anything
  from Chris's Firefox, and ``--headless`` so it never has a window.
* **No desktop involvement at all.** Old Verdell moved the browser to an off-screen Hyprland output and captured it
  with ``grim``. On Hyprland 0.56 an unfocused window on a headless output is not repainted (the capture was the
  frame from the moment the window mapped); the only thing that made it repaint was the pointer being on that
  output, which trapped Chris's pointer on an invisible monitor for the length of the search and moved it whenever
  the output was added or removed. Firefox's own headless ``--screenshot`` renders the real page (Google's grid,
  loaded thumbnails) in about a second, with nothing on any screen.
* **Short-lived and accounted for.** Each search is one process that exits on its own after the capture. Verdell
  waits for it with a deadline; on timeout, cancellation or an error it stops it. It only ever signals a process
  whose command line names Verdell's research profile, so nothing else on the machine — whatever it is called — is
  touched. The profile persists so Google sees one ordinary returning browser.
* **Orphans are reaped.** A research browser left behind by a crash is found by its profile path and stopped when
  research next starts and when Verdell starts.

A Google access challenge is a failure, never something to bypass.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

log = logging.getLogger("verdell.research_browser")

SEARCH_URL = "https://www.google.com/search"
VIEWPORT = (2560, 1440)
#: The picture the model is shown: wide enough for the badges and source labels to be legible, small enough to send.
INSPECT_WIDTH = 1500
BADGE_COLOUR = (255, 0, 144)
#: One search: Firefox starts, loads Google Images, renders and exits. Measured at ~1-3 s; generous for a slow network.
SEARCH_TIMEOUT = 45.0

_USER_JS = """\
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.aboutwelcome.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("app.update.auto", false);
user_pref("media.autoplay.default", 5);
user_pref("browser.cache.disk.smart_size.enabled", false);
user_pref("browser.cache.disk.capacity", 51200);
"""


class ResearchUnavailable(RuntimeError):
    """Visual research cannot run on this machine right now (Firefox is not installed)."""


class _NoCapture(RuntimeError):
    """Firefox exited without writing the screenshot."""


class ResearchCancelled(RuntimeError):
    """The research was stopped (Chris cancelled, or the job ran out of time)."""


@dataclass(frozen=True, slots=True)
class Tile:
    """One result in the grid, as a rectangle of the full-resolution capture.

    ``index`` is the number drawn on the inspection copy. It is how the model names the picture it chose, and it is
    the only thing that has to survive the round trip, so nothing depends on the model reporting geometry.
    """

    index: int
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class GridCapture:
    query: str
    page_url: str
    screenshot: Path
    annotated: Path | None = None
    tiles: tuple[Tile, ...] = field(default_factory=tuple)

    def tile(self, index: int) -> Tile | None:
        return next((item for item in self.tiles if item.index == index), None)


def search_url(query: str) -> str:
    return f"{SEARCH_URL}?{urlencode({'tbm': 'isch', 'q': query})}"


def find_tiles(pixels, *, header_fraction: float = 0.065, max_tiles: int = 40) -> list[Tile]:
    """Locate the result thumbnails in a Google Images grid capture.

    Google lays the grid out in equal-width columns separated by gutters of flat page background, and stacks
    variable-height results inside each column. Both facts are visible in the pixels, and neither depends on the
    page's colours (light or dark theme):

    - a gutter column is the same colour all the way down; a column of results is not. This is measured against each
      column's own median, so no page background has to be known in advance.
    - the grid's columns are all one width. Anything markedly narrower or wider is furniture, not a column.
    - the page background is the colour of the gutters between the surviving columns, and gaps in that colour split
      each column into its separate results.

    Captions are excluded on purpose: a reference card wants the picture. A result cut off by the top of the body or
    the bottom of the viewport is a fragment and is skipped. The header band is Google's search bar; old Verdell's 15%
    band cut through complete results just below it, and the tabs and suggestion chips beneath the bar are too short
    to pass for results.
    """
    import numpy as np

    if pixels.ndim != 3 or pixels.shape[2] < 3:
        return []
    height, width, _ = pixels.shape
    top = int(height * header_fraction)
    body = pixels[top:, :, :3].astype(np.int16)
    if body.size == 0:
        return []

    down = np.median(body, axis=0)
    gutter = (np.abs(body - down).max(axis=2) <= 10).mean(axis=0) > 0.90

    runs: list[tuple[int, int]] = []
    start = None
    for x in range(width):
        if not gutter[x] and start is None:
            start = x
        elif gutter[x] and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, width))
    runs = [item for item in runs if item[1] - item[0] >= 40]
    if len(runs) < 3:
        return []
    typical = float(np.median([right - left for left, right in runs]))
    columns = [item for item in runs if abs((item[1] - item[0]) - typical) <= 0.2 * typical]
    # Fewer than three equal columns is not a result grid: a blocked page, a page still loading, or a layout this
    # does not understand.
    if len(columns) < 3:
        return []

    between = gutter.copy()
    between[: columns[0][0]] = False
    between[columns[-1][1]:] = False
    if not between.any():
        return []
    background = np.median(down[between], axis=0)

    minimum_height = max(60, height // 16)
    bottom = body.shape[0]
    found: list[tuple[int, int, int, int]] = []
    for left, right in columns:
        strip = body[:, left:right]
        ink = np.abs(strip - background).max(axis=2) > 12
        rows = ink.mean(axis=1) > 0.02
        opened = None
        for y in range(bottom):
            if rows[y] and opened is None:
                opened = y
            elif not rows[y] and opened is not None:
                found.append((left, right, opened, y))
                opened = None
        if opened is not None:
            found.append((left, right, opened, bottom))

    tiles: list[tuple[int, int, int, int]] = []
    for left, right, upper, lower in found:
        if lower - upper < minimum_height:
            continue
        if lower >= bottom - 3 or upper <= 1:
            continue
        block = body[upper:lower, left:right]
        if (np.abs(block - background).max(axis=2) > 12).mean() < 0.6:
            continue
        tiles.append((left, upper + top, right - left, lower - upper))

    tiles.sort(key=lambda item: (item[0], item[1]))
    return [Tile(index=number, x=x, y=y, width=w, height=h)
            for number, (x, y, w, h) in enumerate(tiles[:max_tiles], start=1)]


# ── images (Pillow) ──────────────────────────────────────────────────────────
def read_pixels(path: Path):
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"))


def annotate(source: Path, destination: Path, tiles, width: int = INSPECT_WIDTH) -> Path:
    """The numbered copy the model looks at: a pink badge with each tile's number in its corner, then resized."""
    from PIL import Image, ImageDraw, ImageFont

    with Image.open(source) as image:
        canvas = image.convert("RGB")
    scale = max(canvas.width / 1920, 0.4)
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default(size=int(34 * scale))
    except TypeError:  # Pillow without scalable default fonts
        font = ImageFont.load_default()
    pad = int(4 * scale)
    for tile in tiles:
        label = str(tile.index)
        box_w = int((20 * len(label) + 30) * scale)
        box_h = int(44 * scale)
        draw.rectangle([tile.x + pad, tile.y + pad, tile.x + pad + box_w, tile.y + pad + box_h], fill=BADGE_COLOUR)
        draw.text((tile.x + pad + int(8 * scale), tile.y + pad + int(3 * scale)), label, fill=(255, 255, 255), font=font)
    if canvas.width > width:
        canvas = canvas.resize((width, int(canvas.height * width / canvas.width)))
    destination.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(destination)
    return destination


def crop(source: Path, destination: Path, tile: Tile) -> Path:
    """Cut one chosen result out of the full-resolution capture."""
    from PIL import Image

    with Image.open(source) as image:
        cut = image.convert("RGB").crop((tile.x, tile.y, tile.x + tile.width, tile.y + tile.height))
    destination.parent.mkdir(parents=True, exist_ok=True)
    cut.save(destination)
    if not destination.exists() or destination.stat().st_size == 0:
        raise RuntimeError("cutting the selected result out of the capture produced no image")
    return destination


# ── process safety ───────────────────────────────────────────────────────────
def _cmdline(pid: int) -> list[bytes]:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return []


def owns_profile(pid: int, profile: Path) -> bool:
    """True only for a Firefox process started with exactly Verdell's research profile."""
    parts = _cmdline(pid)
    if not parts or "firefox" not in Path(parts[0].decode(errors="ignore")).name:
        return False
    target = str(profile).encode()
    return any(parts[i] == b"--profile" and i + 1 < len(parts) and parts[i + 1] == target for i in range(len(parts)))


def research_processes(profile: Path) -> list[int]:
    pids = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and owns_profile(int(entry.name), profile):
            pids.append(int(entry.name))
    return pids


def _written(path: Path) -> bool:
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1][:1] != "Z"
    except (OSError, IndexError):
        return False


def _signal(pid: int, sig: int) -> None:
    """Signal the session Verdell created for this browser, so Firefox's child processes go with it."""
    try:
        pgid = os.getpgid(pid)
        if pgid == pid:
            os.killpg(pgid, sig)
        else:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def stop_research_process(pid: int, profile: Path, *, grace: float = 5.0) -> bool:
    """Stop one research Firefox and its children. Refuses anything that is not Verdell's research profile."""
    if not owns_profile(pid, profile):
        return False
    _signal(pid, signal.SIGTERM)
    deadline = time.time() + grace
    while time.time() < deadline and _alive(pid):
        time.sleep(0.1)
    if _alive(pid) and owns_profile(pid, profile):
        _signal(pid, signal.SIGKILL)
        deadline = time.time() + 3
        while time.time() < deadline and _alive(pid):
            time.sleep(0.1)
    return True


def reap_orphans(root: Path) -> list[int]:
    """Stop research browsers an earlier run left behind. Identified by Verdell's profile path, nothing else."""
    profile = Path(root) / "profile"
    stopped = [pid for pid in research_processes(profile) if stop_research_process(pid, profile)]
    if stopped:
        log.info("stopped %d research browser process(es) left behind by an earlier run: %s", len(stopped), stopped)
    try:
        (Path(root) / "active.json").unlink()
    except OSError:
        pass
    return stopped


class FirefoxLauncher:
    """Starts one headless research Firefox. Separate so tests can stand in for the real browser."""

    def unavailable_reason(self) -> str:
        return "" if shutil.which("firefox") else "visual research needs Firefox, which is not installed"

    def start(self, *, profile: Path, url: str, screenshot: Path) -> subprocess.Popen:
        return subprocess.Popen(
            ["firefox", "--headless", "--no-remote", "--new-instance", "--profile", str(profile),
             "--window-size", f"{VIEWPORT[0]},{VIEWPORT[1]}", "--screenshot", str(screenshot), url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            env={**os.environ, "MOZ_HEADLESS": "1"})


# ── the browser ──────────────────────────────────────────────────────────────
class ResearchBrowser:
    """A research session: one short-lived isolated headless Firefox per search, and guaranteed cleanup."""

    def __init__(self, root: Path, *, launcher=None, cancel: threading.Event | None = None,
                 search_timeout: float = SEARCH_TIMEOUT) -> None:
        self.root = Path(root)
        self.profile = self.root / "profile"
        self.launcher = launcher or FirefoxLauncher()
        self.cancel = cancel or threading.Event()
        self.search_timeout = search_timeout
        self._live: list[subprocess.Popen] = []
        self._lock = threading.Lock()
        self._started = False
        self._stopped = False
        #: What the session did and what cleanup found, recorded with the proposal as provenance.
        self.report: dict = {"searches": 0, "browsers_started": 0, "browsers_exited": 0, "browsers_stopped": 0,
                             "orphans_reaped": [], "left_running": 0}

    def __enter__(self) -> "ResearchBrowser":
        try:
            self.start()
            return self
        except BaseException:
            self.stop()
            raise

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.stop()
        return False

    def start(self) -> None:
        reason = self.launcher.unavailable_reason()
        if reason:
            raise ResearchUnavailable(reason)
        self.root.mkdir(parents=True, exist_ok=True)
        self.report["orphans_reaped"] = reap_orphans(self.root)
        self.profile.mkdir(parents=True, exist_ok=True)
        fresh = not (self.profile / "times.json").exists()
        user_js = self.profile / "user.js"
        if not user_js.exists() or user_js.read_text() != _USER_JS:
            user_js.write_text(_USER_JS)
        self._started = True
        if fresh:
            self._warm_up()

    def _warm_up(self) -> None:
        """A profile's first visit to Google renders no screenshot (measured: Google sets its cookies and the page moves
        on mid-load; the second visit renders normally). Make that first visit once, before any real search."""
        blank = self.root / "warm-up.png"
        proc = self.launcher.start(profile=self.profile, url=search_url("pattern"), screenshot=blank)
        with self._lock:
            self._live.append(proc)
        self.report["browsers_started"] += 1
        deadline = time.time() + self.search_timeout
        try:
            while (proc.poll() is None or research_processes(self.profile)) and time.time() < deadline:
                if self.cancel.wait(0.1):
                    raise ResearchCancelled("visual research was stopped")
        finally:
            self._finish(proc, stop=proc.poll() is None)
            for pid in research_processes(self.profile):
                stop_research_process(pid, self.profile)
            blank.unlink(missing_ok=True)

    def stop(self) -> None:
        """Idempotent. Stops anything still running from this session, then anything with the research profile."""
        if self._stopped:
            return
        self._stopped = True
        with self._lock:
            live = list(self._live)
        for proc in live:
            self._finish(proc, stop=True)
        if self._started:
            for pid in research_processes(self.profile):
                if stop_research_process(pid, self.profile):
                    self.report["browsers_stopped"] += 1
            self.report["left_running"] = len(research_processes(self.profile))
        try:
            (self.root / "active.json").unlink()
        except OSError:
            pass

    def capture_grid(self, query: str, destination: Path) -> GridCapture:
        try:
            return self._capture_grid(query, destination)
        except _NoCapture:
            # Google occasionally moves a page on mid-load (a fresh cookie); one more visit renders it.
            return self._capture_grid(query, destination)

    def _capture_grid(self, query: str, destination: Path) -> GridCapture:
        cleaned = " ".join((query or "").split())
        if not cleaned:
            raise ValueError("a Google Images search needs words")
        if not self._started or self._stopped:
            raise RuntimeError("the research browser is not running")
        self._check_cancel()
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination.unlink()
        page = search_url(cleaned)
        proc = self.launcher.start(profile=self.profile, url=page, screenshot=destination)
        with self._lock:
            self._live.append(proc)
        self.report["browsers_started"] += 1
        self._record_active()
        try:
            deadline = time.time() + self.search_timeout
            # A new profile makes Firefox restart itself once: the launched process exits and a relaunched one (same
            # profile, not a child Verdell holds) takes the screenshot. Wait on the profile, not only the process.
            while proc.poll() is None or research_processes(self.profile):
                if self.cancel.wait(0.1):
                    raise ResearchCancelled("visual research was stopped")
                if time.time() > deadline:
                    raise RuntimeError(f"Google Images did not finish loading for “{cleaned}”")
        finally:
            self._finish(proc, stop=proc.poll() is None)
            if not _written(destination):
                for pid in research_processes(self.profile):
                    if stop_research_process(pid, self.profile):
                        self.report["browsers_stopped"] += 1
        self.report["searches"] += 1
        if not destination.exists() or destination.stat().st_size == 0:
            raise _NoCapture(f"the research browser produced no capture for “{cleaned}”")
        tiles = tuple(find_tiles(read_pixels(destination)))
        annotated = None
        if tiles:
            annotated = annotate(destination, destination.with_name(f"{destination.stem}-numbered.png"), tiles)
        else:
            # No grid at all is what an access challenge (or an empty result page) looks like in pixels.
            log.warning("no result grid in the capture for %r; this search contributes nothing", cleaned)
        return GridCapture(query=cleaned, page_url=page, screenshot=destination, annotated=annotated, tiles=tiles)

    def _finish(self, proc: subprocess.Popen, *, stop: bool) -> None:
        with self._lock:
            if proc not in self._live:
                return
            self._live.remove(proc)
        if stop and proc.poll() is None:
            if not stop_research_process(proc.pid, self.profile):
                # Its command line is not readable as ours: only the process object Verdell created is signalled.
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self.report["browsers_stopped"] += 1
        else:
            self.report["browsers_exited"] += 1
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        self._record_active()

    def _record_active(self) -> None:
        try:
            with self._lock:
                pids = [p.pid for p in self._live if p.poll() is None]
            (self.root / "active.json").write_text(json.dumps({"pids": pids, "profile": str(self.profile),
                                                              "at": time.time()}))
        except OSError:
            pass

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise ResearchCancelled("visual research was stopped")
