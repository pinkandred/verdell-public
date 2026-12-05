"""What Verdell's work may do to Chris's screen, and to active content Chris or anyone else brought in.

Two guards run at the runtime's inline tool gate (:meth:`verdell.runtime.bridge.Bridge.check_tool_call`), for every
execution in every system, before the tool runs:

**Windows and screen capture.** Work is expected to prove itself off-screen: headless runs, a headless browser, the
project's own telemetry, Verdell's sandboxed renderer. A command that would open a visible application window or
capture Chris's real screen is held. When Chris is at the desktop, Verdell asks first (that request is the heads-up,
naming what would open); when the work was started from a phone or runs unattended, it is refused and the agent is
told to capture off-screen. Once Chris allows it, Verdell notes which window had focus, and when the work finishes it
closes what the work started and gives focus back.

**Active uploaded content.** A material's read-only copy may be read (``cat``, ``grep``, ``file``, ``ffprobe``…) but
not run (an interpreter, a shell, ``chmod``, ``./``) or opened in the agent's own browser, where its scripts would run
with the browser's reach. The same goes for a workspace copy of an HTML or SVG material (matched by content, so
renaming or copying it does not get around the rule). A picture of it comes from ``verdell_materials render``:
scripts and network off unless Chris marked that material trusted.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import hypr

log = logging.getLogger("verdell.screen")

#: Programs that open a window unless told to run headless, and the flag that keeps them off-screen.
_WINDOWED = {
    "godot": ("--headless", "--display-driver headless"), "godot4": ("--headless",), "godot-mono": ("--headless",),
    "chromium": ("--headless",), "chromium-browser": ("--headless",), "google-chrome": ("--headless",),
    "google-chrome-stable": ("--headless",), "chrome": ("--headless",), "brave": ("--headless",),
    "firefox": ("--headless", "-headless"), "electron": (), "code": (), "blender": ("-b", "--background"),
    "mpv": ("--vo=null", "--no-video"), "vlc": ("-I dummy",), "feh": (), "imv": (), "eog": (), "xdg-open": (),
    "gio": (), "zenity": (), "love": (), "obs": (),
}
_WRAPPERS = {"timeout", "nohup", "setsid", "exec", "env", "stdbuf", "nice", "ionice", "command", "sudo", "time"}
#: What running a file means: interpreters and shells, and ways to make a file executable.
_RUNNERS = {"sh", "bash", "zsh", "fish", "dash", "python", "python3", "node", "deno", "bun", "ruby", "perl", "php",
            "lua", "java", "wine", "chmod", "source", ".", "godot", "godot4", "chromium", "chromium-browser",
            "google-chrome", "firefox", "xdg-open", "open", "gio", "electron", "npx"}
_ACTIVE_SUFFIXES = {".html", ".htm", ".xhtml", ".svg", ".xml", ".js", ".mjs"}


def _segments(command: str) -> list[list[str]]:
    """Each simple command in a shell line, as words, with wrappers (timeout 20, nohup, env X=1…) removed. Quotes are
    respected: ``pgrep -af 'godot|Xvfb'`` is one command that mentions godot, not a pipe into it."""
    try:
        lexer = shlex.shlex(command.replace("$(", " ; ").replace("`", " ; "), posix=True, punctuation_chars=";&|()\n")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    out, words = [], []
    for token in tokens + [";"]:
        if token and set(token) <= set(";&|()\n"):
            if words[:1] == ["command"] and words[1:2] in (["-v"], ["-V"]):
                words = []  # "command -v godot" looks a program up; it runs nothing
            while words and (words[0] in _WRAPPERS or "=" in words[0].split("/")[0]
                             or re.fullmatch(r"-\S+|\d+[smh]?", words[0])):
                words = words[1:]
            if words:
                out.append(words)
            words = []
        else:
            words.append(token)
    return out


def visible_effect(command: str) -> str:
    """What this command would do to Chris's screen, in plain words, or "" when it stays off-screen."""
    for words in _segments(command):
        program = Path(words[0]).name
        line = " ".join(words)
        if program in hypr.DESKTOP_PROGRAMS:
            if hypr.only_reads(words):
                continue  # reading the desktop's state changes nothing
            return f"capture or drive your desktop ({program})"
        if program == "import" and "-window" in words:
            return "capture your screen (import)"
        if "--headed" in words or "headless=false" in line.lower():
            return f"open a visible browser window ({program})"
        if program in _WINDOWED:
            quiet = _WINDOWED[program]
            if any(q in line for q in quiet) and quiet:
                continue
            if program in ("godot", "godot4", "godot-mono") and any(w in words for w in ("--version", "--help", "-h")):
                continue
            return f"open a window on your screen ({program})"
    return ""


