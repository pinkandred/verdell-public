"""Driving Hyprland across the release that changed how it is driven.

Hyprland 0.56 replaced ``hyprctl dispatch <name> <args>`` with a Lua API. Both things Verdell asks the compositor for
— placing the Godot editor off-screen and focusing a window — go through one module, which tries the Lua form and
falls back to the older one. A refused request is printed on stdout with a zero exit status, so these tests pin that
the output, not the exit code, is what decides.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from verdell import godot, hypr


class FakeHyprctl:
    """Records every hyprctl call and answers as a chosen Hyprland version would."""

    def __init__(self, *, era: str = "lua", state: dict | None = None) -> None:
        self.era = era
        self.state = state or {}
        self.calls: list[list[str]] = []

    def __call__(self, args, *, check=False, timeout=None, capture_output=False, text=False):
        assert args[0] == "hyprctl"
        rest = args[1:]
        self.calls.append(rest)
        return subprocess.CompletedProcess(args, 0, self._answer(rest), "")

    def _answer(self, rest: list[str]) -> str:
        if len(rest) == 2 and rest[1] == "-j":
            return json.dumps(self.state.get(rest[0], []))
        lua = len(rest) >= 2 and rest[1].startswith("hl.")
        if rest[0] == "output":
            return "ok"
        if self.era == "lua":
            # 0.56: the Lua form works; the old dispatcher names are a syntax error.
            if lua:
                return "ok"
            return "error: [string \"return hl.dispatch(focuswindow address:0x1)\"]:1: ')' expected near 'address'"
        # Pre-0.56: Lua is just an unknown dispatcher, and the old form works.
        if lua:
            return "Invalid dispatcher, requested \"hl.dsp.focus\" does not exist."
        return "ok"

    def forms(self) -> list[str]:
        return [" ".join(call) for call in self.calls]


@pytest.fixture()
def monkeypatch_unit_pids(monkeypatch):
    """The editor's own process, without asking systemd about a unit that is not running here."""
    return lambda pids: monkeypatch.setattr(godot, "_unit_pids", pids)


@pytest.fixture()
def hyprland(monkeypatch):
    def install(era: str, state: dict | None = None) -> FakeHyprctl:
        fake = FakeHyprctl(era=era, state=state)
        monkeypatch.setattr(hypr, "RUNNER", fake)
        monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
        monkeypatch.setattr(hypr.shutil, "which", lambda name: f"/usr/bin/{name}")
        return fake
    return install


def test_the_lua_form_is_used_first_and_nothing_else_is_asked(hyprland):
    fake = hyprland("lua")
    assert hypr.focus_window("class:example-desktop") is True
    assert fake.forms() == ['dispatch hl.dsp.focus({window="class:example-desktop"})']
    assert hypr.move_window("0xabc", "4") is True
    assert fake.forms()[-1].startswith("eval hl.dispatch(hl.dsp.window.move(")
    assert "workspace = '4'" in fake.forms()[-1] and "follow = false" in fake.forms()[-1]
    assert hypr.rule_to_workspace("Melt\\ Garden", "7") is True
    assert fake.forms()[-1].startswith("eval hl.window_rule(")
    assert '"7 silent"' in fake.forms()[-1] and "no_initial_focus = true" in fake.forms()[-1]


def test_an_older_hyprland_is_asked_the_way_it_understands(hyprland):
    fake = hyprland("pre-0.56")
    assert hypr.focus_window("address:0xabc") is True
    assert fake.forms() == ['dispatch hl.dsp.focus({window="address:0xabc"})', "dispatch focuswindow address:0xabc"]
    # A selector Hyprland would not understand is never pasted into the Lua it is asked with.
    assert hypr.focus_window('address:0x1"}) os.execute("rm -rf /") --') is False
    assert hypr.move_window("0xabc", "4") is True
    assert fake.forms()[-1] == "dispatch movetoworkspacesilent 4,address:0xabc"
    assert hypr.rule_to_workspace("Melt", "7") is True
    assert fake.forms()[-1] == "keyword windowrulev2 workspace 7 silent,title:^(.*Melt.*)$"


def test_a_refusal_is_read_from_the_output_because_hyprctl_still_exits_zero(hyprland, monkeypatch):
    fake = hyprland("lua")

    def refuse_everything(args, **kwargs):
        fake.calls.append(list(args[1:]))
        return subprocess.CompletedProcess(args, 0, "error: no such window", "")

    monkeypatch.setattr(hypr, "RUNNER", refuse_everything)
    assert hypr.focus_window("class:nothing") is False
    # Both forms were tried before giving up, and neither was believed.
    assert len(fake.calls) == 2


