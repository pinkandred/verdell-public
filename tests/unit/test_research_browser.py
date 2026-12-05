"""The research browser: finds the grid, numbers it, cuts out picks, and never touches anything that is not its own."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from tests.creative_doubles import fake_firefox, grid_image, start_fake_firefox
from verdell.creative.research_browser import (
    ResearchBrowser, ResearchCancelled, ResearchUnavailable, crop, find_tiles, owns_profile, read_pixels,
    reap_orphans, research_processes, search_url, stop_research_process,
)


def test_find_tiles_locates_every_result_and_no_header_or_gutter(tmp_path):
    tiles = find_tiles(read_pixels(grid_image(tmp_path / "grid.png")))
    assert len(tiles) == 12
    assert all(t.y > 50 for t in tiles)
    assert len({(t.x, t.y) for t in tiles}) == 12
    assert [t.index for t in tiles] == list(range(1, 13))


def test_dark_theme_grids_are_read_the_same_way(tmp_path):
    tiles = find_tiles(read_pixels(grid_image(tmp_path / "dark.png", background=(32, 33, 36))))
    assert len(tiles) >= 10


def test_a_picture_that_is_not_a_grid_yields_nothing(tmp_path):
    from PIL import Image

    path = tmp_path / "blank.png"
    Image.new("RGB", (800, 600), (250, 250, 250)).save(path)
    assert find_tiles(read_pixels(path)) == []


def test_a_cut_out_is_the_chosen_result_not_the_screenshot(tmp_path):
    grid = grid_image(tmp_path / "grid.png")
    tile = find_tiles(read_pixels(grid))[0]
    cut = crop(grid, tmp_path / "cut.png", tile)
    pixels = read_pixels(cut)
    assert pixels.shape[:2] == (tile.height, tile.width)
    assert tuple(pixels[tile.height // 2, tile.width // 2]) != (255, 255, 255)


def test_search_url_is_google_images():
    assert search_url("oil wheel projection").startswith("https://www.google.com/search?tbm=isch&q=oil+wheel")


class ScreenshotLauncher:
    """Stands in for headless Firefox: a real child process that writes the screenshot and exits."""

    def __init__(self, *, sleep: float = 0.0, write: bool = True) -> None:
        self.sleep, self.write, self.started = sleep, write, []

    def unavailable_reason(self) -> str:
        return ""

    def start(self, *, profile: Path, url: str, screenshot: Path):
        import subprocess
        import sys

        script = (f"import time; time.sleep({self.sleep});"
                  + (f"from tests.creative_doubles import grid_image; from pathlib import Path; "
                     f"grid_image(Path({str(screenshot)!r}))" if self.write else ""))
        proc = subprocess.Popen([sys.executable, "-c", script], cwd=str(Path(__file__).resolve().parents[2]),
                                start_new_session=True)
        self.started.append(proc)
        return proc


def test_each_search_is_one_short_lived_browser_and_nothing_is_left_running(tmp_path):
    launcher = ScreenshotLauncher()
    (tmp_path / "rb" / "profile").mkdir(parents=True)
    (tmp_path / "rb" / "profile" / "times.json").write_text("{}")
    with ResearchBrowser(tmp_path / "rb", launcher=launcher) as browser:
        one = browser.capture_grid("barnacle hull", tmp_path / "g" / "one.png")
        two = browser.capture_grid("lichen basalt", tmp_path / "g" / "two.png")
    assert len(one.tiles) == 12 and one.annotated and one.annotated.exists()
    assert two.query == "lichen basalt"
    assert all(p.poll() is not None for p in launcher.started)
    assert browser.report["searches"] == 2
    assert browser.report["left_running"] == 0
    assert not (tmp_path / "rb" / "active.json").exists()


def test_cancellation_stops_the_running_browser(tmp_path):
    launcher = ScreenshotLauncher(sleep=20)
    (tmp_path / "rb" / "profile").mkdir(parents=True)
    (tmp_path / "rb" / "profile" / "times.json").write_text("{}")
    cancel = threading.Event()
    browser = ResearchBrowser(tmp_path / "rb", launcher=launcher, cancel=cancel)
    browser.start()
    threading.Timer(0.3, cancel.set).start()
    started = time.time()
    with pytest.raises(ResearchCancelled):
        browser.capture_grid("slow page", tmp_path / "slow.png")
    browser.stop()
    assert time.time() - started < 10
    assert all(p.poll() is not None for p in launcher.started)
    assert browser.report["browsers_stopped"] >= 1


def test_a_page_that_never_loads_times_out_and_is_stopped(tmp_path):
    launcher = ScreenshotLauncher(sleep=20)
    (tmp_path / "rb" / "profile").mkdir(parents=True)
    (tmp_path / "rb" / "profile" / "times.json").write_text("{}")
    browser = ResearchBrowser(tmp_path / "rb", launcher=launcher, search_timeout=0.5)
    with pytest.raises(RuntimeError, match="did not finish loading"):
        with browser:
            browser.capture_grid("never", tmp_path / "never.png")
    assert all(p.poll() is not None for p in launcher.started)


def test_an_error_inside_research_still_cleans_up(tmp_path):
    launcher = ScreenshotLauncher(sleep=20)
    (tmp_path / "rb" / "profile").mkdir(parents=True)
    (tmp_path / "rb" / "profile" / "times.json").write_text("{}")
    browser = ResearchBrowser(tmp_path / "rb", launcher=launcher)
    with pytest.raises(ValueError, match="boom"):
        with browser:
            proc = launcher.start(profile=browser.profile, url="x", screenshot=tmp_path / "x.png")
            browser._live.append(proc)
            raise ValueError("boom")
    assert all(p.poll() is not None for p in launcher.started)


def test_no_firefox_means_research_is_unavailable_not_a_crash(tmp_path):
    class Missing(ScreenshotLauncher):
        def unavailable_reason(self) -> str:
            return "visual research needs Firefox, which is not installed"

    with pytest.raises(ResearchUnavailable):
        with ResearchBrowser(tmp_path / "rb", launcher=Missing()):
            pass


def test_only_verdells_research_profile_is_ever_signalled(tmp_path):
    firefox = fake_firefox(tmp_path / "bin")
    ours = tmp_path / "research" / "profile"
    personal = tmp_path / "home" / ".mozilla" / "firefox" / "chris.default"
    ours.mkdir(parents=True)
    personal.mkdir(parents=True)
    research = start_fake_firefox(firefox, ours)
    chris = start_fake_firefox(firefox, personal)
    try:
        time.sleep(0.3)
        assert owns_profile(research.pid, ours)
        assert not owns_profile(chris.pid, ours)
        assert research_processes(ours) == [research.pid]
        assert stop_research_process(chris.pid, ours) is False
        assert chris.poll() is None
        assert reap_orphans(tmp_path / "research") == [research.pid]
        research.wait(timeout=5)
        assert research.poll() is not None
        assert chris.poll() is None, "Chris's own Firefox must never be touched"
    finally:
        for proc in (research, chris):
            if proc.poll() is None:
                proc.kill()
                proc.wait()
