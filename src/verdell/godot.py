"""Godot: where the Collective implements games and worlds.

GODOT PROVIDES GAME/WORLD IMPLEMENTATION. The editor does the work; Hermes reaches it through the Godot MCP server
(scenes, nodes, scripts, resources, animation, tilemaps, running the game, input, logs and screenshots). Verdell
decides:

* **which Godot project belongs to a Verdell project** (an approved folder the Collective may change);
* **that the editor is open** for that project when work needs it, on a display that does not take over Chris's
  screen when one is available (a Hyprland headless output), so running scenes render and screenshots are real;
* **how artifacts enter the game** — an artifact is copied into the Godot project (never over Chris's files) and the
  editor is asked to import it.

Scenes and scripts themselves are written by members with their normal file tools and the MCP tools.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from . import hypr

log = logging.getLogger("verdell.godot")

MCP_PACKAGE = "@satelliteoflove/godot-mcp@4.1.11"
EDITOR_PORT = 6550
UNIT = "verdell-godot"
STUDIO_OUTPUT = "VERDELL-STUDIO"


class GodotUnavailable(LookupError):
    pass


class GodotService:
    def __init__(self, app) -> None:
        self.app = app
        self._lock = threading.Lock()

    # ── which Godot project ──────────────────────────────────────────────────
    def project_path(self, project_id: str = "") -> str:
        if project_id:
            chosen = str(self.app.settings.get(f"godot:project:{project_id}") or "")
            if chosen:
                return chosen
            # A project whose own workspace is a Godot project is that project's game, whatever the shared MCP row
            # points at (a row for "all" projects used to hand every project the last folder it was pointed to).
            try:
                workspace = self.app.projects.get(project_id).workspace
            except Exception:
                workspace = None
            if workspace is not None and (Path(workspace) / "project.godot").is_file():
                return str(workspace)
        row = self._mcp_row()
        if row and (row.get("projects") in (None, "", "all") or (project_id and project_id in (row.get("projects") or []))):
            return str(row.get("project_path") or "")
        return ""

    def set_project(self, project_id: str, path: str) -> dict:
        target = Path(os.path.expanduser(path or "")).resolve()
        if not (target / "project.godot").is_file():
            raise ValueError("choose a folder that contains a Godot project.godot")
        self.app.work.access.grant(target, "write", project_id=project_id)
        if project_id:
            self.app.settings.put(f"godot:project:{project_id}", str(target))
        if not self._mcp_row() or not project_id:
            self._point_mcp(target)
        return self.status(project_id)

    def _mcp_row(self) -> dict | None:
        return next((r for r in self.app.product_settings.mcp_servers() if r.get("name") == "godot"), None)

    def _point_mcp(self, path: Path) -> None:
        row = self._mcp_row() or {}
        if row.get("project_path") == str(path):
            return
        self.app.product_settings.save_mcp_server({"kind": "godot", "project_path": str(path),
                                                   "projects": row.get("projects") or "all"})

    # ── the editor ───────────────────────────────────────────────────────────
    def editor_running(self) -> bool:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            return sock.connect_ex(("127.0.0.1", EDITOR_PORT)) == 0

    def editor_state(self) -> dict:
        return dict(self.app.settings.get("godot:editor") or {})

    def status(self, project_id: str = "") -> dict:
        path = self.project_path(project_id)
        running = self.editor_running()
        editor = self.editor_state()
        mcp = next((s for s in self.app.backend.mcp_status() if s.get("name") == "godot"), {}) \
            if self._mcp_row() else {}
        open_path = editor.get("path", "") if running and editor.get("verdell") and _unit_active() else ""
        return {"project_path": path, "godot": shutil.which("godot") or "", "editor_open": running,
                "editor_project": open_path, "opened_by_verdell": bool(open_path),
                "display": editor.get("display", "") if open_path else "",
                "addon": bool(path) and (Path(path) / "addons" / "godot_mcp" / "plugin.cfg").is_file(),
                "mcp": mcp.get("status", "not configured" if not self._mcp_row() else "configured"),
                "mcp_tools": int(mcp.get("tools") or 0), "mcp_error": mcp.get("error", "")}

    def open(self, project_id: str) -> dict:
        path = self.project_path(project_id)
        if not path:
            raise GodotUnavailable("this project has no Godot project yet; Chris connects one in the project's settings")
        godot = shutil.which("godot") or shutil.which("godot4")
        if not godot:
            raise GodotUnavailable("Godot is not installed on this machine")
        with self._lock:
            editor = self.editor_state()
            if not self.editor_running() and editor.get("verdell") and editor.get("path") == path and _unit_active():
                # Verdell's editor is still starting or restarting: wait for it rather than opening a second one.
                deadline = time.time() + 90
                while time.time() < deadline and not self.editor_running():
                    time.sleep(1.0)
            if self.editor_running():
                if editor.get("verdell") and editor.get("path") == path and _unit_active():
                    self._point_mcp(Path(path))
                    return self.status(project_id)
                if not (editor.get("verdell") and _unit_active()):
                    raise GodotUnavailable("a Godot editor Chris opened is already using the connection; Verdell will "
                                           "not close it. Work with it, or ask Chris to close it.")
                self.close()
            self._ensure_addon(Path(path))
            self._point_mcp(Path(path))
            display = self._prepare_display(Path(path))
            focused = hypr.active_window_address() if display == "studio" else ""
            env = {k: os.environ[k] for k in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DISPLAY",
                                             "HYPRLAND_INSTANCE_SIGNATURE") if os.environ.get(k)}
            command = [godot, "--editor", "--path", path]
            if shutil.which("systemd-run"):
                args = ["systemd-run", "--user", "--collect", "--quiet", f"--unit={UNIT}", "-p", "MemoryMax=6G"]
                for key, value in env.items():
                    args += ["-E", f"{key}={value}"]
                subprocess.run(args + command, check=False, timeout=20, capture_output=True)
            else:
                subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.app.settings.put("godot:editor", {"path": path, "verdell": True, "display": display,
                                                   "opened_at": time.time()})
            deadline = time.time() + 90
            while time.time() < deadline and not self.editor_running():
                time.sleep(1.0)
            if display == "studio":
                _move_to_studio(path, restore_focus=focused)
            if not self.editor_running():
                raise GodotUnavailable("the Godot editor did not open its MCP connection within 90 seconds")
        try:
            self.app.backend.connect_mcp()
        except Exception as exc:
            log.info("Godot MCP reconnect after opening the editor: %s", exc)
        return self.status(project_id)

    def close(self) -> dict:
        editor = self.editor_state()
        if editor.get("verdell") and shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "stop", UNIT], check=False, timeout=30, capture_output=True)
        self.app.settings.put("godot:editor", {})
        return {"closed": bool(editor.get("verdell"))}

    def _ensure_addon(self, path: Path) -> None:
        if (path / "addons" / "godot_mcp" / "plugin.cfg").is_file():
            config = (path / "project.godot").read_text(encoding="utf-8", errors="replace")
            if "res://addons/godot_mcp/plugin.cfg" in config:
                return
        if not shutil.which("npx"):
            raise GodotUnavailable("the Godot MCP addon is missing from this project and npx is not available to add it")
        result = subprocess.run(["npx", "-y", MCP_PACKAGE, "--install-addon", str(path)], check=False, timeout=180,
                                capture_output=True, text=True)
        if not (path / "addons" / "godot_mcp" / "plugin.cfg").is_file():
            raise GodotUnavailable(f"could not add the Godot MCP addon: {(result.stderr or result.stdout)[-400:]}")
        _enable_plugin(path / "project.godot")

    def _prepare_display(self, path: Path) -> str:
        """Put the editor and the game on an off-screen output when the desktop supports it."""
        if self.app.settings.get("godot:display") == "desktop" or not hypr.available():
            return "desktop"
        monitors = hypr.json_of("monitors")
        if monitors is None:
            return "desktop"
        if not any(m.get("name") == STUDIO_OUTPUT for m in monitors):
            hypr.create_headless_output(STUDIO_OUTPUT)
            monitors = hypr.monitors()
        studio = next((m for m in monitors if m.get("name") == STUDIO_OUTPUT), None)
        if studio is None:
            return "desktop"
        workspace = str((studio.get("activeWorkspace") or {}).get("name") or "")
        name = _project_name(path)
        # The game's window class is the project name from its first frame; its title can come later. Both rules.
        placed = workspace and name and hypr.rule_to_workspace(re.escape(name), workspace)
        placed = placed and hypr.rule_to_workspace(re.escape(name), workspace, by="class")
        if not placed:
            # Without a rule the window would open on Chris's screen: say so rather than claim it is off-screen.
            return "desktop"
        return "studio"

    # ── assets into the game ─────────────────────────────────────────────────
    def import_artifact(self, binding, *, project_id: str, artifact_ref: str, destination: str = "",
                        replace: bool = False) -> dict:
        root = self.project_path(project_id)
        if not root:
            raise GodotUnavailable("this project has no Godot project")
        artifact = self.app.work._find_artifact(project_id, artifact_ref)
        suffix = _suffix(artifact.media_type, artifact.title)
        relative = destination.strip().removeprefix("res://").lstrip("/") if destination else \
            f"assets/verdell/{_slug(artifact.title)}{suffix}"
        if not Path(relative).suffix:
            relative += suffix
        target = (Path(root) / relative).resolve()
        if Path(root).resolve() not in target.parents:
            raise PermissionError("the destination must be inside the Godot project")
        imports = dict(self.app.settings.get(f"godot:imports:{project_id}") or {})
        metadata = self._sprite_data(artifact)
        companions = _sprite_paths(target) if metadata else {}
        for path in (target, *companions.values()):
            if path.exists() and not (replace and str(path) in imports):
                shown = "res://" + str(path.relative_to(Path(root).resolve()))
                raise PermissionError(f"{shown} already exists. Choose another destination"
                                      + ("" if str(path) not in imports else " or pass replace to update what Verdell put there")
                                      + "; Verdell never overwrites files it did not place.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.app.ledger.bytes_of(artifact.id))
        imports[str(target)] = {"artifact_id": artifact.id, "at": time.time()}
        result = {"res_path": f"res://{relative}", "file": str(target), "artifact": artifact.title,
                  "next": "Ask the editor to import it (godot_editor_edit action rescan with this path) before using it."}
        sheet = self._sprite_metadata(artifact)
        if sheet:
            result["sprite_sheet"] = sheet
        if metadata:
            handoff = self._sprite_handoff(artifact, metadata, target, companions, root=Path(root).resolve())
            for path in companions.values():
                imports[str(path)] = {"artifact_id": artifact.id, "at": time.time()}
            result["godot"] = handoff
            result["next"] = (f"Rescan the editor, then instance {handoff['scene']} (an AnimatedSprite2D that plays "
                              f"“{handoff['animation']}” from its feet), or use {handoff['sprite_frames']} directly.")
        self.app.settings.put(f"godot:imports:{project_id}", imports)
        return result

    def _sprite_data(self, artifact) -> dict:
        """The packed-sheet metadata companion of a sprite sheet artifact, when it is one."""
        from .artifacts.models import RelationKind
        for relation in self.app.ledger.relations(artifact.id):
            if relation["kind"] != RelationKind.COMPANION_OF.value or relation["to_artifact_id"] != artifact.id:
                continue
            companion = self.app.ledger.get(relation["from_artifact_id"])
            if companion.media_type != "application/json":
                continue
            try:
                data = json.loads(self.app.ledger.bytes_of(companion.id))
            except ValueError:
                continue
            if isinstance(data.get("frames"), list) and data.get("frame_width") and data.get("frame_height"):
                return data
        return {}

    def _sprite_handoff(self, artifact, metadata: dict, texture: Path, paths: dict, *, root: Path) -> dict:
        """Everything a Godot project needs to play a sprite sheet with no manual setup: the metadata beside the
        texture, a SpriteFrames resource with one region per real cell, a ready AnimatedSprite2D scene drawn from the
        pivot, and lossless import settings."""
        animation = str(metadata.get("animation") or "default")
        loop = bool(metadata.get("loop"))
        fps = float(metadata.get("fps") or 12.0)
        empty = list((metadata.get("qa") or {}).get("empty") or [])
        frames = [f for f in metadata["frames"] if not (f.get("index", 0) < len(empty) and empty[f.get("index", 0)])]
        pivot = metadata.get("pivot") or {"x": metadata["frame_width"] // 2, "y": metadata["frame_height"]}
        res = lambda path: "res://" + str(path.relative_to(root))  # noqa: E731
        godot = {"texture": res(texture), "sprite_frames": res(paths["frames"]), "scene": res(paths["scene"]),
                 "metadata": res(paths["metadata"]), "animation": animation, "fps": fps, "loop": loop,
                 "hframes": int(metadata.get("columns") or 1), "vframes": int(metadata.get("rows") or 1),
                 "frame_count": len(frames), "cells_in_grid": int(metadata.get("columns") or 1) * int(metadata.get("rows") or 1),
                 "frame_size": [int(metadata["frame_width"]), int(metadata["frame_height"])],
                 "pivot": {"x": int(pivot["x"]), "y": int(pivot["y"])},
                 "offset": [-int(pivot["x"]), -int(pivot["y"])], "centered": False,
                 "verdict": str(metadata.get("verdict") or "")}
        paths["metadata"].write_text(json.dumps({**metadata, "godot": godot}, indent=2) + "\n", encoding="utf-8")
        paths["frames"].write_text(_sprite_frames_tres(godot["texture"], frames, animation, fps, loop), encoding="utf-8")
        paths["scene"].write_text(_sprite_scene_tscn(godot, name=_node_name(texture.stem)), encoding="utf-8")
        _lossless_import(paths["import"], godot["texture"])
        return godot

    def _sprite_metadata(self, artifact) -> dict:
        """Frame layout for a packed sprite sheet, from its metadata companion."""
        from .artifacts.models import RelationKind
        for relation in self.app.ledger.relations(artifact.id):
            if relation["kind"] != RelationKind.COMPANION_OF.value or relation["to_artifact_id"] != artifact.id:
                continue
            companion = self.app.ledger.get(relation["from_artifact_id"])
            if companion.media_type != "application/json":
                continue
            try:
                data = json.loads(self.app.ledger.bytes_of(companion.id))
            except ValueError:
                continue
            keep = {k: v for k, v in data.items() if not isinstance(v, (dict, list)) or k in ("grid", "frame", "frames_per_row")}
            layout = {"metadata_artifact": companion.id, **{k: keep[k] for k in list(keep)[:24]}}
            # What a Sprite2D/AnimatedSprite2D needs and the list-valued fields would otherwise drop: how many cells
            # hold frames (the grid can have spare cells), and where to draw them from.
            if isinstance(data.get("frames"), list):
                layout["frame_count"] = len(data["frames"])
            if isinstance(data.get("pivot"), dict):
                layout["pivot"] = data["pivot"]
            if data.get("columns") and data.get("rows"):
                layout["hframes"], layout["vframes"] = data["columns"], data["rows"]
            return layout
        return {}


# ── helpers ──────────────────────────────────────────────────────────────────
def _sprite_paths(texture: Path) -> dict:
    stem = texture.with_suffix("")
    return {"metadata": Path(f"{stem}.sprite.json"), "frames": Path(f"{stem}_frames.tres"),
            "scene": Path(f"{stem}.tscn"), "import": Path(f"{texture}.import")}


def _node_name(stem: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[^A-Za-z0-9]+", stem) if part) or "Sprite"


def _sprite_frames_tres(texture_path: str, frames: list[dict], animation: str, fps: float, loop: bool) -> str:
    """A Godot 4 SpriteFrames resource: one AtlasTexture region per cell that holds a frame, in order."""
    lines = [f'[gd_resource type="SpriteFrames" load_steps={len(frames) + 2} format=3]', "",
             f'[ext_resource type="Texture2D" path="{texture_path}" id="1_sheet"]', ""]
    for n, frame in enumerate(frames):
        lines += [f'[sub_resource type="AtlasTexture" id="AtlasTexture_{n}"]', 'atlas = ExtResource("1_sheet")',
                  f'region = Rect2({int(frame["x"])}, {int(frame["y"])}, {int(frame["w"])}, {int(frame["h"])})', ""]
    entries = ",\n".join('{\n"duration": 1.0,\n"texture": SubResource("AtlasTexture_%d")\n}' % n
                         for n in range(len(frames)))
    lines += ["[resource]", "animations = [{", f'"frames": [{entries}],', f'"loop": {"true" if loop else "false"},',
              f'"name": &"{animation}",', f'"speed": {fps:g}', "}]", ""]
    return "\n".join(lines)


def _sprite_scene_tscn(godot: dict, *, name: str) -> str:
    """An AnimatedSprite2D whose origin is the sheet's pivot (the feet), playing its animation."""
    return "\n".join([
        '[gd_scene load_steps=2 format=3]', "",
        f'[ext_resource type="SpriteFrames" path="{godot["sprite_frames"]}" id="1_frames"]', "",
        f'[node name="{name}" type="AnimatedSprite2D"]',
        'sprite_frames = ExtResource("1_frames")',
        f'animation = &"{godot["animation"]}"',
        f'autoplay = "{godot["animation"]}"',
        "centered = false",
        f'offset = Vector2({godot["offset"][0]}, {godot["offset"][1]})',
        f'metadata/hframes = {godot["hframes"]}',
        f'metadata/vframes = {godot["vframes"]}',
        f'metadata/frame_count = {godot["frame_count"]}',
        f'metadata/loop = {"true" if godot["loop"] else "false"}', ""])


