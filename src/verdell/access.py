"""Who may use which runtime capability, and where.

Two Verdell decisions live here:

* **Capability grants.** A Collective member either carries an explicit grant or inherits the Collective
  default. Autonomy narrows grants (Guided removes delegation). Verdell itself (the front door) gets the grants that let it direct work.
* **Workspace access.** Every execution has approved roots: its own workspace plus folders Chris approved
  (globally or for a project). The runtime's per-task cwd is *not* a security boundary, so Verdell's inline
  tool hook checks file paths against these roots. Secrets are never readable.

The terminal cannot be confined by path inspection. It is gated by autonomy (flagged commands need
approval) and by the execution environment Chris chooses (a container backend is the real boundary).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .autonomy import AutonomyPolicy
from .collective import Capability, CollectiveMember, ToolPolicy

C = Capability

#: What a Collective member can do when it has no explicit grant.
COLLECTIVE_DEFAULT = frozenset({
    C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.ARTIFACT_READ, C.ARTIFACT_INSPECT, C.ARTIFACT_SUBMIT,
    C.TERMINAL, C.WEB_RESEARCH, C.BROWSER, C.VISION, C.IMAGE_GENERATE, C.SKILLS, C.PLANNING, C.MEMORY,
    C.DELEGATE, C.CODE_EXECUTE, C.CANON_READ, C.CANON_PROPOSE, C.REFERENCE_ADD, C.GODOT,
})

#: Verdell at the front door: a capable general agent that can also direct the Collective.
VERDELL_DEFAULT = frozenset({
    C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.ARTIFACT_READ, C.ARTIFACT_INSPECT, C.ARTIFACT_SUBMIT,
    C.TERMINAL, C.WEB_RESEARCH, C.BROWSER, C.VISION, C.IMAGE_GENERATE, C.SKILLS, C.PLANNING, C.MEMORY,
    C.DELEGATE, C.CODE_EXECUTE, C.SESSION_RECALL, C.SCHEDULE, C.WORK_DIRECT, C.CANON_READ, C.CANON_RECORD,
    C.REFERENCE_ADD, C.GODOT,
})

#: A scheduled or background run has nobody to talk to; it reports, it does not schedule more work.
BACKGROUND_EXCLUDED = frozenset({C.SCHEDULE, C.WORK_DIRECT, C.CANON_RECORD})

#: A Council voice deliberates; it does not act.
COUNCIL_CAPABILITIES = frozenset({C.CANON_READ, C.ARTIFACT_READ})


#: Crafts whose tool is ``verdell_studio_craft``.
STUDIO_CRAFTS = frozenset({"unreal_level_builder", "asset_3d_preparer", "mocap_animator", "concept_artist"})


def effective_policy(member: CollectiveMember | None, autonomy: AutonomyPolicy, *,
                     mcp_servers: frozenset[str] = frozenset(), background: bool = False,
                     name: str = "", crafts: frozenset[str] = frozenset()) -> ToolPolicy:
    """The grant one execution actually gets."""
    if member is None:
        capabilities = set(VERDELL_DEFAULT)
        label = name or "verdell"
        servers = set(mcp_servers)
    elif member.tool_policy.inherits:
        capabilities = set(COLLECTIVE_DEFAULT)
        label = name or f"collective:{member.id}"
        servers = set(mcp_servers)
    else:
        capabilities = set(member.tool_policy.capabilities)
        label = name or member.tool_policy.name
        servers = set(member.tool_policy.mcp_servers) | set(mcp_servers)
    if not autonomy.delegate:
        capabilities.discard(C.DELEGATE)
    if not autonomy.reversible_edits:
        capabilities.discard(C.WORKSPACE_WRITE)
    if background:
        capabilities -= BACKGROUND_EXCLUDED
    # A craft's tool comes with the craft backing the member, never from a stored grant.
    if member is not None and "godot_2d_gameplay_engineer" in crafts:
        capabilities.add(C.GAMEPLAY_CRAFT)
    else:
        capabilities.discard(C.GAMEPLAY_CRAFT)
    if member is not None and crafts & STUDIO_CRAFTS:
        capabilities.add(C.STUDIO_CRAFT)
    else:
        capabilities.discard(C.STUDIO_CRAFT)
    return ToolPolicy(label, frozenset(capabilities), frozenset(servers))


# ── workspace access ─────────────────────────────────────────────────────────
READ = "read"
WRITE = "write"

_HOME = Path.home()
#: Never readable or writable by an agent, whatever is approved.
SECRET_PATHS = (
    _HOME / ".ssh", _HOME / ".gnupg", _HOME / ".config" / "verdell" / "secrets.env",
    _HOME / ".claude" / ".credentials.json", _HOME / ".codex" / "auth.json", _HOME / ".hermes" / ".env",
    _HOME / ".hermes" / "auth.json", _HOME / ".netrc", _HOME / ".aws", _HOME / ".docker" / "config.json",
    _HOME / ".local" / "share" / "keyrings", _HOME / ".password-store",
)
_SECRET_NAMES = {"secrets.env", ".credentials.json", "id_rsa", "id_ed25519", "id_ecdsa"}
#: Runtime-specific secret locations registered when the runtime starts (e.g. Verdell's schedule fire token).
_RUNTIME_SECRETS: set[Path] = set()


def register_secret_path(path: Path) -> None:
    _RUNTIME_SECRETS.add(Path(path))


@dataclass(frozen=True, slots=True)
class Root:
    path: Path
    mode: str  # read | write

    def as_dict(self) -> dict:
        return {"path": str(self.path), "mode": self.mode}


@dataclass(frozen=True, slots=True)
class AccessDecision:
    allowed: bool
    ask: bool = False
    reason: str = ""


def is_secret(path: Path) -> bool:
    resolved = _resolve(path)
    if resolved.name in _SECRET_NAMES:
        return True
    for secret in (*SECRET_PATHS, *_RUNTIME_SECRETS):
        secret = _resolve(secret)
        if resolved == secret or secret in resolved.parents:
            return True
    return False


def check_path(path: str, *, workspace: Path, roots: tuple[Root, ...], write: bool,
               read_outside: bool) -> AccessDecision:
    """Decide one file-tool path. Relative paths resolve against the execution workspace."""
    raw = Path(os.path.expanduser(path or "."))
    target = _resolve(raw if raw.is_absolute() else Path(workspace) / raw)
    if is_secret(target):
        return AccessDecision(False, reason="that path holds credentials and is never available to agents")
    for root in (Root(Path(workspace), WRITE), *roots):
        base = _resolve(root.path)
        if target == base or base in target.parents:
            if write and root.mode != WRITE:
                return AccessDecision(False, ask=True, reason=f"{base} is approved for reading only")
            return AccessDecision(True)
    if not write and read_outside:
        return AccessDecision(True)
    return AccessDecision(False, ask=True, reason=f"{target} is outside the approved workspaces")


def folder_to_request(path: str, workspace: Path) -> Path:
    """The folder Chris is asked to approve for a refused path: the path's project-sized ancestor."""
    raw = Path(os.path.expanduser(path or "."))
    target = _resolve(raw if raw.is_absolute() else Path(workspace) / raw)
    folder = target if target.is_dir() else target.parent
    # Ask for a meaningful folder (a repo or project), not a single deep file directory.
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists() or (candidate / "project.godot").exists() or (candidate / "pyproject.toml").exists():
            return candidate
        if candidate == _HOME or candidate.parent == candidate:
            break
    return folder


