"""Unreal: where the Collective builds levels, and who has the editor.

Members do the work through the editor's own MCP server. Verdell decides:

* **which Unreal project belongs to a Verdell project** (``unreal:{project}``, set by the pack or Connections);
* **that the editor is open** when work needs it, started only through Chris's launcher, off his screen when the
  desktop allows it;
* **who has it.** Codex and Claude Code drive this editor too, so the one fact all three can see is a file:
  ``<project>/Saved/verdell-editor-owner.json``. Verdell writes it before it starts an editor and removes it after it
  closes one. An editor Verdell did not open is never closed and never killed;
* **that an editor it opened for unattended work does not sit holding the graphics card** (20 idle minutes).

Closing never saves. Saving is the member's job before it asks to close.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from . import attention as att
from . import hypr

log = logging.getLogger("verdell.unreal")

UNIT = "verdell-unreal"
OWNER_FILE = "verdell-editor-owner.json"
DEFAULT_PORT = 8000
#: The script that starts the editor: ``launcher`` in the project's Unreal settings, else $VERDELL_UNREAL_LAUNCHER.
DEFAULT_LAUNCHER = os.environ.get("VERDELL_UNREAL_LAUNCHER", "~/.local/bin/launch-unreal.sh")
#: A first open can compile shaders for minutes.
OPEN_DEADLINE = 600.0
IDLE_LIMIT = 20 * 60.0
MEMORY_MAX = "20G"
STUDIO_OUTPUT = "VERDELL-STUDIO"
WINDOW_CLASS = "UnrealEditor"
PYTHON_TOOLSET = "editor_toolset.toolsets.python_scripting.PythonScriptingTools"


class UnrealUnavailable(LookupError):
    pass


class EditorMcp:
    """The few calls Verdell itself makes to the editor's MCP server (streamable HTTP, on this machine only)."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._session = ""

    def _post(self, body: dict, timeout: float) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        request = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:
            self._session = response.headers.get("Mcp-Session-Id") or self._session
            raw = response.read().decode()
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        messages = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:")]
        return messages[-1] if messages else {}

    def request(self, method: str, params: dict, timeout: float = 30.0) -> dict:
        if not self._session:
            self._post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "verdell", "version": "1"}}}, timeout)
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout)
        reply = self._post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout)
        if "error" in reply:
            raise UnrealUnavailable(f"the editor refused {method}: {reply['error'].get('message', reply['error'])}")
        return reply.get("result") or {}

    def tool(self, name: str, arguments: dict, timeout: float = 300.0) -> str:
        result = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        text = "\n".join(c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict))
        if result.get("isError"):
            raise UnrealUnavailable(f"the editor could not run {name}: {text[:600]}")
        return text

    def python(self, source: str, timeout: float = 300.0) -> str:
        """Run Python inside the editor, through its own scripting toolset."""
        return self.tool("call_tool", {"toolset_name": PYTHON_TOOLSET, "tool_name": "execute_python",
                                       "arguments": {"script": {"content": source, "language": "Python"}}}, timeout)