_LOSSLESS = {"compress/mode": "0", "mipmaps/generate": "false"}


def _lossless_import(path: Path, texture_path: str) -> None:
    """Keep sprite art lossless with no mipmaps. An existing import file keeps everything else Godot wrote."""
    if path.exists():
        text = path.read_text(encoding="utf-8")
        for key, value in _LOSSLESS.items():
            if re.search(rf"^{re.escape(key)}=.*$", text, re.MULTILINE):
                text = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", text, flags=re.MULTILINE)
            elif "[params]" in text:
                text = text.replace("[params]\n", f"[params]\n\n{key}={value}", 1)
        path.write_text(text, encoding="utf-8")
        return
    path.write_text("\n".join(['[remap]', '', 'importer="texture"', 'type="CompressedTexture2D"', '', '[deps]', '',
                               f'source_file="{texture_path}"', '', '[params]', '',
                               *(f"{k}={v}" for k, v in _LOSSLESS.items()), ""]), encoding="utf-8")



def _unit_active() -> bool:
    if not shutil.which("systemctl"):
        return True
    result = subprocess.run(["systemctl", "--user", "is-active", UNIT], check=False, timeout=10, capture_output=True,
                            text=True)
    return result.stdout.strip() == "active"


def _move_to_studio(path: str, restore_focus: str = "") -> None:
    """The editor's first window title is generic, so the title rule cannot catch it; move it by process, then give
    focus back to whatever Chris was using."""
    monitors = hypr.monitors()
    studio = next((m for m in monitors if m.get("name") == STUDIO_OUTPUT), None)
    if studio is None:
        return
    workspace = str((studio.get("activeWorkspace") or {}).get("name") or "")
    pids = _unit_pids()
    deadline = time.time() + 20
    while time.time() < deadline:
        for client in hypr.clients():
            if client.get("pid") not in pids:
                continue
            if str((client.get("workspace") or {}).get("name")) != workspace:
                hypr.move_window(str(client.get("address") or ""), workspace)
            if restore_focus:
                hypr.focus_window(f"address:{restore_focus}")
            return
        time.sleep(1.0)


