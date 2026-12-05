"""Driving Hyprland, across the release that changed how it is driven.

Verdell asks the compositor to put an editor it opens (Godot, Unreal) on its off-screen output and leave Chris's focus
where it was (:mod:`verdell.godot`, :mod:`verdell.unreal`). That goes through this module, so there is one place that
knows how Hyprland is spoken to.

Hyprland 0.56 replaced ``hyprctl dispatch <name> <args>`` with a Lua API (``hl.dispatch(hl.dsp.focus{...})``,
``hl.window_rule{...}``). Older releases only understand the original form. Every call here therefore tries the Lua
form first and falls back to the pre-0.56 form when the compositor refuses it.

A refusal is the thing to watch: ``hyprctl`` prints the error on **stdout and exits 0**, so a call that ignores its
output believes a rejected dispatch worked. :func:`_accepted` reads the output instead of the exit status.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess

log = logging.getLogger("verdell.hypr")

#: Overridden in tests. Same shape as ``subprocess.run(..., capture_output=True, text=True)``.
RUNNER = subprocess.run
TIMEOUT = 10.0
_ADDRESS = re.compile(r"0x[0-9a-f]+")
#: A window selector Hyprland understands. Anything else is refused rather than pasted into a Lua string.
_SELECTOR = re.compile(r"(?:class|initialclass|title|initialtitle|address|pid|floating|tiled):[A-Za-z0-9_.:^$()|*+\[\]\\-]{1,200}")
#: How a refusal starts, in both eras ("error: ...", "Invalid dispatcher", "unknown request").
_REFUSED = ("error", "invalid", "unknown", "usage")


def available() -> bool:
    """Whether this machine is running Hyprland and can be asked anything."""
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")) and bool(shutil.which("hyprctl"))


def _run(args: list[str]) -> tuple[int, str]:
    try:
        result = RUNNER(["hyprctl", *args], check=False, timeout=TIMEOUT, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("hyprctl %s failed: %s", " ".join(args), exc)
        return (1, str(exc))
    return (result.returncode, (result.stdout or "").strip())


def _accepted(code: int, output: str) -> bool:
    """hyprctl reports a refused request on stdout and still exits 0; the words are what decide."""
    return code == 0 and not output.lower().lstrip().startswith(_REFUSED)


def _ask(lua: list[str], legacy: list[str]) -> bool:
    """The Lua form first; the pre-0.56 form when this compositor does not speak it."""
    code, output = _run(lua)
    if _accepted(code, output):
        return True
    log.debug("hyprctl %s refused (%s); trying the pre-0.56 form", " ".join(lua), output[:200])
    code, output = _run(legacy)
    if _accepted(code, output):
        return True
    log.info("Hyprland refused %s: %s", " ".join(legacy), output[:200])
    return False


def json_of(what: str):
    """``hyprctl <what> -j``, parsed; ``None`` when Hyprland cannot be asked."""
    code, output = _run([what, "-j"])
    if code != 0:
        return None
    try:
        return json.loads(output or "null")
    except ValueError:
        return None


def clients() -> list[dict]:
    return list(json_of("clients") or [])


def monitors() -> list[dict]:
    return list(json_of("monitors") or [])


def active_window_address() -> str:
    return str((json_of("activewindow") or {}).get("address") or "")


def focus_window(selector: str) -> bool:
    """Focus the window a Hyprland selector names (``class:foo``, ``address:0x…``)."""
    if not _SELECTOR.fullmatch(selector or ""):
        return False
    return _ask(["dispatch", f'hl.dsp.focus({{window="{selector}"}})'], ["dispatch", "focuswindow", selector])


def move_window(address: str, workspace: str) -> bool:
    """Move one window to a workspace without following it there."""
    if not _ADDRESS.fullmatch(address or "") or not workspace:
        return False
    return _ask(
        ["eval", f"hl.dispatch(hl.dsp.window.move({{ workspace = '{workspace}', follow = false, "
                 f"window = 'address:{address}' }}))"],
        ["dispatch", "movetoworkspacesilent", f"{workspace},address:{address}"],
    )


def place_window(address: str, x: int, y: int, width: int, height: int) -> bool:
    """Size a floating window and put it at ``x, y`` in layout coordinates."""
    size = _ask(["eval", f"hl.dispatch(hl.dsp.window.resize({{ x = {width}, y = {height}, window = 'address:{address}' }}))"],
                ["dispatch", "resizewindowpixel", f"exact {width} {height},address:{address}"])
    place = _ask(["eval", f"hl.dispatch(hl.dsp.window.move({{ x = {x}, y = {y}, window = 'address:{address}' }}))"],
                 ["dispatch", "movewindowpixel", f"exact {x} {y},address:{address}"])
    return size and place


def rule_to_workspace(title_pattern: str, workspace: str, *, floating: bool = False, by: str = "title") -> bool:
    """Send windows whose title (or, with ``by="class"``, class) matches to a workspace, silently and without stealing
    focus. ``floating`` keeps a short-lived window (a playtest) from re-tiling what already lives there. A class is
    set when the window is created; a title may arrive after the window is already on screen, so class is the
    reliable match for a game."""
    if not title_pattern or not workspace or by not in ("title", "class"):
        return False
    lua_float = ", float = true, size = \"320 180\"" if floating else ""
    # The pattern goes inside a Lua string: its regex backslashes (re.escape("Lantern Hop") is "Lantern\\ Hop") and
    # quotes must be escaped for Lua, or Hyprland refuses the whole rule.
    lua_pattern = title_pattern.replace("\\", "\\\\").replace('"', '\\"')
    code, output = _run(["eval", f'hl.window_rule({{ match = {{ {by} = ".*{lua_pattern}.*" }}, '
                                 f'workspace = "{workspace} silent"{lua_float}, no_focus = true, '
                                 f'no_initial_focus = true }})'])
    if _accepted(code, output):
        return True
    code, output = _run(["keyword", "windowrulev2", f"workspace {workspace} silent,{by}:^(.*{title_pattern}.*)$"])
    if not _accepted(code, output):
        log.info("Hyprland refused a workspace rule: %s", output[:200])
        return False
    if floating:
        _run(["keyword", "windowrulev2", f"float,{by}:^(.*{title_pattern}.*)$"])
    return True


def create_headless_output(name: str) -> bool:
    """A headless output to put work on. The command is the same in both eras."""
    code, output = _run(["output", "create", "headless", name])
    return _accepted(code, output)


#: Programs that capture or drive the desktop itself (screenshots, recordings, synthetic input, the compositor).
DESKTOP_PROGRAMS = frozenset({"grim", "slurp", "hyprshot", "wf-recorder", "wl-screenrec", "gnome-screenshot", "scrot",
                              "spectacle", "flameshot", "hyprctl", "swaymsg", "wtype", "ydotool", "xdotool"})
_READING = {"activewindow", "clients", "monitors", "version", "workspaces", "activeworkspace", "devices", "-j"}


def only_reads(words: list[str]) -> bool:
    """A compositor request that only reads state (``hyprctl clients -j``): it changes nothing on screen."""
    return bool(words) and words[0].rsplit("/", 1)[-1] == "hyprctl" and len(words) > 1 and words[1] in _READING


__all__ = ["DESKTOP_PROGRAMS", "only_reads", "active_window_address", "available", "clients", "create_headless_output", "focus_window", "json_of",
           "monitors", "move_window", "rule_to_workspace"]