def test_nothing_is_dispatched_for_a_selector_that_names_nothing(hyprland):
    fake = hyprland("lua")
    assert hypr.focus_window("") is False
    assert hypr.move_window("not-an-address", "4") is False
    assert hypr.move_window("0xabc", "") is False
    assert hypr.rule_to_workspace("", "4") is False
    assert fake.calls == []


def test_hyprland_that_cannot_be_reached_is_not_pretended_to_work(monkeypatch):
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(hypr.shutil, "which", lambda name: None)
    assert hypr.available() is False
    monkeypatch.setattr(hypr.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert hypr.available() is False

    def explode(*args, **kwargs):
        raise OSError("hyprctl is gone")

    monkeypatch.setattr(hypr, "RUNNER", explode)
    assert hypr.json_of("clients") is None
    assert hypr.clients() == []
    assert hypr.focus_window("class:x") is False


@pytest.mark.parametrize("era", ["lua", "pre-0.56"])
def test_the_godot_editor_is_placed_off_screen_and_focus_goes_back(hyprland, monkeypatch_unit_pids, era):
    """The editor opens on the studio output and Chris keeps the window he was using — on either Hyprland."""
    fake = hyprland(era, state={
        "monitors": [{"name": godot.STUDIO_OUTPUT, "activeWorkspace": {"name": "42"}}],
        "clients": [{"pid": 4242, "address": "0xed1", "workspace": {"name": "1"}}],
    })
    monkeypatch_unit_pids(lambda: {4242})
    godot._move_to_studio("/games/melt", restore_focus="0xc0ffee")
    forms = fake.forms()
    moves = [f for f in forms if "window.move" in f or "movetoworkspacesilent" in f]
    focuses = [f for f in forms if "focus" in f and "0xc0ffee" in f]
    # The Lua form is always tried first; what follows is what this compositor understands.
    assert moves[0].startswith("eval hl.dispatch(hl.dsp.window.move(") and "workspace = '42'" in moves[0]
    assert focuses[0] == 'dispatch hl.dsp.focus({window="address:0xc0ffee"})'
    if era == "lua":
        assert len(moves) == 1 and len(focuses) == 1, forms
    else:
        # 0.55 and older refuse the Lua form, so each request falls back once and then stops.
        assert moves == [moves[0], "dispatch movetoworkspacesilent 42,address:0xed1"], forms
        assert focuses == [focuses[0], "dispatch focuswindow address:0xc0ffee"], forms


def test_godot_stays_on_the_desktop_when_there_is_no_hyprland(monkeypatch, tmp_path):
    """Placement is an improvement, never a requirement: no compositor means the editor opens normally."""
    monkeypatch.setattr(hypr, "available", lambda: False)

    class Settings:
        def get(self, key, default=None):
            return ""

    service = godot.GodotService.__new__(godot.GodotService)
    service.app = type("App", (), {"settings": Settings()})()
    assert service._prepare_display(tmp_path) == "desktop"


def test_only_one_module_speaks_to_hyprland():
    """Two implementations of the same compatibility rule would drift; the call sites hold none."""
    from pathlib import Path
    root = Path(godot.__file__).parent
    offenders = [path.name for path in root.rglob("*.py")
                 if path.name != "hypr.py" and "hyprctl" in path.read_text(encoding="utf-8")]
    assert offenders == []


def test_a_title_with_regex_escapes_is_valid_lua(hyprland):
    """re.escape("Lantern Hop") is "Lantern\\ Hop"; pasted raw into a Lua string, Hyprland refused the rule."""
    import re
    fake = hyprland("lua")
    assert hypr.rule_to_workspace(re.escape('Lantern Hop "demo"'), "2") is True
    rule = fake.forms()[-1]
    assert 'title = ".*Lantern\\\\ Hop\\\\ \\"demo\\".*"' in rule


def test_the_godot_editor_is_not_called_off_screen_when_the_rule_fails(hyprland, tmp_path, monkeypatch):
    hyprland("lua", state={"monitors": [{"name": godot.STUDIO_OUTPUT, "activeWorkspace": {"name": "2"}}]})
    monkeypatch.setattr(hypr, "rule_to_workspace", lambda *a, **k: False)
    (tmp_path / "project.godot").write_text('config/name="Lantern Hop"\n')
    service = godot.GodotService(type("App", (), {"settings": type("S", (), {"get": staticmethod(lambda k: None)})()})())
    assert service._prepare_display(tmp_path) == "desktop"