def _unit_pids() -> set[int]:
    try:
        result = subprocess.run(["systemctl", "--user", "show", UNIT, "-p", "MainPID", "--value"], check=False,
                                timeout=10, capture_output=True, text=True)
        return {int(result.stdout.strip())} if result.stdout.strip().isdigit() else set()
    except (OSError, subprocess.TimeoutExpired):
        return set()


def _project_name(path: Path) -> str:
    try:
        match = re.search(r'config/name="([^"]+)"', (path / "project.godot").read_text(encoding="utf-8"))
        return match.group(1) if match else ""
    except OSError:
        return ""


def _enable_plugin(config_path: Path) -> None:
    text = config_path.read_text(encoding="utf-8")
    entry = '"res://addons/godot_mcp/plugin.cfg"'
    if entry in text:
        return
    if "[editor_plugins]" in text:
        text = re.sub(r"\[editor_plugins\]\s*\n(enabled=PackedStringArray\()([^)]*)\)",
                      lambda m: f"[editor_plugins]\n\n{m.group(1)}{(m.group(2) + ', ') if m.group(2).strip() else ''}{entry})",
                      text, count=1)
    else:
        text = text.rstrip() + f"\n\n[editor_plugins]\n\nenabled=PackedStringArray({entry})\n"
    config_path.write_text(text, encoding="utf-8")


def _suffix(media_type: str, title: str) -> str:
    known = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4",
             "video/webm": ".webm", "audio/wav": ".wav", "audio/ogg": ".ogg", "audio/mpeg": ".mp3",
             "application/json": ".json", "image/svg+xml": ".svg"}
    return known.get(media_type) or Path(title).suffix or ".bin"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "asset").lower()).strip("_")[:48] or "asset"
