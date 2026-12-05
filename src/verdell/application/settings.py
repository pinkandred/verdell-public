"""Verdell-native settings/routing API. Frontend never talks to Hermes."""

from __future__ import annotations

import shutil
import time

from ..codex_models import availability_of, is_codex_account, list_codex_models, listed_codex_models
from ..identity import VERDELL_ID
from ..models_catalog import CATALOG_VERSION, models_for
from ..openrouter_catalog import CATALOG_VERSION as OPENROUTER_CATALOG_VERSION, discover_models
from ..providers import BACKEND_ACCOUNT, discover_ollama_models, ollama_reachable
from ..routing import EXPLICIT_ROLES, ROLES, UI_ORIGIN, Route, RouteUnavailable


#: Credentials for runtime capabilities that are not model providers. Hermes reads each by its standard
#: environment name; Verdell keeps the value in its secret store and loads it into the process.
INTEGRATIONS = (
    {
        "id": "tavily", "label": "Tavily web research",
        "description": "Deeper web search and page extraction. Research already works without a key.",
        "credential_ref": "TAVILY_API_KEY", "credential_required": True, "capability": "web.research",
    },
    {
        "id": "exa", "label": "Exa web research",
        "description": "Semantic web search for finding examples and prior work.",
        "credential_ref": "EXA_API_KEY", "credential_required": True, "capability": "web.research",
    },
    {
        "id": "firecrawl", "label": "Firecrawl",
        "description": "Reads JavaScript-heavy pages during research.",
        "credential_ref": "FIRECRAWL_API_KEY", "credential_required": True, "capability": "web.research",
    },
    {
        "id": "fal", "label": "FAL image generation",
        "description": "Lets the Collective generate images directly.",
        "credential_ref": "FAL_KEY", "credential_required": True, "capability": "image.generate",
    },
)

GODOT_MCP_PACKAGE = "@satelliteoflove/godot-mcp@4.1.11"


