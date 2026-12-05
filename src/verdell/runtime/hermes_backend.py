"""The Verdell ⇄ Hermes adapter.

THIS IS THE ONLY VERDELL MODULE THAT MAY IMPORT HERMES (enforced by tests/architecture).

Verdell decides what work means; Hermes does the work. This module turns Verdell decisions into Hermes
operations and nothing more. It knows Hermes tool names, Hermes configuration, and Hermes seams; it knows
nothing about what Iris is, what a project means, or when work is accepted.

Hermes seams used (each covered by tests/compat):
  * ``run_agent.AIAgent`` constructor kwargs, ``run_conversation``, ``steer``, ``hard_interrupt``, ``close``
  * ``toolsets.create_custom_toolset`` / ``resolve_toolset`` for structural per-grant tool sets
  * ``tools.registry.registry`` for tool availability (the capability inventory)
  * ``tools.terminal_tool.register_task_env_overrides`` / ``clear_task_env_overrides`` (cwd, execution backend)
  * ``tools.approval_detection.detect_dangerous_command`` for consequential-command classification
  * ``hermes_state.SessionDB`` for execution transcripts and resume history
  * ``cron.jobs`` / ``cron.scheduler`` / ``cron.scheduler_provider`` for scheduling (Hermes is the scheduler)
  * ``tools.process_registry.process_registry.completion_queue`` for background completions (H-005)
  * ``tools.delegate_tool_registry`` for temporary helper agents (list / interrupt)
  * ``tools.mcp_tool_discovery`` for MCP servers (Hermes is the MCP client)
  * ``tools.skills_sync`` / ``tools.skills_tool`` for skills
  * the directory-plugin seam (``$HERMES_HOME/plugins``) for the Verdell tools

Hermes imports happen inside functions so ``HERMES_HOME`` is set before Hermes reads it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import queue
import secrets
import threading
import time
from pathlib import Path

from ..collective import Capability, ToolPolicy
from ..routing import Route
from ..studio_tools import ALL_TOOL_SCHEMAS
from .bridge import BRIDGE
from .spec import ExecutionObserver, ExecutionSpec, RunResult

log = logging.getLogger("verdell.hermes")

PLUGIN_NAME = "verdell_artifacts"
C = Capability

_BROWSER_TOOLS = ("browser_navigate", "browser_snapshot", "browser_click", "browser_type", "browser_scroll",
                  "browser_back", "browser_press", "browser_get_images", "browser_vision", "browser_console")

#: Verdell capability -> Hermes tools. The single place Hermes tool names meet Verdell policy.
CAPABILITY_TOOLS: dict[Capability, tuple[str, ...]] = {
    C.WORKSPACE_READ: ("read_file", "search_files"),
    C.WORKSPACE_WRITE: ("write_file", "patch"),
    C.ARTIFACT_READ: ("verdell_artifact_read", "verdell_artifact_versions", "verdell_materials"),
    C.ARTIFACT_INSPECT: ("verdell_artifact_inspect",),
    C.ARTIFACT_SUBMIT: ("verdell_artifact_submit",),
    C.TERMINAL: ("terminal", "process_manage"),
    C.WEB_RESEARCH: ("web_search", "web_extract"),
    C.BROWSER: _BROWSER_TOOLS,
    # Looking goes through Verdell: natively when the member's model takes images, else the explicit vision route.
    C.VISION: ("verdell_look",),
    C.IMAGE_GENERATE: ("image_generate",),
    C.CODE_EXECUTE: ("execute_code",),
    C.DELEGATE: ("delegate_task",),
    C.SKILLS: ("skills_list", "skill_view"),
    C.MEMORY: ("memory",),
    C.PLANNING: ("todo_list",),
    C.SESSION_RECALL: ("session_search",),
    C.SCHEDULE: ("verdell_schedule",),
    C.WORK_DIRECT: ("verdell_work",),
    C.CANON_READ: ("verdell_canon",),
    C.CANON_PROPOSE: ("verdell_canon",),
    C.CANON_RECORD: ("verdell_canon",),
    C.REFERENCE_ADD: ("verdell_reference_add",),
    C.GODOT: ("verdell_godot",),
    C.GAMEPLAY_CRAFT: ("verdell_gameplay",),
    C.STUDIO_CRAFT: ("verdell_studio_craft",),
}
#: Verdell's record names acts by these, whichever runtime performed them; other adapters import them from here.
READ_TOOL, WRITE_TOOL, SEARCH_TOOL, PATCH_TOOL, COMMAND_TOOL = (
    "read_file", "write_file", "search_files", "patch", "terminal")
FILE_PATH_ARGS = {"read_file": "path", "write_file": "path", "search_files": "path", "patch": "path"}
WRITE_TOOLS = ("write_file", "patch")
COMMAND_ARGS = {"terminal": "command"}
SUPPORTED_API_MODES = {"chat_completions", "anthropic_messages", "codex_responses"}
PROVIDER_ALIAS = {
    "claude-code": "anthropic",
    "codex": "openai-codex",
    "ollama": "custom",
    "local": "custom",
    "openai_compatible": "custom",
}
SUBSCRIPTION_PROVIDERS = {"openai-codex", "xai-oauth"}

#: How a running tool reads in ACTIVE. Plain words, never tool names.
_ACTIVITY = {
    "read_file": "Reading files", "search_files": "Searching files", "write_file": "Writing files",
    "patch": "Editing files", "terminal": "Running a command", "process_manage": "Managing a process",
    "web_search": "Searching the web", "web_extract": "Reading web pages", "vision_analyze": "Looking at an image",
    "image_generate": "Generating an image", "execute_code": "Running code", "delegate_task": "Bringing in a helper",
    "skills_list": "Checking skills", "skill_view": "Reading a skill", "memory": "Updating notes",
    "todo_list": "Planning steps", "session_search": "Recalling earlier work",
    "verdell_artifact_submit": "Filing work", "verdell_artifact_read": "Reading project work",
    "verdell_artifact_inspect": "Inspecting project work", "verdell_schedule": "Arranging a schedule",
    "verdell_work": "Directing the Collective", "verdell_canon": "Consulting Canon",
    "verdell_reference_add": "Filing a reference", "verdell_gameplay": "Playtesting the game",
    "verdell_look": "Looking at an image",
    "verdell_godot": "Working with the Godot project", "verdell_artifact_versions": "Comparing versions",
    "verdell_materials": "Using project materials", "verdell_studio_craft": "Checking the work",
}

_CONFIG = """# Managed by Verdell (verdell.runtime.hermes_backend). This HERMES_HOME belongs to Verdell executions.
plugins:
  enabled: [{plugin}]
  # H-003: bounded hook calls can fail closed under concurrency; Verdell's hook is fast and runs inline.
  hook_callback_timeout: 0