class UnrealService:
    def __init__(self, app) -> None:
        self.app = app
        self._lock = threading.Lock()
        self._used = 0.0
        self._timer: threading.Timer | None = None

    # ── which project ────────────────────────────────────────────────────────
    def settings(self, project_id: str) -> dict:
        return dict(self.app.settings.get(f"unreal:{project_id}") or {}) if project_id else {}

    def uproject(self, project_id: str) -> Path:
        path = str(self.settings(project_id).get("uproject") or "")
        if not path or not Path(path).expanduser().is_file():
            raise UnrealUnavailable("this project has no Unreal project (.uproject)")
        return Path(path).expanduser()

    def port(self, project_id: str) -> int:
        return int(self.settings(project_id).get("mcp_port") or DEFAULT_PORT)

    def url(self, project_id: str) -> str:
        return f"http://127.0.0.1:{self.port(project_id)}/mcp"

    def mcp(self, project_id: str) -> EditorMcp:
        return EditorMcp(self.url(project_id))

    # ── who has it ───────────────────────────────────────────────────────────
    def owner_file(self, project_id: str) -> Path:
        return self.uproject(project_id).parent / "Saved" / OWNER_FILE

    def owner(self, project_id: str) -> dict:
        try:
            return json.loads(self.owner_file(project_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return {"owner": "unknown"}  # a file that cannot be read still means somebody claimed it

    def port_open(self, port: int) -> bool:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            return sock.connect_ex(("127.0.0.1", port)) == 0

    def unit_active(self) -> bool:
        if not shutil.which("systemctl"):
            return False
        result = subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT], check=False, timeout=15)
        return result.returncode == 0

    @staticmethod
    def _alive(pid) -> bool:
        try:
            os.kill(int(pid), 0)
        except (OSError, TypeError, ValueError):
            return False
        return True

    def died(self, project_id: str) -> bool:
        """Verdell opened an editor, never closed it, and it is not running: it ended by itself or from outside."""
        return self.owner(project_id).get("owner") == "verdell" and not self.unit_active()

    def postmortem(self, project_id: str, folder: Path) -> Path:
        """Keep what says why the editor ended, before the next start rotates the editor's log away."""
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"editor-ended-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        parts = []
        for title, command in (
                ("unit journal", ["journalctl", "--user", "-u", UNIT, "-n", "300", "-o", "short-precise", "--no-pager"]),
                ("kernel", ["journalctl", "-k", "--since", "-1 hour", "--grep", "oom|killed|segfault|xe |i915|drm",
                            "--no-pager"]),
                ("core dumps", ["coredumpctl", "list", "--since", "-1 hour", "--no-pager"])):
            try:
                found = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
                parts.append(f"===== {title} =====\n{found.stdout[-60000:]}{found.stderr[-2000:]}")
            except (OSError, subprocess.SubprocessError) as exc:
                parts.append(f"===== {title} =====\nnot read: {exc}")
        try:
            uproject = self.uproject(project_id)
            editor = uproject.parent / "Saved" / "Logs" / f"{uproject.stem}.log"
            parts.append("===== editor log, last lines =====\n" +
                         "\n".join(editor.read_text(encoding="utf-8", errors="replace").splitlines()[-250:]))
        except (OSError, UnrealUnavailable) as exc:
            parts.append(f"===== editor log =====\nnot read: {exc}")
        target.write_text("\n\n".join(parts), encoding="utf-8")
        return target

    def mine(self, project_id: str) -> bool:
        """Verdell opened the editor that is running now: its own record, its own unit."""
        return self.owner(project_id).get("owner") == "verdell" and self.unit_active()

    def status(self, project_id: str) -> dict:
        port = self.port(project_id)
        running = self.port_open(port)
        return {"uproject": str(self.uproject(project_id)), "mcp_port": port, "editor_open": running,
                "owner": self.owner(project_id), "opened_by_verdell": self.mine(project_id)}

    def _claim(self, project_id: str, purpose: str) -> None:
        """Write the owner file, refusing when a living owner already holds it. A dead owner's file is cleared."""
        path = self.owner_file(project_id)
        held = self.owner(project_id)
        if held:
            dead = (held.get("owner") == "verdell" and not self.unit_active()) or \
                   (held.get("owner") not in ("verdell", "unknown") and held.get("pid") and not self._alive(held["pid"]))
            if not dead:
                self._refuse(project_id, f"{held.get('owner', 'someone')} has the editor "
                                         f"({held.get('purpose') or 'no purpose given'}). Verdell will wait.")
            path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"owner": "verdell", "purpose": purpose, "pid": os.getpid(), "started": time.time(), "unit": UNIT}
        try:
            with open(path, "x", encoding="utf-8") as handle:  # exclusive: two claimers cannot both win
                json.dump(body, handle, indent=2)
        except FileExistsError:
            self._refuse(project_id, "another program claimed the editor just now. Verdell will wait.")

    def _release(self, project_id: str) -> None:
        if self.owner(project_id).get("owner") == "verdell":
            self.owner_file(project_id).unlink(missing_ok=True)

    def _refuse(self, project_id: str, reason: str) -> None:
        self.app.attention.raise_item(kind=att.BLOCKED, needs_user=True, project_id=project_id,
                                      title="The Unreal editor is in use", detail=reason,
                                      dedupe_key=f"unreal:{project_id}")
        raise UnrealUnavailable(reason)

    # ── the editor ───────────────────────────────────────────────────────────
    def open(self, project_id: str, *, purpose: str = "work", unattended: bool = False) -> dict:
        with self._lock:
            uproject, port = self.uproject(project_id), self.port(project_id)
            if self.port_open(port):
                if not self.mine(project_id):
                    self._refuse(project_id, "an editor Chris or another agent opened is using the connection; "
                                             "Verdell will not close it. Work with it, or ask Chris to close it.")
                self._ready(project_id, deadline=60.0)
            else:
                launcher = Path(str(self.settings(project_id).get("launcher") or DEFAULT_LAUNCHER)).expanduser()
                if not launcher.is_file():
                    raise UnrealUnavailable(f"the editor launcher is missing: {launcher}. Unreal is started no "
                                            "other way on this machine.")
                self._claim(project_id, purpose)
                try:
                    self._wait_for_port(port)
                    focused = self._start(launcher, uproject, port)
                    self._ready(project_id, deadline=OPEN_DEADLINE)
                    if focused:
                        hypr.focus_window(f"address:{focused}")
                except Exception:
                    self._stop()
                    self._release(project_id)
                    raise
            self.app.attention.resolve_key(f"unreal:{project_id}", "the editor is Verdell's")
            self.contain_windows()
            self.touch()
            if unattended:
                self._watch(project_id)
        try:
            self.app.backend.connect_mcp()
        except Exception as exc:
            log.info("Unreal MCP reconnect after opening the editor: %s", exc)
        return self.status(project_id)

    def contain_windows(self) -> int:
        """Unreal places its floating windows by its own reckoning, and one that reaches past the hidden output shows
        on Chris's screen even though it belongs to the hidden workspace. Bring every such window back inside."""
        studio = next((m for m in hypr.monitors() if m.get("name") == STUDIO_OUTPUT), None)
        if studio is None:
            return 0
        scale = float(studio.get("scale") or 1) or 1.0
        left, top = int(studio.get("x", 0)), int(studio.get("y", 0))
        width, height = int(studio["width"] / scale), int(studio["height"] / scale)
        moved = 0
        for window in hypr.clients():
            if window.get("class") != "UnrealEditor" or not window.get("floating"):
                continue
            (x, y), (w, h) = window.get("at", (left, top)), window.get("size", (0, 0))
            if x >= left and y >= top and x + w <= left + width and y + h <= top + height:
                continue
            w, h = min(w, width), min(h, height)
            hypr.place_window(window["address"], max(left, min(x, left + width - w)),
                              max(top, min(y, top + height - h)), w, h)
            moved += 1
        return moved

    def _wait_for_port(self, port: int, limit: float = 120.0) -> None:
        """A port a closed editor just held stays unusable for a while, and an editor that cannot bind it starts
        without its MCP server and never becomes ready."""
        end = time.time() + limit
        while self._port_held(port):
            if time.time() > end:
                raise UnrealUnavailable(f"port {port} is still in use; try again in a minute")
            time.sleep(2.0)

    @staticmethod
    def _port_held(port: int) -> bool:
        try:
            rows = Path("/proc/net/tcp").read_text().splitlines()[1:]
        except OSError:
            return False
        return any(row.split()[1].endswith(f":{port:04X}") for row in rows)

    def resume_watch(self, project_id: str) -> None:
        """An editor Verdell opened before it was restarted is still Verdell's to close when it sits idle."""
        try:
            if self.mine(project_id):
                self.touch()
                self._watch(project_id)
        except UnrealUnavailable:
            pass

    def _start(self, launcher: Path, uproject: Path, port: int) -> str:
        """Start the editor under Verdell's own unit. Returns the window to give Chris's focus back to, if any."""
        if not shutil.which("systemd-run"):
            raise UnrealUnavailable("systemd-run is needed so the editor Verdell opens can be closed cleanly")
        focused = ""
        if self._prepare_display() == "studio":
            focused = hypr.active_window_address()
        args = ["systemd-run", "--user", "--collect", "--quiet", f"--unit={UNIT}", "-p", f"MemoryMax={MEMORY_MAX}"]
        for key in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            if os.environ.get(key):
                args += ["-E", f"{key}={os.environ[key]}"]
        server = ["-ini:EditorPerProjectUserSettings:"
                  "[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
                  f"-ExecCmds=ModelContextProtocol.StartServer {port}", "-unattended", "-nosplash"]
        subprocess.run(args + [str(launcher), str(uproject), *server], check=True, timeout=30, capture_output=True)
        return focused

    def _ready(self, project_id: str, *, deadline: float) -> None:
        """Ready is the port open *and* the editor answering: a stuck editor can hold an open port."""
        end = time.time() + deadline
        port = self.port(project_id)
        while time.time() < end:
            if self.port_open(port):
                try:
                    self.mcp(project_id).python("import unreal\nprint(unreal.SystemLibrary.get_engine_version())",
                                                timeout=30)
                    return
                except Exception as exc:
                    log.debug("editor not answering yet: %s", exc)
            elif deadline >= OPEN_DEADLINE and time.time() > end - deadline + 30 and not self.unit_active():
                raise UnrealUnavailable("the Unreal editor stopped while starting; see the project's Saved/Logs")
            time.sleep(3.0)
        raise UnrealUnavailable(f"the Unreal editor did not answer within {int(deadline / 60) or 1} minutes")

    def _stop(self) -> None:
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "stop", UNIT], check=False, timeout=60, capture_output=True)

    def close(self, project_id: str) -> dict:
        """Close only what Verdell opened. Never saves."""
        with self._lock:
            if self.owner(project_id).get("owner") != "verdell":
                return {"closed": False, "why": "Verdell did not open an editor here"}
            self._stop()
            self._release(project_id)
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        return {"closed": True}

    # ── idle ─────────────────────────────────────────────────────────────────
    def touch(self) -> None:
        """Something used the editor just now."""
        self._used = time.time()

    def idle_for(self) -> float:
        """Since Verdell or any member last used the editor. Members call it directly, so their calls are read from
        the record of what ran."""
        return time.time() - max(self._used, self.app.executions.last_tool_use("mcp__unreal__"))

    def close_if_idle(self, project_id: str, limit: float = IDLE_LIMIT) -> bool:
        if self.idle_for() < limit:
            return False
        return bool(self.close(project_id)["closed"])

    def _watch(self, project_id: str) -> None:
        def look() -> None:
            self.contain_windows()
            if not self.close_if_idle(project_id) and self.owner(project_id).get("owner") == "verdell":
                self._watch(project_id)

        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(60.0, look)
        self._timer.daemon = True
        self._timer.start()

    # ── display ──────────────────────────────────────────────────────────────
    def _prepare_display(self) -> str:
        if self.app.settings.get("unreal:display") == "desktop" or not hypr.available():
            return "desktop"
        monitors = hypr.json_of("monitors")
        if monitors is None:
            return "desktop"
        if not any(m.get("name") == STUDIO_OUTPUT for m in monitors):
            hypr.create_headless_output(STUDIO_OUTPUT)
            monitors = hypr.monitors()
        studio = next((m for m in monitors if m.get("name") == STUDIO_OUTPUT), None)
        workspace = str(((studio or {}).get("activeWorkspace") or {}).get("name") or "")
        if not workspace or not hypr.rule_to_workspace(WINDOW_CLASS, workspace, by="class"):
            return "desktop"
        return "studio"