class WorkspaceAccess:
    """Approved roots, global and per project. Stored as Verdell settings."""

    def __init__(self, settings) -> None:
        self._settings = settings

    def roots(self, project_id: str = "") -> tuple[Root, ...]:
        rows = list(self._settings.get("workspace:roots:global") or [])
        if project_id:
            rows += list(self._settings.get(f"workspace:roots:{project_id}") or [])
        out: list[Root] = []
        seen = set()
        for row in rows:
            try:
                root = Root(Path(row["path"]), WRITE if row.get("mode") == WRITE else READ)
            except (KeyError, TypeError):
                continue
            key = (str(root.path), root.mode)
            if key not in seen:
                seen.add(key)
                out.append(root)
        return tuple(out)

    def grant(self, path: str | Path, mode: str = WRITE, *, project_id: str = "") -> Root:
        target = _resolve(Path(os.path.expanduser(str(path))))
        if is_secret(target):
            raise PermissionError("credential folders cannot be approved as workspaces")
        key = f"workspace:roots:{project_id}" if project_id else "workspace:roots:global"
        rows = [r for r in (self._settings.get(key) or []) if r.get("path") != str(target)]
        rows.append({"path": str(target), "mode": WRITE if mode == WRITE else READ})
        self._settings.put(key, rows)
        return Root(target, WRITE if mode == WRITE else READ)

    def revoke(self, path: str | Path, *, project_id: str = "") -> None:
        target = str(_resolve(Path(os.path.expanduser(str(path)))))
        key = f"workspace:roots:{project_id}" if project_id else "workspace:roots:global"
        self._settings.put(key, [r for r in (self._settings.get(key) or []) if r.get("path") != target])

    def listing(self, project_id: str = "") -> list[dict]:
        return [r.as_dict() for r in self.roots(project_id)]


def _resolve(path: Path) -> Path:
    try:
        return Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return Path(os.path.abspath(Path(path).expanduser()))