security:
  allow_lazy_installs: false
tools:
  # Hermes defers plugin tools behind tool_search/tool_describe/tool_call by default. Verdell grants small
  # structural toolsets per member, so every granted tool is presented directly.
  tool_search:
    enabled: "off"
auxiliary:
  # No silent model substitution: Verdell's routes decide which model runs. Side tasks that would call a
  # model outside the route (session titles, post-turn review forks) are off, and the auxiliary chain may
  # never step onto a paid OpenRouter lane on its own.
  free_only: true
  title_generation:
    enabled: false
  background_review:
    enabled: false
browser:
  # The built-in browser tools (agent-browser + local Chromium), which Verdell grants as one capability.
  # Hermes's default would switch to the Browser Use CLI whenever uvx exists, fetching it on first use.
  backend: "off"
"""
_PLUGIN_MANIFEST = (f"name: {PLUGIN_NAME}\nversion: 0.2.0\ndescription: Verdell tools, workspace confinement "
                    "and consequential-command gating\nhooks:\n  - pre_tool_call\n  - subagent_start\n")
_PLUGIN_SHIM = "from verdell.runtime.hermes_plugin import register  # noqa: F401\n"
_IDENTITY_NOTE = ("You are running inside Verdell. Your identity, role and the work you are doing are given to you "
                  "for each task; follow them.\n")

_process_lock = threading.Lock()
_process_home: Path | None = None


class HermesRuntimeError(RuntimeError):
    pass


class RuntimeNotRunning(HermesRuntimeError):
    """Work was asked for before this process started its runtime. Said in words a person can act on."""

    MESSAGE = "Verdell's workers are not running right now. Restart Verdell, then try again."

    def __init__(self, detail: str = ""):
        super().__init__(self.MESSAGE)
        self.detail = detail


class HermesBackend:
    """One per Hermes home. Hermes reads ``HERMES_HOME`` process-wide, so a process serves one home."""

    def __init__(self, hermes_home: Path) -> None:
        self.home = Path(hermes_home).resolve()
        self._session_db = None
        self._mcp_servers: dict[str, dict] = {}
        #: Models Chris declared able to see images (for local/custom models the catalog does not know).
        self._vision_models: dict[str, list[str]] = {}
        self._pump: threading.Thread | None = None
        self._pump_stop = threading.Event()
        self._completion_listeners: list = []
        self._ticker: threading.Thread | None = None
        self._ticker_stop = threading.Event()

    # ── setup ────────────────────────────────────────────────────────────────
    def configure(self, *, mcp_servers: dict[str, dict] | None = None,
                  vision_models: dict[str, list[str]] | None = None) -> "HermesBackend":
        global _process_home
        if mcp_servers is not None:
            self._mcp_servers = {k: dict(v) for k, v in mcp_servers.items()}
        if vision_models is not None:
            self._vision_models = {k: list(v) for k, v in vision_models.items()}
        with _process_lock:
            if _process_home is not None and _process_home != self.home:
                raise HermesRuntimeError(f"this process already serves Hermes home {_process_home}")
            first = _process_home is None
            if first:
                self._write_home()
                os.environ["HERMES_HOME"] = str(self.home)
                import model_tools  # noqa: F401  (plugin discovery happens on this import)
                from tools.registry import registry
                missing = [name for name in ALL_TOOL_SCHEMAS if registry.get_entry(name) is None]
                if missing:
                    raise HermesRuntimeError(f"Hermes did not register Verdell tools {missing}; plugin seam changed?")
                _process_home = self.home
            BRIDGE.file_path_args = dict(FILE_PATH_ARGS)
            BRIDGE.write_tools = frozenset(WRITE_TOOLS)
            BRIDGE.command_args = dict(COMMAND_ARGS)
            BRIDGE.dangerous_command = HermesBackend.dangerous_command
            from ..access import register_secret_path
            for secret in ("verdell", "auth.json", ".env", "auth.lock"):
                register_secret_path(self.home / secret)
        if self._session_db is None:
            from hermes_state import SessionDB
            self._session_db = _shared_session_db(self.home, SessionDB)
        return self

    def _write_home(self) -> None:
        plugin_dir = self.home / "plugins" / PLUGIN_NAME
        plugin_dir.mkdir(parents=True, exist_ok=True)
        config = self.home / "config.yaml"
        if config.exists() and "Managed by Verdell" not in config.read_text():
            raise HermesRuntimeError(f"{config} exists and is not Verdell-managed; refusing to overwrite it")
        config.write_text(self.config_text())
        (plugin_dir / "plugin.yaml").write_text(_PLUGIN_MANIFEST)
        (plugin_dir / "__init__.py").write_text(_PLUGIN_SHIM)
        identity = self.home / "SOUL.md"
        if not identity.exists():
            identity.write_text(_IDENTITY_NOTE)
        (self.home / "verdell").mkdir(parents=True, exist_ok=True)
        (self.home / "scripts").mkdir(parents=True, exist_ok=True)

    def config_text(self) -> str:
        import yaml
        text = _CONFIG.format(plugin=PLUGIN_NAME)
        extra: dict = {}
        if self._mcp_servers:
            extra["mcp_servers"] = self._mcp_servers
        if self._vision_models:
            extra["providers"] = {HermesBackend.hermes_provider_id(provider): {
                "models": {model: {"supports_vision": True} for model in models}}
                for provider, models in sorted(self._vision_models.items()) if models}
        if extra:
            text += "# Verdell-managed integrations (Settings → Integrations)\n" + yaml.safe_dump(extra, sort_keys=True)
        return text

    def set_vision_models(self, models: dict[str, list[str]]) -> None:
        """Declare which provider models can see images (written into the managed Hermes config)."""
        wanted = {k: list(v) for k, v in models.items() if v}
        if wanted == self._vision_models:
            return
        self._vision_models = wanted
        if self.configured:
            (self.home / "config.yaml").write_text(self.config_text())

    def set_mcp_servers(self, servers: dict[str, dict]) -> list[str]:
        """Rewrite the managed MCP section and connect newly added servers through Hermes."""
        self._mcp_servers = {k: dict(v) for k, v in servers.items()}
        if not self.configured:
            return []
        (self.home / "config.yaml").write_text(self.config_text())
        if not servers:
            return []
        try:
            from tools.mcp_tool_discovery import register_mcp_servers
            return list(register_mcp_servers(dict(self._mcp_servers)) or [])
        except Exception as exc:  # a broken MCP server is an integration state, not a Verdell crash
            log.info("MCP registration failed: %s", exc)
            return []

    def mcp_status(self) -> list[dict]:
        if not self._mcp_servers or not self.configured:
            return []
        try:
            from tools.mcp_tool_discovery import get_mcp_status
            return list(get_mcp_status(dict(self._mcp_servers)))
        except Exception as exc:
            return [{"name": name, "status": "failed", "error": str(exc), "tools": 0} for name in self._mcp_servers]

    def connect_mcp(self) -> list[str]:
        if not self._mcp_servers or not self.configured:
            return []
        try:
            from tools.mcp_tool_discovery import register_mcp_servers
            return list(register_mcp_servers(dict(self._mcp_servers)) or [])
        except Exception as exc:
            log.info("MCP connection failed: %s", exc)
            return []

    def connect_mcp_in_background(self, attempts: int = 5) -> None:
        """Connect configured MCP servers without blocking startup; retry servers that fail to come up.

        A server can fail on first contact (a cold npx start, an editor that is still loading). Hermes keeps its own
        geometric cooldown between attempts; this only asks again after that cooldown, a bounded number of times.
        """
        def run() -> None:
            for attempt in range(attempts):
                if attempt:
                    time.sleep(35 * attempt)
                self.connect_mcp()
                pending = [s for s in self.mcp_status() if s.get("status") != "connected" and not s.get("disabled")]
                if not pending:
                    return
                log.info("MCP servers not connected yet (attempt %d): %s", attempt + 1,
                         ", ".join(f"{s.get('name')}={s.get('error') or s.get('status')}" for s in pending))

        threading.Thread(target=run, name="verdell-mcp-connect", daemon=True).start()

    @staticmethod
    def mcp_sdk_installed() -> bool:
        return importlib.util.find_spec("mcp") is not None

    def mcp_tools(self, server: str) -> tuple[str, ...]:
        if not self.configured:
            return ()
        try:
            from tools.registry import registry
            return tuple(sorted(registry.get_tool_names_for_toolset(f"mcp-{server}") or ()))
        except Exception:
            return ()

    def sync_skills(self) -> int:
        """Seed Hermes's bundled skills into Verdell's Hermes home (Hermes does this on first CLI run)."""
        if not self.configured:
            return 0
        try:
            from tools.skills_sync import sync_skills
            result = sync_skills(quiet=True) or {}
            return len(result.get("copied") or ()) + len(result.get("updated") or ())
        except Exception as exc:
            log.info("skills sync failed: %s", exc)
            return 0

    def skills(self) -> list[dict]:
        if not self.configured:
            return []
        try:
            from tools.skills_tool import skills_list
            payload = json.loads(skills_list())
            rows = payload.get("skills") if isinstance(payload, dict) else payload
            out = []
            for row in rows or []:
                if isinstance(row, dict):
                    out.append({"name": str(row.get("name") or ""), "description": str(row.get("description") or ""),
                                "category": str(row.get("category") or "")})
            return out
        except Exception:
            return []

    # ── policy & capabilities ────────────────────────────────────────────────
    def tools_for(self, policy: ToolPolicy) -> tuple[str, ...]:
        tools = {tool for cap in policy.capabilities for tool in CAPABILITY_TOOLS.get(cap, ())}
        for server in policy.mcp_servers:
            tools.update(self.mcp_tools(server))
        return tuple(sorted(tools))

    def toolset_for(self, policy: ToolPolicy) -> str:
        import toolsets
        tools = self.tools_for(policy)
        name = "verdell-policy-" + hashlib.sha256("\n".join(tools).encode()).hexdigest()[:12]
        if toolsets.get_toolset(name) is None:
            toolsets.create_custom_toolset(name, f"Verdell tool policy {policy.name}", tools=list(tools))
        return name

    @property
    def configured(self) -> bool:
        """Hermes is loaded for this home. Nothing may import Hermes before this (HERMES_HOME is process-wide)."""
        return _process_home == self.home and self._session_db is not None

    def capability_inventory(self) -> list[dict]:
        """What Hermes can actually do right now, in Verdell vocabulary. Never probes the network."""
        if not self.configured:
            return []
        from tools.registry import registry
        out = []
        for cap, tools in CAPABILITY_TOOLS.items():
            if all(t.startswith("verdell_") for t in tools):
                continue
            available, missing = [], []
            for tool in tools:
                entry = registry.get_entry(tool)
                ok = False
                if entry is not None:
                    try:
                        check = getattr(entry, "check_fn", None)
                        ok = bool(check()) if callable(check) else True
                    except Exception:
                        ok = False
                (available if ok else missing).append(tool)
            out.append({"capability": cap.value, "available": bool(available), "tools": len(tools),
                        "ready_tools": len(available), "detail": _capability_detail(cap, bool(available))})
        if self._mcp_servers:
            for status in self.mcp_status():
                out.append({"capability": f"mcp:{status.get('name')}", "available": status.get("status") == "connected",
                            "tools": int(status.get("tools") or 0), "ready_tools": int(status.get("tools") or 0),
                            "detail": status.get("error") or status.get("status") or ""})
        return out

    def image_backends(self) -> list[dict]:
        """Runtime image-generation backends (Codex, FAL, …). Empty when discovery is off or Hermes is not loaded.

        Capability-driven: a provider id, not a named worker. Codex is one backend; Luna is a model that may
        voice a worker, not a hard-coded image path.
        """
        from ..codex_models import discovery_disabled
        if discovery_disabled() or not self.configured:
            return []
        try:
            from agent.image_gen_registry import list_providers
            from hermes_cli.plugins import _ensure_plugins_discovered
            _ensure_plugins_discovered()
        except Exception as exc:
            log.info("image backend discovery failed: %s", exc)
            return []
        out = []
        try:
            providers = list_providers()
        except Exception as exc:
            log.info("image backend list failed: %s", exc)
            return []
        for provider in providers:
            ident = str(getattr(provider, "name", "") or "").strip()
            if not ident:
                continue
            available, reason = False, ""
            try:
                available = bool(provider.is_available())
            except Exception as exc:
                reason = str(exc)[:200]
            if ident in {"openai-codex", "codex"} and not available and HermesBackend._codex_token():
                # Verdell already resolved Codex CLI OAuth; the image plugin's own reader may not.
                available, reason = True, ""
            caps: dict = {}
            try:
                caps = provider.capabilities() or {}
            except Exception:
                caps = {}
            modalities = [str(m).lower() for m in (caps.get("modalities") or ())]
            if not available and not reason:
                reason = "image backend is not authenticated or not configured"
            out.append({
                "id": ident,
                "label": str(getattr(provider, "display_name", None) or ident),
                "available": available,
                "unavailable_reason": reason,
                "supports_edit": "image" in modalities or int(caps.get("max_reference_images") or 0) > 0,
                "max_reference_images": int(caps.get("max_reference_images") or 0),
            })
        return out

    def generate_image(self, prompt: str, *, provider: str = "", references: tuple[str, ...] = (),
                       aspect_ratio: str = "square") -> dict:
        """Generate or edit one image through a runtime backend. Returns path, provider, model.

        ``provider`` is a backend id from :meth:`image_backends` (e.g. ``openai-codex``), never a
        Collective member or a model slug such as Luna.
        """
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("an image concept needs a prompt")
        from hermes_cli.plugins import _ensure_plugins_discovered
        from agent.image_gen_registry import get_provider, list_providers
        _ensure_plugins_discovered()
        chosen = None
        wanted = (provider or "").strip()
        if wanted:
            chosen = get_provider(wanted)
            if chosen is None:
                _ensure_plugins_discovered(force=True)
                chosen = get_provider(wanted)
            if chosen is None:
                raise RuntimeError(f"no image backend {wanted!r} is registered")
        else:
            available = []
            for item in list_providers():
                try:
                    if item.is_available():
                        available.append(item)
                except Exception:
                    continue
            if not available:
                raise RuntimeError("no image generation backend is available")
            preferred = next((p for p in available if getattr(p, "name", "") == "openai-codex"), None)
            chosen = preferred or available[0]
        kwargs: dict = {"prompt": prompt, "aspect_ratio": aspect_ratio or "square"}
        refs = [str(path) for path in references if str(path).strip()]
        if refs:
            kwargs["image_url"] = refs[0]
            if len(refs) > 1:
                kwargs["reference_image_urls"] = refs[1:]
        restore = None
        name = str(getattr(chosen, "name", wanted) or "")
        if name in {"openai-codex", "codex"}:
            restore = HermesBackend._borrow_codex_token_for_image_gen()
        try:
            result = chosen.generate(**kwargs)
        except TypeError:
            if "image_url" in kwargs:
                raise RuntimeError(f"image backend {name or wanted!r} does not support reference edits")
            result = chosen.generate(prompt, aspect_ratio or "square")
        finally:
            if restore is not None:
                restore()
        if not isinstance(result, dict) or not result.get("success"):
            error = (result or {}).get("error") if isinstance(result, dict) else "image generation failed"
            raise RuntimeError(str(error) or "image generation failed")
        path = str(result.get("image") or "")
        if not path:
            raise RuntimeError("image generation returned no file")
        return {"path": path, "provider": str(result.get("provider") or getattr(chosen, "name", "")),
                "model": str(result.get("model") or ""), "prompt": str(result.get("prompt") or prompt),
                "extra": result}

    @staticmethod
    def _borrow_codex_token_for_image_gen():
        """The Codex image plugin reads ``agent.auxiliary_client`` tokens; Verdell resolved CLI OAuth separately."""
        token = HermesBackend._codex_token()
        if not token:
            return None
        try:
            import agent.auxiliary_client as aux
        except Exception:
            return None
        previous = getattr(aux, "_read_codex_access_token", None)
        aux._read_codex_access_token = lambda: token
        def restore() -> None:
            if previous is None:
                try:
                    delattr(aux, "_read_codex_access_token")
                except Exception:
                    pass
            else:
                aux._read_codex_access_token = previous
        return restore

    @staticmethod
    def describe_tool(tool_name: str, args: dict | None = None) -> str:
        if tool_name.startswith("mcp_") or tool_name.startswith("mcp-"):
            return "Working through a connected tool"
        if tool_name.startswith("browser_"):
            return "Using the browser"
        base = _ACTIVITY.get(tool_name, "Working")
        if tool_name == "terminal" and isinstance(args, dict) and args.get("command"):
            command = " ".join(str(args["command"]).split())[:60]
            return f"Running `{command}`"
        if tool_name == "web_search" and isinstance(args, dict) and args.get("query"):
            return f"Searching the web for “{str(args['query'])[:60]}”"
        return base

    @staticmethod
    def written_paths(tool_events: list[dict]) -> list[str]:
        """Paths the runtime actually wrote during an execution (completed write events, executed tool names)."""
        out: list[str] = []
        for event in tool_events:
            if event.get("phase") != "complete" or event.get("executed_tool") not in WRITE_TOOLS:
                continue
            path = str((event.get("args") or {}).get("path") or "")
            if path and "<" not in path and path not in out:
                out.append(path)
        return out

    @staticmethod
    def dangerous_command(command: str) -> tuple[bool, str]:
        try:
            from tools.approval_detection import detect_dangerous_command
            dangerous, _key, description = detect_dangerous_command(command)
            return bool(dangerous), str(description or "")
        except Exception:
            return False, ""

    @staticmethod
    def hermes_provider_id(provider: str) -> str:
        name = (provider or "").strip().lower()
        return PROVIDER_ALIAS.get(name, name)

    @staticmethod
    def anthropic_sdk_installed() -> bool:
        return importlib.util.find_spec("anthropic") is not None

    @staticmethod
    def provider_supported(provider: str, api_mode: str) -> bool:
        if api_mode not in SUPPORTED_API_MODES:
            return False
        if api_mode == "anthropic_messages" and not HermesBackend.anthropic_sdk_installed():
            return False
        canonical = HermesBackend.hermes_provider_id(provider)
        if canonical in ("", "custom", "local") or canonical.startswith("custom:"):
            return True
        from hermes_cli.auth import PROVIDER_REGISTRY, is_runtime_provider_routable
        from hermes_cli.providers import normalize_provider
        name = normalize_provider(canonical)
        return is_runtime_provider_routable(name) or name in PROVIDER_REGISTRY

    @staticmethod
    def supports_route(route: Route) -> str | None:
        if route.api_mode not in SUPPORTED_API_MODES:
            return f"api_mode {route.api_mode!r} is not supported by the Verdell Hermes adapter"
        if route.api_mode == "anthropic_messages" and not HermesBackend.anthropic_sdk_installed():
            # H-002: without this check Hermes may report missing credentials or fall back to OpenAI wire.
            return "the anthropic SDK is not installed"
        provider = HermesBackend.hermes_provider_id(route.provider)
        if route.base_url or route.base_url_env:
            return None
        if provider in ("", "custom", "local"):
            return "custom/local routes require base_url_env"
        from hermes_cli.auth import PROVIDER_REGISTRY, is_runtime_provider_routable
        from hermes_cli.providers import normalize_provider
        canonical = normalize_provider(provider)
        if not is_runtime_provider_routable(canonical) and canonical not in PROVIDER_REGISTRY:
            return f"unknown provider {route.provider!r}"
        listed = PROVIDER_REGISTRY.get(canonical)
        if (listed is not None and listed.auth_type not in ("api_key",) and not listed.api_key_env_vars
                and canonical not in SUBSCRIPTION_PROVIDERS):
            return (f"provider {route.provider!r} uses {listed.auth_type} auth; "
                    "Verdell routes require an API key via credential_env")
        if not route.base_url and HermesBackend.default_base_url(route) == "":
            return f"provider {route.provider!r} has no default endpoint"
        return None

    @staticmethod
    def default_base_url(route: Route) -> str:
        """Catalog endpoint for a named Hermes provider. Empty if Verdell must not guess."""
        if (route.base_url or "").strip():
            return route.base_url.strip()
        from hermes_cli.auth import PROVIDER_REGISTRY
        from hermes_cli.providers import normalize_provider
        canonical = normalize_provider(HermesBackend.hermes_provider_id(route.provider))
        if canonical == "openrouter":
            from hermes_constants import OPENROUTER_BASE_URL
            return OPENROUTER_BASE_URL
        listed = PROVIDER_REGISTRY.get(canonical)
        return (listed.inference_base_url or "").strip() if listed else ""

    @staticmethod
    def runtime_secret(route: Route) -> str | None:
        """Subscription/local credential for a route with no credential_env. None = not this kind of route."""
        provider = HermesBackend.hermes_provider_id(route.provider)
        account = (route.account or "").strip().lower()
        if account in ("openai-codex", "codex") or provider == "openai-codex":
            return HermesBackend._codex_token()
        if account == "claude-code" or route.provider.strip().lower() == "claude-code":
            return HermesBackend._claude_token()
        if account == "xai-oauth" or provider == "xai-oauth":
            return HermesBackend._grok_token()
        if account in ("ollama", "local"):
            return "ollama"
        return None

    @staticmethod
    def _grok_token() -> str:
        """Grok subscription sign-in held in this Hermes home (``hermes auth add xai-oauth``); refreshed by Hermes."""
        try:
            from hermes_cli.auth import resolve_xai_oauth_runtime_credentials
            creds = resolve_xai_oauth_runtime_credentials() or {}
            return str(creds.get("api_key") or "")
        except Exception:
            return ""

    @staticmethod
    def grok_status() -> dict:
        token = HermesBackend._grok_token()
        return {"authenticated": bool(token), "subscription": "SuperGrok" if token else "",
                "reason": "" if token else "Sign-in required", "models": []}

    @staticmethod
    def _codex_token() -> str:
        try:
            from hermes_cli.auth_codex import _import_codex_cli_tokens, resolve_codex_runtime_credentials
            try:
                creds = resolve_codex_runtime_credentials()
                token = str((creds or {}).get("api_key") or (creds or {}).get("access_token") or "")
                if token:
                    return token
            except Exception:
                pass
            imported = _import_codex_cli_tokens() or {}
            return str(imported.get("access_token") or "")
        except Exception:
            return ""

    @staticmethod
    def _claude_token() -> str:
        try:
            from agent.anthropic_credentials import is_claude_code_token_valid, read_claude_code_credentials
            creds = read_claude_code_credentials() or {}
            if creds and is_claude_code_token_valid(creds):
                return str(creds.get("accessToken") or creds.get("access_token") or "")
            return str(creds.get("accessToken") or creds.get("access_token") or "")
        except Exception:
            return ""

    @staticmethod
    def codex_status() -> dict:
        token = HermesBackend._codex_token()
        return {"authenticated": bool(token), "subscription": "ChatGPT" if token else "",
                "reason": "" if token else "Sign-in required", "models": []}

    @staticmethod
    def claude_status() -> dict:
        token = HermesBackend._claude_token()
        return {"authenticated": bool(token), "subscription": "Claude" if token else "",
                "reason": "" if token else "Sign-in required",
                "sdk_available": HermesBackend.anthropic_sdk_installed()}

    @staticmethod
    def agent_kwargs(spec: ExecutionSpec) -> dict:
        """Exact AIAgent constructor kwargs for this spec. Provider/model are explicit; no auto route."""
        route = spec.route
        provider = HermesBackend.hermes_provider_id(route.route.provider)
        model = route.route.model
        account = (route.account or route.route.account or "").strip().lower()
        if account == "claude-code" or route.route.provider.strip().lower() == "claude-code":
            from ..models_catalog import resolve_model
            model = resolve_model("claude-code", model)
        memory = Capability.MEMORY in spec.tool_policy.capabilities
        return {
            "base_url": route.base_url, "api_key": route.api_key, "provider": provider,
            "api_mode": route.route.api_mode, "model": model,
            "max_iterations": spec.max_iterations, "quiet_mode": True,
            "ephemeral_system_prompt": spec.system_prompt, "skip_context_files": True, "skip_memory": not memory,
            "skip_background_review": True, "save_trajectories": False, "fallback_model": None,
        }

    @staticmethod
    def observed_runtime_identity(agent) -> tuple[str, str]:
        """Provider/model the runtime is actually using (post-alias). Empty means unobserved."""
        provider = str(getattr(agent, "provider", "") or "").strip()
        model = str(getattr(agent, "model", "") or "").strip()
        return provider, model

    @staticmethod
    def native_vision(provider: str, model: str) -> bool:
        """Does this provider+model take images in tool results (so a member can see natively)?"""
        if not provider or not model:
            return False
        try:
            from agent.image_routing import _lookup_supports_vision
            from hermes_cli.config import load_config
            from tools.vision_tools import _profile_rejects_tool_media
            canonical = HermesBackend.hermes_provider_id(provider)
            if _profile_rejects_tool_media(canonical):
                return False
            return _lookup_supports_vision(canonical, model, load_config()) is True
        except Exception:
            return False

    def media_cache_dirs(self) -> tuple[Path, ...]:
        """Where the runtime keeps images tools returned (MCP screenshots, browser screenshots)."""
        return tuple(self.home / name for name in ("cache", "image_cache", "browser_screenshots"))

    @staticmethod
    def image_data_url(path: Path) -> str:
        """An image as a data URL sized for a model's context (Hermes's own embed policy)."""
        from tools.vision_tools import _EMBED_MAX_DIMENSION, _resize_image_for_vision
        from tools.vision_tools_history_budget import resolve_embed_target_bytes
        return _resize_image_for_vision(Path(path), max_base64_bytes=resolve_embed_target_bytes(),
                                        max_dimension=_EMBED_MAX_DIMENSION, force_jpeg=True)

    @staticmethod
    def write_tools() -> tuple[str, ...]:
        return WRITE_TOOLS

    # ── execution ────────────────────────────────────────────────────────────
    def start(self, spec: ExecutionSpec, observer: ExecutionObserver) -> "HermesRun":
        if self._session_db is None:
            raise RuntimeNotRunning("configure() the backend before starting executions")
        return HermesRun(self, spec, observer)

    def transcript(self, session_id: str) -> list[dict]:
        return [{"id": r.get("id"), "role": r.get("role"), "content": r.get("content"), "tool_name": r.get("tool_name")}
                for r in self._session_db.get_messages(session_id)]

    def session_row(self, session_id: str) -> dict:
        return dict(self._session_db.get_session(session_id) or {})

    # ── temporary helper agents (Hermes delegation) ──────────────────────────
    @staticmethod
    def helpers(parent_session_id: str) -> list[dict]:
        """Live helper agents spawned inside one execution. Not Collective members; never shown as such."""
        if _process_home is None:
            return []
        try:
            from tools.delegate_tool_registry import list_active_subagents
            return [{"id": r.get("subagent_id"), "goal": str(r.get("goal") or "")[:200], "status": r.get("status"),
                     "started_at": r.get("started_at")}
                    for r in list_active_subagents() if r.get("owner_agent_session_id") == parent_session_id]
        except Exception:
            return []

    @staticmethod
    def stop_helpers(parent_session_id: str) -> int:
        """Interrupting a parent does not stop its background helpers (H-005); stop them explicitly."""
        stopped = 0
        try:
            from tools.delegate_tool_registry import interrupt_subagent
            for helper in HermesBackend.helpers(parent_session_id):
                if helper.get("id") and interrupt_subagent(helper["id"]):
                    stopped += 1
        except Exception:
            pass
        return stopped

    # ── background completions (Hermes → Verdell) ────────────────────────────
    def on_completion(self, listener) -> None:
        """``listener(session_id, text, event_type)`` for helper results and background process exits."""
        self._completion_listeners.append(listener)
        if self._pump is None:
            self._pump = threading.Thread(target=self._drain_completions, name="verdell-hermes-completions",
                                          daemon=True)
            self._pump.start()

    def _drain_completions(self) -> None:
        from tools.process_registry import process_registry
        from tools.process_registry_notifications import format_process_notification
        while not self._pump_stop.is_set():
            try:
                event = process_registry.completion_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            except Exception:
                time.sleep(0.5)
                continue
            try:
                session_id = str(event.get("parent_session_id") or event.get("owner_session_id")
                                 or event.get("session_key") or "")
                text = format_process_notification(event) or ""
                for listener in list(self._completion_listeners):
                    listener(session_id, text, str(event.get("type") or "completion"), event)
            except Exception:
                log.exception("completion delivery failed")

    # ── scheduling (Hermes cron is the scheduler) ────────────────────────────
    def _require_configured(self) -> None:
        if not self.configured:
            raise RuntimeNotRunning("the Hermes runtime is not started in this process")

    def endpoint_file(self) -> Path:
        return self.home / "verdell" / "endpoint.json"

    def publish_endpoint(self, url: str) -> str:
        """Tell schedule scripts how to reach this Verdell process. Returns the fire token."""
        path = self.endpoint_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        token = ""
        if path.exists():
            try:
                token = json.loads(path.read_text()).get("token", "")
            except ValueError:
                token = ""
        token = token or secrets.token_urlsafe(24)
        path.write_text(json.dumps({"url": url.rstrip("/"), "token": token}))
        os.chmod(path, 0o600)
        return token

    def fire_token(self) -> str:
        try:
            return json.loads(self.endpoint_file().read_text()).get("token", "")
        except (OSError, ValueError):
            return ""

    def _script_name(self, schedule_id: str) -> str:
        return f"verdell_schedule_{schedule_id}.py"

    def _write_fire_script(self, schedule_id: str) -> str:
        name = self._script_name(schedule_id)
        (self.home / "scripts").mkdir(parents=True, exist_ok=True)
        (self.home / "scripts" / name).write_text(_FIRE_SCRIPT.replace("__SCHEDULE_ID__", schedule_id))
        return name

    def cron_create(self, *, schedule_id: str, name: str, schedule: str, repeat: int | None = None,
                    paused: bool = False) -> dict:
        self._require_configured()
        from cron.jobs import create_job
        script = self._write_fire_script(schedule_id)
        return create_job(prompt=None, schedule=schedule, name=name, repeat=repeat, deliver="local",
                          script=script, no_agent=True, paused=paused)

    def cron_parse(self, schedule: str) -> dict:
        self._require_configured()
        from cron.jobs import parse_schedule
        return parse_schedule(schedule)

    def cron_get(self, job_id: str) -> dict | None:
        self._require_configured()
        from cron.jobs import get_job
        return get_job(job_id)

    def cron_update(self, job_id: str, updates: dict) -> dict | None:
        self._require_configured()
        from cron.jobs import update_job
        return update_job(job_id, updates)

    def cron_pause(self, job_id: str) -> dict | None:
        self._require_configured()
        from cron.jobs import pause_job
        return pause_job(job_id, reason="paused in Verdell")

    def cron_resume(self, job_id: str) -> dict | None:
        self._require_configured()
        from cron.jobs import resume_job
        return resume_job(job_id)

    def cron_remove(self, job_id: str, schedule_id: str = "") -> bool:
        self._require_configured()
        from cron.jobs import remove_job
        removed = bool(remove_job(job_id))
        if schedule_id:
            script = self.home / "scripts" / self._script_name(schedule_id)
            script.unlink(missing_ok=True)
        return removed

    def cron_trigger(self, job_id: str) -> dict | None:
        self._require_configured()
        from cron.jobs import trigger_job
        return trigger_job(job_id)

    def cron_tick(self) -> int:
        self._require_configured()
        from cron.scheduler import tick
        return int(tick(verbose=False, sync=True) or 0)

    def cron_last_output(self, job_id: str) -> str:
        self._require_configured()
        from cron.jobs import get_cron_output_dir
        folder = get_cron_output_dir() / job_id
        if not folder.is_dir():
            return ""
        files = sorted(folder.glob("*.md"))
        return files[-1].read_text(errors="replace")[:8000] if files else ""

    def start_scheduler(self, interval: int = 30) -> None:
        """Run Hermes's in-process cron ticker for this Verdell process."""
        if self._ticker is not None:
            return

        def run() -> None:
            try:
                from cron.scheduler_provider import resolve_cron_scheduler
                resolve_cron_scheduler().start(self._ticker_stop, interval=interval)
            except Exception:
                log.exception("Hermes cron ticker stopped")

        self._ticker = threading.Thread(target=run, name="verdell-hermes-cron", daemon=True)
        self._ticker.start()

    def stop_background(self) -> None:
        self._ticker_stop.set()
        self._pump_stop.set()
        if self._mcp_servers and self.configured:
            try:
                from tools.mcp_tool_lifecycle import shutdown_mcp_servers
                shutdown_mcp_servers()  # MCP server processes (e.g. the Godot bridge) end with Verdell
            except Exception as exc:
                log.info("MCP shutdown: %s", exc)

    @property
    def scheduler_running(self) -> bool:
        return self._ticker is not None and self._ticker.is_alive()