class SettingsService:
    def __init__(self, app) -> None:
        self.app = app
        # Discovery is intentionally account-local and lazy.  A settings page
        # can contain many provider accounts, but opening it must not make a
        # network request for each one.
        self._openrouter_catalogs: dict[str, tuple[float, list[dict]]] = {}
        self._openrouter_catalog_ttl = 300.0

    # ── providers ────────────────────────────────────────────────────────────
    def list_providers(self) -> list[dict]:
        return [self._provider_view(account) for account in self.app.providers.list()]

    def create_provider(self, body: dict) -> dict:
        secret = str(body.get("secret") or "")
        account = self.app.providers.create(
            family=str(body.get("family") or "custom"),
            label=str(body.get("label") or ""),
            account_id=str(body.get("id") or ""),
            base_url=str(body.get("base_url") or body.get("baseUrl") or ""),
            default_model=str(body.get("default_model") or body.get("defaultModel") or ""),
        )
        if secret and account.credential_env:
            self.app.secrets.put(account.credential_env, secret)
        return self._provider_view(self.app.providers.get(account.id))

    def update_provider(self, account_id: str, patch: dict) -> dict:
        if "default_model" in patch:
            self._reject_unavailable_codex_model(account_id, str(patch.get("default_model") or ""))
        account = self.app.providers.update(
            account_id,
            enabled=patch.get("enabled") if "enabled" in patch else None,
            default_model=patch.get("default_model") if "default_model" in patch else None,
            label=patch.get("label") if "label" in patch else None,
            base_url=patch.get("base_url") if "base_url" in patch else None,
        )
        self._openrouter_catalogs.pop(account_id, None)
        return self._provider_view(account)

    def delete_provider(self, account_id: str) -> None:
        self.app.providers.delete(account_id)

    def put_credential(self, account_id: str, secret: str) -> dict:
        account = self._require_provider(account_id)
        if not account.credential_required:
            raise ValueError(f"{account.label} does not use an API key")
        self.app.secrets.put(account.credential_env, secret)
        self._openrouter_catalogs.pop(account_id, None)
        return {"id": account.id, "credential_present": True}

    def delete_credential(self, account_id: str) -> dict:
        account = self._require_provider(account_id)
        if account.credential_env:
            self.app.secrets.delete(account.credential_env)
        self._openrouter_catalogs.pop(account_id, None)
        return {"id": account.id, "credential_present": False}

    def list_models(self, account_id: str) -> list[dict]:
        account = self._require_provider(account_id)
        if is_codex_account(account.id, family=account.family):
            return list_codex_models(environ=self.app.secrets._environ)
        if account.family == "openrouter":
            return self._list_openrouter_models(account)
        ids: list[str] = []
        if account.auth_kind == "local" or account.family == "ollama":
            discovered = discover_ollama_models(account.base_url, environ=self.app.secrets._environ)
            if discovered:
                ids = discovered
        if not ids:
            ids = models_for(account.family) or models_for(account.id)
        if account.default_model and account.default_model not in ids:
            ids = [account.default_model, *ids]
        status = self._subscription_status(account.id)
        extra = list(status.get("models") or [])
        for model in extra:
            if model not in ids:
                ids.append(model)
        return [{"id": model, "name": model, "catalog_version": CATALOG_VERSION} for model in ids]

    def _list_openrouter_models(self, account) -> list[dict]:
        saved = self._saved_models(account.id)
        now = time.monotonic()
        cached = self._openrouter_catalogs.get(account.id)
        if cached and now - cached[0] < self._openrouter_catalog_ttl:
            catalog = [dict(row) for row in cached[1]]
        else:
            key = str(self.app.secrets._environ.get(account.credential_env, "") or "").strip()
            catalog = discover_models(account.base_url, api_key=key, environ=self.app.secrets._environ)
            if catalog is not None:
                catalog = [dict(row, catalog_version=OPENROUTER_CATALOG_VERSION) for row in catalog]
                self._openrouter_catalogs[account.id] = (now, catalog)

        if catalog is None:
            # A live failure must not erase a route the person already saved.
            # These are intentionally bare rows: the UI must not imply that an
            # unavailable catalog supplied metadata it never supplied.
            return [{"id": ident, "name": ident, "catalog_version": OPENROUTER_CATALOG_VERSION,
                     "reason": "OpenRouter model catalog unavailable."} for ident in saved]

        known = {str(row.get("id") or "") for row in catalog}
        for ident in saved:
            if ident in known:
                continue
            catalog.append({
                "id": ident, "name": ident, "catalog_version": OPENROUTER_CATALOG_VERSION,
                "price_kind": "unknown", "free": False, "availability": "unknown",
                "catalog_missing": True,
                "reason": "Saved model is not in the current OpenRouter catalog.",
            })
        return catalog

    def _saved_models(self, account_id: str) -> list[str]:
        found: list[str] = []
        account = self.app.providers.get(account_id)
        if account and account.default_model:
            found.append(account.default_model)
        for route in self.app.routes.list():
            if route.account == account_id or route.provider == account_id:
                if route.model and route.model not in found:
                    found.append(route.model)
        for member in self.app.members.list():
            route_id = (member.default_route_id or "").strip()
            if not route_id:
                continue
            try:
                route = self.app.routes.get(route_id)
            except RouteUnavailable:
                continue
            if (route.account == account_id or route.provider == account_id) and route.model and route.model not in found:
                found.append(route.model)
        return found

    # ── routes ───────────────────────────────────────────────────────────────
    def list_routes(self) -> list[dict]:
        out = []
        for policy in self.app.routes.list_policies():
            out.append({
                "scope": policy.scope, "scope_id": policy.scope_id, "role": policy.role,
                "account": policy.account, "model": policy.model, "origin": "",
                "fallback": policy.fallback_account, "backend": policy.backend or "provider",
            })
        return out

    def set_route(self, scope: str, scope_id: str, role: str, body: dict) -> dict:
        scope, scope_id, role = _norm_scope(scope, scope_id, role)
        backend = str(body.get("backend") or "provider")
        account = str(body.get("account") or BACKEND_ACCOUNT.get(backend, "") or "")
        model = str(body.get("model") or "")
        if backend == "provider" and not account:
            raise ValueError("choose a provider")
        if backend != "provider" and not account:
            account = BACKEND_ACCOUNT.get(backend, account)
        self._reject_unavailable_codex_model(account, model, backend=backend)
        route = self._upsert_policy_route(scope, scope_id, role, account, model, backend)
        policy = self.app.routes.set_policy(
            scope=scope, scope_id=scope_id, role=role, account=account, model=model,
            backend=backend, fallback_account=str(body.get("fallback_account") or ""),
            fallback_model=str(body.get("fallback_model") or ""), route_id=route.id,
        )
        if role == "vision":
            self.app.backend.set_vision_models(self.vision_models())
        return {
            "scope": policy.scope, "scope_id": policy.scope_id, "role": policy.role,
            "account": policy.account, "model": policy.model, "origin": "",
            "fallback": policy.fallback_account, "backend": policy.backend,
        }

    def clear_route(self, scope: str, scope_id: str, role: str) -> None:
        scope, scope_id, role = _norm_scope(scope, scope_id, role)
        self.app.routes.clear_policy(scope=scope, scope_id=scope_id, role=role)
        if role == "vision":
            self.app.backend.set_vision_models(self.vision_models())

    def effective_route(self, role: str, *, agent_id: str = "", project_id: str = "") -> dict:
        member = None
        if agent_id:
            member = self.app.members.get(agent_id)
        elif project_id and role != "conversation":
            member = self.app.product.current_member(project_id)
        role = "" if role in ("", "-", "default") else role
        layers = self.app.route_resolver.inspect(member, project_id or "", role=role)
        if role in EXPLICIT_ROLES:
            # Explicit roles exist only where written; they never show a borrowed default as their route.
            layers = [l for l in layers if l.origin in ("project_role", "global_role")]
            member = None
        considered = []
        resolved = None
        refusal = None
        winner = None
        for layer in layers:
            item = {
                "account": layer.account, "model": layer.model, "origin": UI_ORIGIN.get(layer.origin, layer.origin),
                "fallback": layer.fallback_account, "backend": layer.backend or "provider",
                "usable": layer.usable,
            }
            if layer.refused:
                item["refused"] = layer.refused
            considered.append(item)
            if winner is None and layer.route is not None:
                winner = layer  # first written layer; a fallback applies only after a real failure (resilience)
        if winner is not None and winner.usable:
            resolved = {
                "account": winner.account, "model": winner.model,
                "origin": UI_ORIGIN.get(winner.origin, winner.origin),
                "fallback": "",  # resolution never falls back; resilience may, after a failure
                "backend": winner.backend or "provider",
            }
            actual_member = agent_id or (member.id if member else "")
            if role == "conversation" and not agent_id:
                actual_member = VERDELL_ID
            actual = self._last_actual(member_id=actual_member,
                                       project_id=project_id, requested_provider=winner.account,
                                       requested_model=winner.model)
            if actual:
                resolved["requested_model"] = winner.model
                resolved["actual_model"] = actual.get("actual_model") or ""
                resolved["actual_provider"] = actual.get("actual_provider") or ""
        elif winner is not None:
            refusal = {
                "role": role or "worker", "category": winner.category or "no_route",
                "account": winner.account, "needs_user": winner.category in
                ("credential_missing", "provider_disabled", "no_route", "not_authenticated",
                 "model_unavailable"),
                "detail": winner.refused,
            }
        else:
            refusal = {
                "role": role or "worker", "category": "no_route", "account": "",
                "needs_user": True, "detail": "Not configured.",
            }
        return {"role": role or "worker", "considered": considered, "resolved": resolved, "refusal": refusal}

    def set_member_route(self, member_id: str, account: str, model: str) -> dict:
        member = self.app.members.get(member_id)
        if not (account or "").strip():
            self.app.members.set_default_route(member_id, "")
            return self.agent_summary(self.app.members.get(member_id))
        self._reject_unavailable_codex_model(account, model)
        route = self._upsert_member_route(member_id, account, model)
        self.app.members.set_default_route(member_id, route.id)
        return self.agent_summary(self.app.members.get(member_id))

    def agent_summary(self, member) -> dict:
        provider = None
        model = ""
        if (member.default_route_id or "").strip():
            try:
                route = self.app.routes.get(member.default_route_id)
            except RouteUnavailable:
                route = None
            if route is not None:
                model = route.model
                account = self.app.providers.get(route.account or route.provider)
                provider = self._provider_view(account) if account else {
                    "id": route.account or route.provider, "label": route.provider, "family": route.provider,
                }
        return {
            "id": member.id, "name": member.name, "description": member.role, "enabled": True,
            "reasoning_route": "", "model": model, "provider": provider,
            "philosophy": _identity(member, "philosophy"),
            "directives": _identity(member, "directives"),
            "capabilities": sorted(c.value for c in member.tool_policy.capabilities),
            "created_at": member.created_at, "updated_at": member.created_at,
        }

    # ── settings blobs ───────────────────────────────────────────────────────
    def get_settings(self) -> dict:
        orchestration = self.app.settings.orchestration()
        return {
            "orchestration": orchestration,
            "readonly": {
                "claude_code": self._claude_status(),
                "codex": self._codex_status(),
                "grok": self._grok_status(),
                "model_catalog_version": CATALOG_VERSION,
            },
        }

    def patch_settings(self, patch: dict) -> dict:
        if "orchestration" in patch and isinstance(patch["orchestration"], dict):
            self.app.settings.patch_orchestration(patch["orchestration"])
        return {"ok": True, "settings": self.get_settings(), "restart_required": []}

    def get_autonomy(self) -> dict:
        return self.app.settings.autonomy()

    def put_autonomy(self, profile: str, custom: dict | None = None) -> dict:
        return self.app.settings.put_autonomy(profile, custom)

    def project_autonomy(self, project_id: str) -> dict:
        self.app.projects.get(project_id)
        stored = self.app.settings.get(f"autonomy:project:{project_id}") or {}
        effective = self.app.work.autonomy(project_id)
        return {"profile": stored.get("profile") or "", "effective": effective.profile, "source": effective.source}

    def put_project_autonomy(self, project_id: str, profile: str) -> dict:
        from ..autonomy import PROFILES
        self.app.projects.get(project_id)
        if profile and profile not in PROFILES:
            raise ValueError(f"unknown autonomy profile {profile!r}")
        if profile:
            self.app.settings.put(f"autonomy:project:{project_id}", {"profile": profile})
        else:
            self.app.settings.put(f"autonomy:project:{project_id}", {})
        return self.project_autonomy(project_id)

    def get_presentation(self) -> dict:
        stored = self.app.settings.presentation()
        expression = stored.get("expression") or "follow"
        resolved = "expressive" if stored.get("experience") == "verdell" else "professional"
        if expression not in ("", "follow"):
            resolved = expression
        return {**stored, "resolved_expression": resolved, "lexicon": {}, "visibility": {}}

    def put_presentation(self, patch: dict) -> dict:
        stored = self.app.settings.put_presentation(patch)
        return self.get_presentation() | stored

    def list_integrations(self) -> list[dict]:
        inventory = {}
        try:
            inventory = {row["capability"]: row for row in self.app.backend.capability_inventory()}
        except Exception:
            inventory = {}
        out = []
        for spec in INTEGRATIONS:
            present = bool(spec["credential_ref"] and self.app.secrets.present(spec["credential_ref"]))
            item = {k: v for k, v in spec.items() if k != "capability"}
            item["credential_present"] = present
            ready = inventory.get(spec["capability"], {}).get("available")
            if present and ready is False:
                item["state"], item["reason"] = "unavailable", "Saved, but this runtime cannot use it yet."
            elif present:
                item["state"], item["reason"] = "connected", ""
            else:
                item["state"], item["reason"] = "optional", ""
            out.append(item)
        return out

    # ── connections: MCP servers ─────────────────────────────────────────────
    def mcp_servers(self) -> list[dict]:
        rows = self.app.settings.get("integrations:mcp") or []
        return [dict(r) for r in rows if isinstance(r, dict) and r.get("name")]

    def mcp_server_configs(self) -> dict[str, dict]:
        configs = {}
        for row in self.mcp_servers():
            if row.get("enabled") is False:
                continue
            if row.get("url"):
                configs[row["name"]] = {"url": row["url"]}
            else:
                config = {"command": row.get("command", ""), "args": list(row.get("args") or [])}
                if row.get("env"):
                    config["env"] = dict(row["env"])
                configs[row["name"]] = config
        return configs

    def mcp_grants(self, project_id: str = "") -> frozenset[str]:
        granted = set()
        for row in self.mcp_servers():
            if row.get("enabled") is False:
                continue
            scope = row.get("projects") or "all"
            if scope == "all" or (project_id and project_id in scope):
                granted.add(row["name"])
        return frozenset(granted)

    def save_mcp_server(self, body: dict) -> dict:
        import re as _re
        kind = str(body.get("kind") or "custom")
        name = _re.sub(r"[^a-z0-9_-]+", "-", str(body.get("name") or kind).lower()).strip("-") or "server"
        row = {"name": name, "kind": kind, "enabled": body.get("enabled", True) is not False,
               "label": str(body.get("label") or name), "projects": body.get("projects") or "all"}
        if kind == "godot":
            path = str(body.get("project_path") or "").strip()
            from pathlib import Path as _Path
            if not path or not (_Path(path).expanduser() / "project.godot").is_file():
                raise ValueError("choose a folder that contains a Godot project.godot")
            path = str(_Path(path).expanduser().resolve())
            row.update(name="godot", label="Godot", command="npx", args=["-y", GODOT_MCP_PACKAGE],
                       env={"GODOT_PROJECT_PATH": path}, project_path=path)
            self.app.work.access.grant(path, "write")
        elif kind == "unreal":
            from pathlib import Path as _Path
            path = str(body.get("project_path") or "").strip()
            if path and not (_Path(path).expanduser().suffix == ".uproject" and _Path(path).expanduser().is_file()):
                raise ValueError("choose an Unreal .uproject file")
            row.update(name="unreal", label=str(body.get("label") or "Unreal"), project_path=path,
                       url=str(body.get("url") or "http://127.0.0.1:8000/mcp").strip())
        elif body.get("url"):
            row["url"] = str(body["url"]).strip()
        else:
            command = str(body.get("command") or "").strip()
            if not command:
                raise ValueError("an MCP server needs a command or a URL")
            row.update(command=command, args=[str(a) for a in (body.get("args") or [])],
                       env={str(k): str(v) for k, v in (body.get("env") or {}).items()})
        rows = [r for r in self.mcp_servers() if r["name"] != row["name"]] + [row]
        self.app.settings.put("integrations:mcp", rows)
        self.app.backend.set_mcp_servers(self.mcp_server_configs())
        return self.connection_view(row)

    def remove_mcp_server(self, name: str) -> None:
        rows = [r for r in self.mcp_servers() if r["name"] != name]
        self.app.settings.put("integrations:mcp", rows)
        self.app.backend.set_mcp_servers(self.mcp_server_configs())

    def connection_view(self, row: dict, status: dict | None = None) -> dict:
        status = status or {}
        return {"name": row["name"], "label": row.get("label") or row["name"], "kind": row.get("kind", "custom"),
                "enabled": row.get("enabled", True) is not False, "project_path": row.get("project_path", ""),
                "projects": row.get("projects") or "all", "status": status.get("status") or "configured",
                "tools": int(status.get("tools") or 0), "error": status.get("error") or ""}

    def connections(self) -> dict:
        status = {s.get("name"): s for s in self.app.backend.mcp_status()} if self.mcp_servers() else {}
        return {
            "mcp_available": self.app.backend.mcp_sdk_installed(),
            "servers": [self.connection_view(r, status.get(r["name"])) for r in self.mcp_servers()],
        }

    # ── seeing ───────────────────────────────────────────────────────────────
    def vision_models(self) -> dict[str, list[str]]:
        """Models that see: those Chris declared, and every model he chose for the vision role (choosing a model to
        look is the declaration). The runtime then gives them images directly instead of describing images to them
        through some other model."""
        rows = self.app.settings.get("vision:models") or {}
        out = {str(k): [str(m) for m in v] for k, v in rows.items() if isinstance(v, list)} if isinstance(rows, dict) else {}
        for policy in self.app.routes.list_policies():
            if policy.role != "vision" or not policy.route_id:
                continue
            try:
                route = self.app.routes.get(policy.route_id)
            except Exception:
                continue
            model = policy.model or route.model
            provider = route.provider or policy.account
            if model and model not in out.setdefault(provider, []):
                out[provider].append(model)
        return out

    def declare_vision_model(self, provider: str, model: str, sees: bool) -> dict:
        """Chris says a model (typically a local one the catalog does not know) can or cannot see images."""
        rows = self.vision_models()
        models = [m for m in rows.get(provider, []) if m != model] + ([model] if sees else [])
        rows[provider] = models
        self.app.settings.put("vision:models", {k: v for k, v in rows.items() if v})
        self.app.backend.set_vision_models(self.vision_models())
        return self.seeing()

    def seeing(self) -> dict:
        """How members see: which configured routes' models take images natively, and the vision route."""
        routes = []
        for row in self.list_routes():
            account, model = str(row.get("account") or ""), str(row.get("model") or "")
            provider = self._provider_for_account(account)
            routes.append({"scope": row.get("scope"), "scope_id": row.get("scope_id"), "role": row.get("role"),
                           "account": account, "model": model,
                           "sees": self.app.backend.native_vision(provider, model) if model else False})
        try:
            vision = self.app.route_resolver.resolve_role("", "vision")
            vision_route = {"configured": vision is not None, "model": vision.route.model if vision else "", "error": ""}
        except Exception as exc:
            vision_route = {"configured": True, "model": "", "error": str(exc)}
        return {"routes": routes, "vision_route": vision_route, "declared": self.vision_models()}

    def _provider_for_account(self, account: str) -> str:
        record = self.app.providers.get(account)
        return str(record.family or account) if record is not None else account

    # ── what the runtime can do, where it works ──────────────────────────────
    def capabilities(self) -> list[dict]:
        try:
            rows = self.app.backend.capability_inventory()
        except Exception:
            return []
        from ..collective import Capability as C
        labels = {C.TERMINAL.value: "Run commands", C.WORKSPACE_READ.value: "Read files",
                  C.WORKSPACE_WRITE.value: "Write and edit files", C.WEB_RESEARCH.value: "Research the web",
                  C.BROWSER.value: "Operate a browser", C.VISION.value: "Look at images",
                  C.IMAGE_GENERATE.value: "Generate images", C.CODE_EXECUTE.value: "Run code",
                  C.DELEGATE.value: "Bring in helpers", C.SKILLS.value: "Use skills",
                  C.MEMORY.value: "Keep working notes", C.PLANNING.value: "Plan steps",
                  C.SESSION_RECALL.value: "Recall earlier work"}
        out = []
        for row in rows:
            cap = row["capability"]
            label = labels.get(cap) or (f"Connected: {cap.split(':', 1)[1]}" if cap.startswith("mcp:") else cap)
            out.append({"id": cap, "label": label, "available": row["available"], "detail": row["detail"]})
        return out

    def environment(self) -> dict:
        env = self.app.settings.get("execution:environment") or {}
        return {"backend": env.get("backend") or "local", "image": env.get("image") or "",
                "folders": self.app.work.access.listing(), "max_parallel": int(self.app.settings.get("work:max_parallel") or 2)}

    def set_environment(self, body: dict) -> dict:
        if "backend" in body:
            backend = str(body.get("backend") or "local")
            if backend not in ("local", "docker"):
                raise ValueError("execution environment must be local or docker")
            image = str(body.get("image") or "").strip()
            if backend == "docker" and not image:
                raise ValueError("choose a container image for the docker environment")
            self.app.settings.put("execution:environment", {"backend": backend, "image": image})
        if "max_parallel" in body:
            self.app.settings.put("work:max_parallel", max(1, min(6, int(body["max_parallel"] or 2))))
        return self.environment()

    def add_folder(self, path: str, mode: str = "write", project_id: str = "") -> dict:
        from pathlib import Path as _Path
        target = _Path(path).expanduser()
        if not target.is_dir():
            raise ValueError(f"{path} is not a folder")
        self.app.work.access.grant(target, mode, project_id=project_id)
        return self.environment()

    def remove_folder(self, path: str, project_id: str = "") -> dict:
        self.app.work.access.revoke(path, project_id=project_id)
        return self.environment()

    def put_integration_credential(self, integration_id: str, secret: str) -> dict:
        spec = next((item for item in INTEGRATIONS if item["id"] == integration_id), None)
        if spec is None or not spec["credential_ref"]:
            raise LookupError(integration_id)
        self.app.secrets.put(spec["credential_ref"], secret)
        return {"id": integration_id, "credential_present": True}

    def delete_integration_credential(self, integration_id: str) -> dict:
        spec = next((item for item in INTEGRATIONS if item["id"] == integration_id), None)
        if spec is None or not spec["credential_ref"]:
            raise LookupError(integration_id)
        self.app.secrets.delete(spec["credential_ref"])
        return {"id": integration_id, "credential_present": False}

    # ── internals ────────────────────────────────────────────────────────────
    def _require_provider(self, account_id: str):
        account = self.app.providers.get(account_id)
        if account is None:
            raise LookupError(account_id)
        return account

    def _provider_view(self, account) -> dict:
        status = self._subscription_status(account.id)
        present = False
        reachable = None
        if account.auth_kind == "api_key":
            present = bool(account.credential_env and self.app.secrets.present(account.credential_env))
        elif account.auth_kind == "subscription":
            present = bool(status.get("authenticated"))
        else:
            present = True
            reachable = ollama_reachable(account.base_url, environ=self.app.secrets._environ) if (
                account.family in ("ollama", "local") or account.auth_kind == "local") else True
        adapter = True
        try:
            adapter = self.app.backend.provider_supported(account.hermes_provider, account.api_mode)
        except Exception:
            adapter = True
        return {
            "id": account.id, "family": account.family, "label": account.label,
            "base_url": account.base_url, "default_model": account.default_model,
            "api_key_env": account.credential_env, "credential_ref": account.credential_env,
            "credential_present": present, "credential_required": account.credential_required,
            "enabled": account.enabled, "adapter_available": adapter,
            "auth_kind": account.auth_kind,
            "reachable": True if reachable is None else reachable,
            "missing": False,
        }

    def _upsert_policy_route(self, scope, scope_id, role, account, model, backend):
        rec = self.app.providers.get(account)
        if rec is None:
            raise LookupError(account)
        if not rec.enabled:
            raise RouteUnavailable("", f"{rec.label} is switched off", category="provider_disabled",
                                   account=account)
        label = f"set:{scope}:{scope_id or '-'}:{role or '-'}"
        return self.app.routes.upsert_labeled(
            label=label, provider=rec.hermes_provider, model=model or rec.default_model,
            api_mode=rec.api_mode, credential_env=rec.credential_env, account=rec.id,
            base_url=rec.base_url, base_url_env=rec.base_url_env,
        )

    def _upsert_member_route(self, member_id, account, model):
        rec = self.app.providers.get(account)
        if rec is None:
            raise LookupError(account)
        if not rec.enabled:
            raise RouteUnavailable("", f"{rec.label} is switched off", category="provider_disabled",
                                   account=account)
        return self.app.routes.upsert_labeled(
            label=f"set:member:{member_id}", provider=rec.hermes_provider,
            model=model or rec.default_model, api_mode=rec.api_mode,
            credential_env=rec.credential_env, account=rec.id, base_url=rec.base_url,
            base_url_env=rec.base_url_env,
        )

    def _last_actual(self, *, member_id: str, project_id: str, requested_provider: str = "",
                     requested_model: str = "") -> dict | None:
        return self.app.executions.last_actual(
            member_id=member_id, project_id=project_id,
            requested_provider=requested_provider, requested_model=requested_model)

    def _subscription_status(self, account_id: str) -> dict:
        if account_id in ("openai-codex", "codex"):
            return self._codex_status()
        if account_id in ("claude-code",):
            return self._claude_status()
        if account_id in ("xai-oauth",):
            return self._grok_status()
        return {}

    def _grok_status(self) -> dict:
        try:
            status = self.app.backend.grok_status() or {}
        except Exception:
            status = {}
        authenticated = bool(status.get("authenticated"))
        return {
            "installed": True, "authenticated": authenticated,
            "subscription": status.get("subscription") or "", "ready": authenticated,
            "reason": "" if authenticated else (status.get("reason") or "Sign-in required"), "models": [],
        }

    def _codex_status(self) -> dict:
        installed = shutil.which("codex") is not None
        status = {}
        try:
            status = self.app.backend.codex_status() or {}
        except Exception:
            status = {}
        authenticated = bool(status.get("authenticated"))
        listed = listed_codex_models(environ=self.app.secrets._environ)
        available = [row.id for row in listed] if listed is not None else []
        discovery = "codex_cli_cache" if listed is not None else "none"
        ready = authenticated
        reason = "" if ready else ("Sign-in required" if installed else "Codex is not installed.")
        if status.get("reason") and not ready:
            reason = status["reason"]
        return {
            "installed": installed, "authenticated": authenticated,
            "subscription": status.get("subscription") or ("ChatGPT" if authenticated else ""),
            "ready": ready, "reason": reason, "models": available, "discovery": discovery,
        }

    def _reject_unavailable_codex_model(self, account: str, model: str, *, backend: str = "provider") -> None:
        ident = (account or "").strip().lower()
        if backend == "codex":
            ident = ident or "openai-codex"
        rec = self.app.providers.get(ident) if ident else None
        family = rec.family if rec is not None else ""
        if not is_codex_account(ident, family=family):
            return
        chosen = (model or "").strip()
        if not chosen:
            return
        state, reason = availability_of(chosen, environ=self.app.secrets._environ)
        if state == "unavailable":
            raise RouteUnavailable(
                "", reason or f"{chosen} is not available on this Codex account",
                category="model_unavailable", account=ident or "openai-codex",
            )

    def _claude_status(self) -> dict:
        installed = shutil.which("claude") is not None
        status = {}
        try:
            status = self.app.backend.claude_status() or {}
        except Exception:
            status = {}
        authenticated = bool(status.get("authenticated"))
        adapter = True
        adapter_reason = ""
        try:
            adapter = bool(self.app.backend.provider_supported("claude-code", "anthropic_messages"))
            if not adapter:
                adapter_reason = self.app.backend.supports_route(Route(
                    id="status", label="status", provider="claude-code", model="sonnet",
                    api_mode="anthropic_messages", account="claude-code",
                    base_url="https://api.anthropic.com",
                )) or "the anthropic SDK is not installed"
        except Exception:
            adapter = True
        ready = bool(installed and authenticated and adapter)
        if not installed:
            reason = "Claude Code is not installed."
        elif not authenticated:
            reason = status.get("reason") or "Sign-in required"
        elif not adapter:
            reason = adapter_reason
        else:
            reason = ""
        return {
            "installed": installed, "authenticated": authenticated,
            "subscription": status.get("subscription") or ("Claude" if authenticated else ""),
            "ready": ready, "reason": reason,
        }


def _norm_scope(scope: str, scope_id: str, role: str) -> tuple[str, str, str]:
    if scope not in ("global", "project"):
        raise ValueError(f"unknown scope {scope!r}")
    sid = "" if scope_id in ("", "-", None) else scope_id
    r = "" if role in ("", "-", None, "default") else role
    if r and r not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    if scope == "global":
        sid = ""
    return scope, sid, r


def _identity(member, kind: str) -> str:
    from ..collective import IdentityKind
    try:
        return member.identity.get(IdentityKind(kind), "") or ""
    except Exception:
        return ""
