"""Chris's screen and active uploaded content: rules enforced at the tool gate, not by prompt wording."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from verdell.collective import Capability as C
from verdell.collective import ToolPolicy
from verdell.lab.craft_scope import CONSULT
from verdell.runtime.bridge import BRIDGE, ExecutionBinding
from verdell.artifacts.models import ArtifactContract
from verdell.screen import visible_effect

from .test_agent_room import room  # noqa: F401
from .test_lab_api import _git, _turns, lab  # noqa: F401
from .test_materials import upload
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

PAGE = (b"<!doctype html><html><body style='margin:0;background:#ffffff'><p id=x>static</p>"
        b"<script>document.body.style.background='rgb(255,0,0)'</script></body></html>")


@pytest.mark.parametrize("command,visible", [
    ("godot --path .", True), ("timeout 20 godot --path . --quit-after 90", True),
    ("godot --headless --path . --script res://tests/run_tests.gd", False), ("godot --version", False),
    ("grim /tmp/shot.png", True), ("hyprctl activewindow -j", False), ("hyprctl dispatch exec kitty", True),
    ("chromium --headless=new --screenshot a.png index.html", False), ("chromium index.html", True),
    ("npx playwright test --headed", True), ("ls && firefox index.html", True), ("npm run build", False),
    ("nohup env DISPLAY=:0 godot --path . &", True), ("blender -b scene.blend -a", False),
    ("command -v godot || true; pgrep -af 'godot|Xvfb|weston' || true", False), ("echo $(godot --path .)", True),
])
def test_what_would_reach_chriss_screen(command, visible):
    assert bool(visible_effect(command)) is visible


@pytest.fixture(autouse=True)
def no_desktop(monkeypatch):
    """Tests never reach the real compositor: no Hyprland unless a test installs a fake one."""
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)


def bound(project, execution_id, member_id, capabilities=CONSULT, workspace=None, origin="desktop"):
    binding = ExecutionBinding(
        execution_id=execution_id, project_id=project.id, member_id=member_id, session_id=f"s-{execution_id}",
        segment_seq=1, route_snapshot={}, workspace=Path(workspace or project.folder),
        tool_policy=ToolPolicy("t", frozenset(capabilities)), contract=ArtifactContract(purpose="t"), palette=(),
        reference_artifact_ids=(), handoff_id="", services=project.app, origin=origin)
    BRIDGE.bind(binding)
    return binding


def gate(binding, tool, **args):
    return BRIDGE.check_tool_call(tool, args, task_id=binding.execution_id)


@pytest.fixture()
def gated():
    saved = dict(BRIDGE.command_args), BRIDGE.dangerous_command
    BRIDGE.command_args.update({"terminal": "command"})
    yield
    BRIDGE.command_args.clear(); BRIDGE.command_args.update(saved[0]); BRIDGE.dangerous_command = saved[1]


def show_turn(project, text="show me the jump working", **extra):
    project.runtime.edits.append(lambda f: "Shown: it runs.")
    project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text, **extra})
    launch = project.runtime.launches[-1]
    return launch


def test_a_visible_window_is_asked_for_first_and_never_opens_silently(crew, gated):
    launch = show_turn(crew)
    binding = bound(crew, launch["execution_id"], launch["member_id"], {C.TERMINAL})
    held = gate(binding, "terminal", command="godot --path . --position 900,80")
    assert held.startswith("Waiting on Chris") and "open a window on your screen" in held
    item = next(i for i in crew.app.attention.open_items() if (i.payload or {}).get("visible"))
    assert "would open a window on your screen" in item.title and "Heads-up" in item.detail
    assert gate(binding, "terminal", command="godot --headless --path . --quit-after 90") is None  # off-screen is fine
    crew.app.work.respond(item.id, "approve")
    assert gate(binding, "terminal", command="godot --path . --position 900,80") is None
    assert gate(binding, "terminal", command="grim -g '900,80 640x360' shot.png") is None  # the same allowance


def test_from_a_phone_a_visible_window_is_refused_and_chris_is_told(crew, gated):
    launch = show_turn(crew, client="mobile")
    assert _turns(crew)[-1]["context"]["client"] == "mobile" and launch["origin"] == "mobile"
    binding = bound(crew, launch["execution_id"], launch["member_id"], {C.TERMINAL}, origin=launch["origin"])
    refused = gate(binding, "terminal", command="godot --path .")
    assert refused.startswith("Refused") and "not at the desktop" in refused and "off-screen" in refused
    told = [i for i in crew.app.attention.open_items() if (i.payload or {}).get("visible")]
    assert len(told) == 1 and "Only if you are at the workstation" in told[0].detail  # never assumed, never silent


def test_what_the_work_started_is_closed_when_it_ends(crew, tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    fake = folder / "godot"  # stands in for a windowed game: a program called godot, run without --headless
    shutil.copy(shutil.which("sleep"), fake)
    since = time.time()
    window = subprocess.Popen([str(fake), "60"], cwd=folder)
    server = subprocess.Popen(["sleep", "60"], cwd=folder)
    elsewhere = subprocess.Popen(["sleep", "60"], cwd=tmp_path)
    try:
        time.sleep(0.3)
        closed = crew.app.screen.settle("exe_x", since=since, folders=[folder])  # windows only
        assert window.wait(timeout=5) is not None and server.poll() is None
        closed += crew.app.screen.settle("exe_x", since=since, folders=[folder], all_processes=True)  # Show Me
        assert server.wait(timeout=5) is not None and elsewhere.poll() is None
        assert "sleep" in closed
    finally:
        for proc in (window, server, elsewhere):
            proc.kill()


def test_uploaded_active_content_is_read_not_run(crew, gated):
    page = upload(crew, PAGE, "prototype.html", "text/html")
    launch = show_turn(crew, "Iris, what do you think of the prototype?", materials=[page["id"]])
    binding = bound(crew, launch["execution_id"], launch["member_id"], {C.TERMINAL, C.WORKSPACE_READ})
    copy = crew.app.materials.materialize(page["id"])
    assert gate(binding, "terminal", command=f"cat '{copy}'") is None
    assert gate(binding, "terminal", command=f"grep -n script '{copy}' | head") is None
    for command in (f"node '{copy}'", f"python3 '{copy}'", f"bash '{copy}'", f"chromium --headless '{copy}'",
                    f"cat '{copy}' | sh", f"xdg-open '{copy}'"):
        assert gate(binding, "terminal", command=command).startswith("Refused"), command
    assert gate(binding, "browser_navigate", url=f"file://{copy}").startswith("Refused")
    assert gate(binding, "browser_navigate", url="data:text/html,<script>alert(1)</script>").startswith("Refused")
    assert gate(binding, "browser_navigate", url="javascript:alert(1)").startswith("Refused")
    # A copy in the workspace is recognised by its bytes, whatever it is called.
    twin = crew.folder / "renamed.html"
    shutil.copyfile(copy, twin)
    assert gate(binding, "browser_navigate", url=f"file://{twin}").startswith("Refused")
    assert gate(binding, "terminal", command=f"chromium '{twin}'").startswith("Refused")
    # The project's own pages, Verdell's sandboxed content URL and the web stay open.
    (crew.folder / "index.html").write_text("<html>the project's own page</html>")
    assert gate(binding, "browser_navigate", url=f"file://{crew.folder / 'index.html'}") is None
    assert gate(binding, "browser_navigate", url=f"http://127.0.0.1:17661{page['urls']['content']}") is None
    assert gate(binding, "browser_navigate", url="https://example.com") is None
    # Chris can trust one material explicitly; only then may its copies be opened.
    crew.client.patch(f"/v1/materials/{page['id']}", json={"access": {"scope": "project", "trust": {"scripts": True}}})
    assert gate(binding, "browser_navigate", url=f"file://{twin}") is None


@pytest.mark.skipif(not shutil.which("chromium"), reason="needs headless chromium")
def test_the_sandboxed_renderer_keeps_scripts_and_network_off_unless_trusted(crew):
    from PIL import Image
    page = upload(crew, PAGE, "prototype.html", "text/html")
    launch = show_turn(crew, "Iris, what do you think of the prototype?", materials=[page["id"]])
    binding = bound(crew, launch["execution_id"], launch["member_id"], CONSULT)
    shot = crew.app.materials.render(binding, page["id"], width=400, height=300)
    assert shot["scripts"] is False and shot["network"] is False and shot["image"].startswith("MEDIA:")
    assert Image.open(shot["image"].removeprefix("MEDIA:")).convert("RGB").getpixel((200, 250)) == (255, 255, 255)  # the script did not run
    path = shot["image"].removeprefix("MEDIA:")
    assert any(r.path == Path(path).parent for r in binding.roots)  # the agent may look at it
    filed = crew.client.get(f"/v1/materials/{shot['material']['id']}").json()
    assert filed["role"] == "working" and "scripts off" in filed["note"] and filed["family"] == "image"
    crew.client.patch(f"/v1/materials/{page['id']}", json={"access": {"scope": "project", "trust": {"scripts": True}}})
    trusted = crew.app.materials.render(binding, page["id"], width=400, height=300)
    assert trusted["scripts"] is True
    assert Image.open(trusted["image"].removeprefix("MEDIA:")).convert("RGB").getpixel((200, 250)) == (255, 0, 0)
    with pytest.raises(ValueError, match="Only HTML pages and SVG"):
        crew.app.materials.render(binding, upload(crew, b"%PDF-1.7\n", "spec.pdf", "application/pdf")["id"])


def test_uploads_stream_into_the_store_and_stop_at_the_limit(lab, monkeypatch):
    big = os.urandom(3_000_000)
    card = upload(lab, big, "capture.webm", "video/webm")
    assert card["size"] == len(big)
    assert lab.client.get(card["urls"]["content"]).content == big
    assert not list((lab.app.data_dir / "content" / "incoming").iterdir())  # nothing left behind
    import verdell.application.materials_http as H
    import verdell.materials.service as M
    monkeypatch.setattr(H, "MAX_BYTES", 1_000_000)
    monkeypatch.setattr(M, "MAX_BYTES", 1_000_000)
    too_big = lab.client.post(f"/v1/projects/{lab.id}/materials", content=big, params={"name": "huge.bin"})
    assert too_big.status_code == 413
    form = lab.client.post(f"/v1/projects/{lab.id}/materials", files={"file": ("huge.bin", big, "application/octet-stream")})
    assert form.status_code == 413
    assert not list((lab.app.data_dir / "content" / "incoming").iterdir())


def test_a_game_window_goes_to_verdells_off_screen_display_without_asking(crew, gated, monkeypatch):
    from verdell import hypr
    from tests.unit.test_hypr_compat import FakeHyprctl
    fake = FakeHyprctl(era="lua", state={"monitors": [{"name": "DP-1", "activeWorkspace": {"name": "1"}},
                                                      {"name": "VERDELL-STUDIO", "activeWorkspace": {"name": "9"}}]})
    monkeypatch.setattr(hypr, "RUNNER", fake)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    (crew.folder / "project.godot").write_text('[application]\nconfig/name="Lantern Hop"\n')
    launch = show_turn(crew, client="mobile")  # even from a phone: nothing reaches Chris's screen
    binding = bound(crew, launch["execution_id"], launch["member_id"], {C.TERMINAL}, origin=launch["origin"])
    assert gate(binding, "terminal", command="godot --path . --quit-after 120 &") is None
    assert any("Lantern" in f and "workspace = \"9 silent\"" in f and "no_initial_focus = true" in f for f in fake.forms())
    assert any("class = \".*Lantern" in f for f in fake.forms())  # matched by class, set before the title
    assert gate(binding, "terminal", command="grim -o VERDELL-STUDIO shot.png") is None
    assert gate(binding, "terminal", command="grim shot.png").startswith("Refused")  # the real screen is not the display
    assert gate(binding, "terminal", command="grim -g '0,0 800x600' -o VERDELL-STUDIO s.png").startswith("Refused")
    asked = [i.payload["command"] for i in crew.app.attention.open_items() if (i.payload or {}).get("visible")]
    assert asked == ["grim shot.png"]  # only the real screen is ever a question; the game window never was