_FIRE_SCRIPT = '''# Managed by Verdell: fires one Verdell schedule through the running Verdell application.
# Hermes cron decides *when*; Verdell runs the work so it keeps its identity, route and grants.
import json, pathlib, sys, urllib.error, urllib.request

home = pathlib.Path(__file__).resolve().parent.parent
try:
    endpoint = json.loads((home / "verdell" / "endpoint.json").read_text())
except Exception as exc:
    print(f"Verdell is not running (no endpoint): {exc}")
    sys.exit(1)
request = urllib.request.Request(
    endpoint["url"] + "/v1/schedules/__SCHEDULE_ID__/fire", data=b"{}", method="POST",
    headers={"Content-Type": "application/json", "X-Verdell-Fire-Token": endpoint.get("token", "")})
try:
    with urllib.request.urlopen(request, timeout=3300) as response:
        body = json.loads(response.read() or b"{}")
except urllib.error.HTTPError as exc:
    print(f"Verdell refused the scheduled run: {exc.code} {exc.read()[:400]!r}")
    sys.exit(1)
except Exception as exc:
    print(f"Verdell could not be reached: {exc}")
    sys.exit(1)
print(body.get("summary") or "")
sys.exit(0 if body.get("ok") else 1)
'''


def _capability_detail(cap: Capability, available: bool) -> str:
    if available:
        return "ready"
    return {
        C.WEB_RESEARCH: "no web search backend is reachable",
        C.BROWSER: "the browser runtime is not installed",
        C.VISION: "no vision-capable auxiliary model is configured",
        C.IMAGE_GENERATE: "no image generation provider is configured",
        C.MEMORY: "runtime memory is unavailable",
    }.get(cap, "unavailable in this runtime")