def _files_in(words: list[str], cwd: Path) -> list[Path]:
    out = []
    for word in words[1:]:
        if word.startswith("-"):
            continue
        path = Path(word).expanduser()
        path = path if path.is_absolute() else cwd / path
        out.append(path)
    return out


class ScreenGuard:
    """The inline guard (see the module docstring). ``app`` supplies materials, settings and attention."""

    def __init__(self, app) -> None:
        self.app = app

    # ── the gate ─────────────────────────────────────────────────────────────
    def check(self, binding, tool_name: str, args: dict, *, command_arg: str | None) -> str | None:
        if command_arg is not None:
            command = str(args.get(command_arg) or "")
            refused = self._active_command(binding, command)
            if refused:
                return refused
            effect = visible_effect(command)
            if effect:
                return self._visible(binding, tool_name, command, effect)
            return None
        if tool_name.startswith("browser_") and "url" in args:
            return self._active_url(binding, str(args.get("url") or ""))
        return None

    # ── windows ──────────────────────────────────────────────────────────────
    def visible_allowed(self, execution_id: str) -> bool:
        for row in self.app.db.read("SELECT payload_json, response FROM app_attention WHERE execution_id = ? AND "
                                    "status = 'resolved'", (execution_id,)):
            payload = json.loads(row["payload_json"] or "{}")
            if payload.get("visible") and row["response"] in ("approve", "allow"):
                return True
        return False

    def attended(self, binding) -> bool:
        """Whether Chris is at the desk for this piece of work: its own lineage (the request that started it, the
        turn or running work it came from) is the workstation, and it is not scheduled or background work. Work
        started from the phone is unattended even if other work on the same project is not."""
        from . import presence
        if presence.is_away(getattr(binding, "origin", "")):
            return False
        from .work import BACKGROUND_KINDS
        return getattr(binding, "kind", "") not in BACKGROUND_KINDS

    def _visible(self, binding, tool_name: str, command: str, effect: str) -> str | None:
        if self.offscreen(binding, command):
            return None
        if self.visible_allowed(binding.execution_id):
            self._remember_focus(binding.execution_id)
            return None
        if not self.attended(binding):
            try:
                # Never assumed: Chris hears about it, and can allow it if they are in fact at the desk.
                binding.services.approval_requested(
                    binding, tool=tool_name, command=command, visible=True,
                    description=f"Only if you are at the workstation: to show this, Verdell would {effect}. It has "
                                "carried on off-screen meanwhile.")
            except Exception:
                log.exception("could not raise a Needs You for a visible window")
            return (f"Refused: this would {effect}, and Chris is not at the desktop for this work. Capture off-screen "
                    "instead: run it headless (godot --headless, a headless browser), use the project's own telemetry "
                    "or tests, the off-screen display, or render with verdell_materials render. Chris has been told, in "
                    "case they are at the desk. Say plainly what could not be shown.")
        try:
            binding.services.approval_requested(
                binding, tool=tool_name, command=command,
                description=f"Heads-up: to show this working, Verdell would {effect} for a moment, then close it "
                            "and give focus back. Allow it once for this piece of work?", visible=True)
        except TypeError:
            binding.services.approval_requested(binding, tool=tool_name, command=command,
                                                description=f"Verdell would {effect}.")
        except Exception:
            log.exception("could not ask about a visible window")
        return (f"Waiting on Chris: this would {effect}. Verdell has asked first (nothing opens on Chris's screen "
                "without it). Meanwhile, capture what you can off-screen, and say what is waiting.")

    # ── the off-screen display ───────────────────────────────────────────────
    def offscreen_output(self) -> str:
        """Verdell's own headless output on Chris's compositor (shared with the Godot editor), or "" when there is
        none. Windows sent there never appear on Chris's monitors and never take focus."""
        from .godot import STUDIO_OUTPUT
        if not hypr.available() or self.app.settings.get("godot:display") == "desktop":
            return ""
        monitors = hypr.monitors()
        if not any(m.get("name") == STUDIO_OUTPUT for m in monitors):
            hypr.create_headless_output(STUDIO_OUTPUT)
            monitors = hypr.monitors()
        return STUDIO_OUTPUT if any(m.get("name") == STUDIO_OUTPUT for m in monitors) else ""

    def hint(self) -> str:
        """How work can show a window without touching Chris's screen, for Show Me's prompt. Asks nothing."""
        from .godot import STUDIO_OUTPUT
        if hypr.available() and self.app.settings.get("godot:display") != "desktop":
            return (f"Off-screen display: start a game or app window as usual (e.g. godot --path . without --headless) "
                    f"and Verdell places it on its own off-screen display {STUDIO_OUTPUT}; capture it with "
                    f"grim -o {STUDIO_OUTPUT} <file>. Nothing appears on Chris's screen")
        return ("No off-screen display on this machine: run things headless; a visible window needs Chris's OK")

    def offscreen(self, binding, command: str) -> bool:
        """Whether every visible part of this command can be kept off Chris's screen: a Godot game placed on the
        off-screen output, a screenshot of that output only."""
        output = ""
        for words in _segments(command):
            program = Path(words[0]).name
            line = " ".join(words)
            if not visible_effect(line):
                continue
            output = output or self.offscreen_output()
            if not output:
                return False
            if program == "grim":
                if "-o" not in words or words[words.index("-o") + 1:words.index("-o") + 2] != [output] or "-g" in words:
                    return False
                continue
            if program in ("godot", "godot4", "godot-mono"):
                where = words[words.index("--path") + 1] if "--path" in words[:-1] else "."
                folder = Path(where) if Path(where).is_absolute() else Path(binding.workspace) / where
                if self.app.godot._prepare_display(folder.resolve()) != "studio":
                    return False
                self.watch(output, folder=folder.resolve())
                continue
            return False
        return bool(output)

    def watch(self, output: str, seconds: float = 90.0, folder: Path | None = None) -> None:
        """The backstop behind the placement rule: for a while, any new window of a process Verdell started that shows
        up on one of Chris's monitors is moved to the off-screen output, and focus goes back where it was."""
        import threading
        import psutil
        started = time.time()
        focused = hypr.active_window_address()
        me = psutil.Process(os.getpid())

        def run():
            moved: set[str] = set()
            while time.time() - started < seconds:
                try:
                    monitors = {m.get("id"): m for m in hypr.monitors()}
                    target = next((m for m in monitors.values() if m.get("name") == output), None)
                    if target is None:
                        return
                    ours = {p.pid for p in me.children(recursive=True) if p.create_time() >= started - 1}
                    if folder is not None:
                        # A background run may be started outside Verdell's own process tree; its folder says whose.
                        for proc in psutil.process_iter(["pid", "create_time", "cwd"]):
                            cwd = proc.info.get("cwd") or ""
                            if (proc.info.get("create_time") or 0) >= started - 1 and cwd and \
                                    (Path(cwd) == folder or folder in Path(cwd).parents):
                                ours.add(proc.info["pid"])
                    for client in hypr.clients():
                        address = str(client.get("address") or "")
                        if client.get("pid") in ours and address not in moved and \
                                monitors.get(client.get("monitor"), {}).get("name") != output:
                            workspace = str((target.get("activeWorkspace") or {}).get("name") or "")
                            if workspace and hypr.move_window(address, workspace):
                                moved.add(address)
                                log.warning("moved a window Verdell started off Chris's screen (%s)", client.get("title"))
                                if focused:
                                    hypr.focus_window(f"address:{focused}")
                except Exception:
                    log.debug("window watch failed", exc_info=True)
                time.sleep(0.2)

        threading.Thread(target=run, daemon=True, name="verdell-offscreen-watch").start()

    def _remember_focus(self, execution_id: str) -> None:
        key = f"screen:focus:{execution_id}"
        if self.app.settings.get(key) is not None:
            return
        self.app.settings.put(key, {"address": hypr.active_window_address() if hypr.available() else "",
                                    "since": time.time()})

    def settle(self, execution_id: str, *, since: float, folders=(), all_processes: bool = False) -> list[str]:
        """After a piece of work: close what it started (every leftover process when ``all_processes``, else only the
        windowed ones), and give focus back if Verdell took it. Returns what was closed, in plain words."""
        closed = []
        try:
            import psutil
        except ImportError:
            return closed
        me = psutil.Process(os.getpid())
        descendants = {p.pid for p in me.children(recursive=True)}
        folders = [Path(f).resolve() for f in folders if f]
        for proc in psutil.process_iter(["pid", "create_time", "cmdline", "cwd"]):
            info = proc.info
            if info["pid"] not in descendants or not info.get("cmdline") or (info.get("create_time") or 0) < since - 1:
                continue  # only what Verdell itself started, during this work
            try:
                cwd = Path(info.get("cwd") or "/").resolve()
            except Exception:
                continue
            if folders and not any(cwd == f or f in cwd.parents for f in folders):
                continue  # another piece of work's process
            program = Path(info["cmdline"][0]).name
            if program in ("bash", "sh", "zsh", "fish", "dash"):
                continue  # the runtime's own shells; what they started is judged on its own
            if not all_processes and not visible_effect(" ".join(info["cmdline"])):
                continue
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    continue
            closed.append(program)
        focus = self.app.settings.get(f"screen:focus:{execution_id}")
        if focus and focus.get("address"):
            hypr.focus_window(f"address:{focus['address']}")
            self.app.settings.put(f"screen:focus:{execution_id}", {"address": "", "restored": True})
        return sorted(set(closed))

    # ── active content ───────────────────────────────────────────────────────
    def _materials_dir(self) -> Path:
        return Path(self.app.materials.files).resolve()

    def _active_command(self, binding, command: str) -> str | None:
        materials_dir = self._materials_dir()
        cwd = Path(binding.workspace)
        for words in _segments(command):
            program = Path(words[0]).name
            touches_material = str(materials_dir) in command
            if program in _RUNNERS or words[0].startswith("./"):
                targets = [words[0]] if words[0].startswith("./") else []
                paths = _files_in(words, cwd) + [cwd / t for t in targets]
                if any(self._is_material_copy(p) for p in paths):
                    return ("Refused: that runs or opens an uploaded material. Read its source instead (cat, head, "
                            "grep), or get a picture of it with verdell_materials render (scripts and network off).")
                if program in ("chromium", "chromium-browser", "google-chrome", "firefox", "xdg-open", "open", "gio") \
                        and any(self._active_twin(binding, p) for p in paths):
                    return ("Refused: that opens a copy of an uploaded HTML/SVG material in a browser. Use "
                            "verdell_materials render for a picture of it (scripts and network off).")
            if touches_material and re.search(r"\|\s*(?:sh|bash|zsh|python3?|node|perl|ruby)\b", command):
                return "Refused: piping an uploaded material into an interpreter runs it. Read it instead."
        return None

    def _active_url(self, binding, url: str) -> str | None:
        parsed = urlparse(url.strip())
        scheme = parsed.scheme.lower()
        if scheme in ("javascript",):
            return "Refused: javascript: URLs run code in the browser."
        if scheme == "data" and re.match(r"data:(?:text/html|image/svg|application/xhtml|text/xml)", url, re.I):
            return ("Refused: that renders active content in the browser with its scripts on. Use verdell_materials "
                    "render for a sandboxed picture.")
        if scheme == "file" or (not scheme and url.startswith("/")):
            path = Path(unquote(parsed.path or url))
            if self._is_material_copy(path) or self._active_twin(binding, path):
                return ("Refused: opening an uploaded HTML/SVG material in your browser would run its scripts. Read "
                        "its source, or use verdell_materials render (scripts and network off, unless Chris marked "
                        "it trusted).")
        return None

    def _is_material_copy(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except Exception:
            return False
        materials_dir = self._materials_dir()
        return resolved == materials_dir or materials_dir in resolved.parents

    def _active_twin(self, binding, path: Path) -> bool:
        """A file with the same bytes as one of the project's active materials (HTML, SVG, script) that Chris has not
        marked trusted: a copy made to get around the rule."""
        try:
            if path.suffix.lower() not in _ACTIVE_SUFFIXES or not path.is_file() or path.stat().st_size > 20_000_000:
                return False
            digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        except Exception:
            return False
        project_id = binding.project_id if (binding.project_id or "").startswith("prj_") else ""
        if not project_id:
            return False
        for row in self.app.materials.store.for_project(project_id):
            try:
                artifact = self.app.ledger.get(row.artifact_id)
            except LookupError:
                continue
            if artifact.content_hash == digest and row.origin != "project" and not (row.access or {}).get("trust", {}).get("scripts"):
                return True
        return False