_session_dbs: dict[Path, object] = {}


def _shared_session_db(home: Path, factory):
    with _process_lock:
        if home not in _session_dbs:
            _session_dbs[home] = factory(db_path=home / "state.db")
        return _session_dbs[home]


class HermesRun:
    def __init__(self, backend: HermesBackend, spec: ExecutionSpec, observer: ExecutionObserver) -> None:
        from run_agent import AIAgent
        from tools.terminal_tool import register_task_env_overrides

        self.spec = spec
        self._observer = observer
        self._done = threading.Event()
        self._result: RunResult | None = None
        overrides = {"cwd": str(spec.workspace)}
        overrides.update(spec.environment or {})
        register_task_env_overrides(spec.execution_id, overrides)
        history = backend._session_db.get_messages_as_conversation(spec.session_id) if spec.resume else None
        kwargs = HermesBackend.agent_kwargs(spec)
        kwargs["enabled_toolsets"] = [backend.toolset_for(spec.tool_policy)]
        kwargs.update(session_db=backend._session_db, session_id=spec.session_id,
                      tool_start_callback=self._tool_started, tool_complete_callback=self._tool_completed)
        self._agent = AIAgent(**kwargs)
        provider, model = HermesBackend.observed_runtime_identity(self._agent)
        binding = BRIDGE.get(spec.execution_id)
        if binding is not None:
            binding.actual_provider, binding.actual_model = provider, model
            binding.services.executions.set_segment_actual(spec.execution_id, spec.segment_seq,
                                                           provider=provider, model=model)
        for text in spec.queued_steers:
            self._agent.steer(text)
        self._history = history
        self._thread = threading.Thread(target=self._run, name=f"verdell-{spec.execution_id}", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        from tools.terminal_tool import clear_task_env_overrides
        try:
            message = self.spec.message
            if self.spec.images:
                from agent.image_routing import build_native_content_parts
                message, _skipped = build_native_content_parts(self.spec.message, list(self.spec.images))
            result = self._agent.run_conversation(message, conversation_history=self._history,
                                                  task_id=self.spec.execution_id)
            interrupted = bool(result.get("interrupted"))
            usage = {key: result[key] for key in (
                "prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens",
                "estimated_cost_usd", "cost_status", "cost_source", "api_calls", "provider", "model",
            ) if key in result and result[key] not in (None, "")}
            binding = BRIDGE.get(self.spec.execution_id)
            if binding is not None:
                result_provider = str(usage.get("provider") or "").strip()
                result_model = str(usage.get("model") or "").strip()
                if (result_provider or result_model) and not (binding.actual_provider or binding.actual_model):
                    binding.actual_provider = result_provider
                    binding.actual_model = result_model
                    binding.services.executions.set_segment_actual(
                        self.spec.execution_id, self.spec.segment_seq,
                        provider=result_provider, model=result_model)
            failure = {key: result[key] for key in ("failure_reason", "failure_retryable")
                       if result.get(key) not in (None, "")}
            self._result = RunResult(completed=bool(result.get("completed")) and not interrupted,
                                     interrupted=interrupted, final_text=str(result.get("final_response") or ""),
                                     error="" if result.get("completed") or interrupted else str(result.get("error") or ""),
                                     usage=usage, failure=failure)
        except Exception as exc:  # the runtime failing is an execution outcome, not a Verdell crash
            self._result = RunResult(completed=False, interrupted=False, final_text="", error=f"{type(exc).__name__}: {exc}")
        finally:
            try:
                self._agent.close()
            finally:
                clear_task_env_overrides(self.spec.execution_id)
                self._done.set()

    @staticmethod
    def _args(display_args) -> dict:
        return display_args if isinstance(display_args, dict) else {"raw": str(display_args)}

    def _tool_started(self, tool_call_id, function_name, display_args, *rest) -> None:
        args = self._args(display_args)
        self._observer.tool_started(str(tool_call_id or ""), str(function_name), args)
        activity = getattr(self._observer, "activity", None)
        if callable(activity):
            activity(HermesBackend.describe_tool(str(function_name), args))

    def _tool_completed(self, tool_call_id, function_name, display_args, *rest) -> None:
        self._observer.tool_completed(str(tool_call_id or ""), str(function_name), self._args(display_args))

    # ── control ──────────────────────────────────────────────────────────────
    def steer(self, text: str) -> bool:
        return bool(self._agent.steer(text))

    def interrupt(self, reason: str) -> bool:
        self._agent.hard_interrupt(tool_reason=f"verdell control: {reason}"[:120])
        HermesBackend.stop_helpers(self.spec.session_id)
        return True

    def wait(self, timeout: float | None = None) -> RunResult | None:
        self._done.wait(timeout)
        return self._result if self._done.is_set() else None

    @property
    def done(self) -> bool:
        return self._done.is_set()
