"""Routing policy: which model voices which member, for which project.

Route *choice* is Verdell's and is configuration, never a model decision (frozen invariant I3).
Transport, credentials plumbing, retries, and provider quirks are the runtime's.

Resolution order:
  explicit override
  → project assignment for the member
  → member default (if the member does not inherit)
  → project role
  → project default
  → global role
  → global default

The resolver itself never falls back. A route that cannot run is refused by name, because substituting a
different provider silently would change where a member's work (and the project's material) goes. When a provider
fails *during* work, :mod:`verdell.resilience` decides what happens, in the open: it may use a route's configured
``fallback_account``/``fallback_model``, Chris's standing rules or another configured role route, each resolved here
like any other route, and says so.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace

from .collective import CollectiveMember
from .ids import new_id
from .storage import Database

ROLES = ("conversation", "planning", "worker", "reviewer", "deliverable_review", "vision", "reasoning")
#: Roles that never inherit a default route: they exist only when Chris configures them. ``reasoning`` is the deeper
#: route architecture-level work may run on; without one, such work stays on the standard route and plans first.
EXPLICIT_ROLES = ("vision", "reasoning")
UI_ORIGIN = {
    "explicit-override": "override",
    "project-assignment": "agent",
    "member-default": "agent",
    "project_role": "project_role",
    "project_default": "project_default",
    "global_role": "global_role",
    "global_default": "global_default",
}


class RouteUnavailable(RuntimeError):
    def __init__(self, route_id: str, reason: str, *, category: str = "", account: str = "") -> None:
        super().__init__(f"route {route_id!r} unavailable: {reason}")
        self.route_id, self.reason, self.category, self.account = route_id, reason, category, account

    @property
    def words(self) -> str:
        """What a person is told: never a route id, an environment variable or a config key."""
        if self.category == "credential_missing":
            return f"{self.account or 'That provider'} needs an API key or is not authenticated."
        if self.category == "provider_disabled":
            return self.reason or "That provider is switched off."
        if self.category == "no_route":
            return "No model is configured for this work."
        if self.category == "model_unavailable":
            return self.reason or "That model is not available on this Codex account."
        return self.reason or "That route is unavailable."


@dataclass(frozen=True, slots=True)
class Route:
    """Where a model call goes. Secrets are referenced by environment variable name, never stored."""

    id: str
    label: str
    provider: str
    model: str
    api_mode: str = "chat_completions"
    base_url_env: str = ""
    credential_env: str = ""
    account: str = ""
    base_url: str = ""


@dataclass(frozen=True, slots=True)
class RoutePolicy:
    scope: str
    scope_id: str
    role: str
    account: str
    model: str
    backend: str
    fallback_account: str
    fallback_model: str
    route_id: str


@dataclass(frozen=True, slots=True)
class ResolvedRoute:
    route: Route
    base_url: str
    #: Held in memory for the execution only; excluded from every snapshot.
    api_key: str
    source: str  # resolver layer name
    account: str = ""
    backend: str = "provider"
    fallback_account: str = ""
    fallback_model: str = ""

    def snapshot(self) -> dict:
        """What provenance records: enough to know which model voiced the work, no secret."""
        return {"route_id": self.route.id, "label": self.route.label, "provider": self.route.provider,
                "model": self.route.model, "api_mode": self.route.api_mode, "base_url": self.base_url,
                "resolved_from": self.source, "account": self.account or self.route.account or self.route.provider,
                "backend": self.backend}


@dataclass(frozen=True, slots=True)
class Layer:
    origin: str
    route: Route | None
    account: str = ""
    model: str = ""
    backend: str = "provider"
    fallback_account: str = ""
    fallback_model: str = ""
    usable: bool = False
    refused: str = ""
    category: str = ""


_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS route_routes (
          id TEXT PRIMARY KEY,
          label TEXT NOT NULL UNIQUE,
          provider TEXT NOT NULL,
          model TEXT NOT NULL,
          api_mode TEXT NOT NULL,
          base_url_env TEXT NOT NULL,
          credential_env TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS route_assignments (
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          route_id TEXT NOT NULL REFERENCES route_routes(id),
          assigned_at REAL NOT NULL,
          PRIMARY KEY (project_id, member_id)
        )
    """),
    (2, """
        ALTER TABLE route_routes ADD COLUMN account TEXT NOT NULL DEFAULT '';
        ALTER TABLE route_routes ADD COLUMN base_url TEXT NOT NULL DEFAULT '';
        CREATE TABLE IF NOT EXISTS route_policies (
          scope TEXT NOT NULL,
          scope_id TEXT NOT NULL,
          role TEXT NOT NULL,
          account TEXT NOT NULL,
          model TEXT NOT NULL,
          backend TEXT NOT NULL,
          fallback_account TEXT NOT NULL,
          fallback_model TEXT NOT NULL,
          route_id TEXT NOT NULL,
          updated_at REAL NOT NULL,
          PRIMARY KEY (scope, scope_id, role)
        )
    """),
)


class RouteStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("routing", _SCHEMA_VERSION, _MIGRATIONS)

    def create(self, *, label: str, provider: str, model: str, api_mode: str = "chat_completions",
               base_url_env: str = "", credential_env: str = "", account: str = "", base_url: str = "") -> Route:
        route = Route(id=new_id("route"), label=label, provider=provider, model=model, api_mode=api_mode,
                      base_url_env=base_url_env, credential_env=credential_env, account=account, base_url=base_url)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO route_routes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (route.id, label, provider, model, api_mode, base_url_env, credential_env, time.time(),
                          account, base_url))
        return route

    def upsert_labeled(self, *, label: str, provider: str, model: str, api_mode: str = "chat_completions",
                       base_url_env: str = "", credential_env: str = "", account: str = "",
                       base_url: str = "") -> Route:
        existing = self._db.read_one("SELECT id FROM route_routes WHERE label = ?", (label,))
        if existing is None:
            return self.create(label=label, provider=provider, model=model, api_mode=api_mode,
                               base_url_env=base_url_env, credential_env=credential_env, account=account,
                               base_url=base_url)
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE route_routes SET provider = ?, model = ?, api_mode = ?, base_url_env = ?, credential_env = ?,"
                " account = ?, base_url = ? WHERE id = ?",
                (provider, model, api_mode, base_url_env, credential_env, account, base_url, existing["id"]),
            )
        return self.get(existing["id"])

    def get(self, route_id: str) -> Route:
        row = self._db.read_one("SELECT * FROM route_routes WHERE id = ?", (route_id,))
        if row is None:
            raise RouteUnavailable(route_id, "no such route", category="provider_unknown")
        return _route(row)

    def by_label(self, label: str) -> Route:
        row = self._db.read_one("SELECT id FROM route_routes WHERE label = ?", (label,))
        if row is None:
            raise RouteUnavailable(label, "no such route", category="provider_unknown")
        return self.get(row["id"])

    def list(self) -> list[Route]:
        return [_route(row) for row in self._db.read("SELECT * FROM route_routes ORDER BY created_at")]

    def assign(self, *, project_id: str, member_id: str, route_id: str) -> None:
        self.get(route_id)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO route_assignments VALUES (?, ?, ?, ?) ON CONFLICT(project_id, member_id)"
                         " DO UPDATE SET route_id = excluded.route_id, assigned_at = excluded.assigned_at",
                         (project_id, member_id, route_id, time.time()))

    def unassign(self, *, project_id: str, member_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM route_assignments WHERE project_id = ? AND member_id = ?",
                         (project_id, member_id))

    def assignment(self, project_id: str, member_id: str) -> str | None:
        row = self._db.read_one("SELECT route_id FROM route_assignments WHERE project_id = ? AND member_id = ?",
                                (project_id, member_id))
        return row["route_id"] if row else None

    def set_policy(self, *, scope: str, scope_id: str, role: str, account: str, model: str,
                   backend: str = "provider", fallback_account: str = "", fallback_model: str = "",
                   route_id: str = "") -> RoutePolicy:
        policy = RoutePolicy(scope=scope, scope_id=scope_id, role=role, account=account, model=model,
                             backend=backend or "provider", fallback_account=fallback_account,
                             fallback_model=fallback_model, route_id=route_id)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO route_policies VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(scope, scope_id, role) DO UPDATE SET account = excluded.account, model = excluded.model,"
                " backend = excluded.backend, fallback_account = excluded.fallback_account,"
                " fallback_model = excluded.fallback_model, route_id = excluded.route_id, updated_at = excluded.updated_at",
                (policy.scope, policy.scope_id, policy.role, policy.account, policy.model, policy.backend,
                 policy.fallback_account, policy.fallback_model, policy.route_id, time.time()),
            )
        return policy

    def clear_policy(self, *, scope: str, scope_id: str, role: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM route_policies WHERE scope = ? AND scope_id = ? AND role = ?",
                         (scope, scope_id, role))

    def policy(self, scope: str, scope_id: str, role: str) -> RoutePolicy | None:
        row = self._db.read_one(
            "SELECT * FROM route_policies WHERE scope = ? AND scope_id = ? AND role = ?",
            (scope, scope_id, role),
        )
        return _policy(row) if row else None

    def list_policies(self) -> list[RoutePolicy]:
        return [_policy(row) for row in self._db.read(
            "SELECT * FROM route_policies ORDER BY scope, scope_id, role")]


class RouteResolver:
    """Resolve a member's route for a project. ``runtime_supports`` lets the runtime veto a route it
    cannot serve (for example a missing SDK for an API mode), so the refusal names the real cause.
    ``runtime_base_url`` supplies the catalog endpoint for a named provider when ``base_url_env`` is
    empty. ``runtime_secret`` supplies a subscription/local credential when ``credential_env`` is
    empty. Secrets are read from the environment; they never sit on the route row.

    Configured fallback_account/fallback_model are not applied here; provider resilience reads them after a real
    failure (see verdell.resilience).
    """

    def __init__(self, routes: RouteStore, runtime_supports=None, runtime_base_url=None, environ=None,
                 runtime_secret=None, provider_enabled=None, model_allowed=None) -> None:
        self._routes = routes
        self._runtime_supports = runtime_supports
        self._runtime_base_url = runtime_base_url
        self._runtime_secret = runtime_secret
        self._provider_enabled = provider_enabled
        self._model_allowed = model_allowed
        self._environ = environ if environ is not None else os.environ

    def resolve(self, member: CollectiveMember | None, project_id: str, *, override_route_id: str | None = None,
                role: str = "") -> ResolvedRoute:
        # The first *written* layer wins. An unusable written layer is a refusal, not a reason to
        # try the next one — that would be silent fallback.
        for layer in self._layers(member, project_id, override_route_id=override_route_id, role=role):
            if layer.route is None and layer.category == "no_route":
                continue
            if layer.route is None:
                raise RouteUnavailable("", layer.refused or "unavailable",
                                       category=layer.category or "no_route", account=layer.account)
            return self._materialize(layer)
        raise RouteUnavailable("", "no route is configured", category="no_route")

    def resolve_role(self, project_id: str, role: str) -> ResolvedRoute | None:
        """A route written for exactly this role (project, then global), or None.

        For explicit roles such as ``vision``: they never borrow a default route, because a model that was
        chosen to talk is not thereby chosen to look. An unusable written route is still a refusal.
        """
        layers = []
        if project_id:
            layers.append(self._from_policy("project", project_id, role, "project_role"))
        layers.append(self._from_policy("global", "", role, "global_role"))
        for layer in layers:
            if layer.route is None and layer.category == "no_route":
                continue
            if layer.route is None:
                raise RouteUnavailable("", layer.refused or "unavailable", category=layer.category or "no_route",
                                       account=layer.account)
            return self._materialize(layer)
        return None

    def inspect(self, member: CollectiveMember | None, project_id: str = "", *,
                override_route_id: str | None = None, role: str = "") -> list[Layer]:
        return self._layers(member, project_id, override_route_id=override_route_id, role=role)

    def _layers(self, member, project_id, *, override_route_id, role) -> list[Layer]:
        layers: list[Layer] = []
        if override_route_id:
            layers.append(self._from_route_id(override_route_id, "explicit-override"))
        if member is not None and project_id:
            assigned = self._routes.assignment(project_id, member.id)
            if assigned:
                layers.append(self._from_route_id(assigned, "project-assignment"))
        if member is not None and (member.default_route_id or "").strip():
            layers.append(self._from_route_id(member.default_route_id, "member-default"))
        if project_id and role:
            layers.append(self._from_policy("project", project_id, role, "project_role"))
        if project_id:
            layers.append(self._from_policy("project", project_id, "", "project_default"))
        if role:
            layers.append(self._from_policy("global", "", role, "global_role"))
        layers.append(self._from_policy("global", "", "", "global_default"))
        return layers

    def _from_route_id(self, route_id: str, origin: str) -> Layer:
        try:
            route = self._routes.get(route_id)
        except RouteUnavailable as exc:
            return Layer(origin=origin, route=None, refused=exc.reason, category=exc.category)
        return self._probe(route, origin, account=route.account or route.provider, model=route.model)

    def _from_policy(self, scope: str, scope_id: str, role: str, origin: str) -> Layer:
        policy = self._routes.policy(scope, scope_id, role)
        if policy is None:
            return Layer(origin=origin, route=None, refused="not configured", category="no_route")
        if not policy.route_id:
            return Layer(origin=origin, route=None, account=policy.account, model=policy.model,
                         backend=policy.backend, fallback_account=policy.fallback_account,
                         fallback_model=policy.fallback_model, refused="not configured", category="no_route")
        try:
            route = self._routes.get(policy.route_id)
        except RouteUnavailable as exc:
            return Layer(origin=origin, route=None, account=policy.account, model=policy.model,
                         backend=policy.backend, refused=exc.reason, category=exc.category)
        layer = self._probe(route, origin, account=policy.account, model=policy.model or route.model,
                            backend=policy.backend)
        return replace(layer, fallback_account=policy.fallback_account, fallback_model=policy.fallback_model)

    def _probe(self, route: Route, origin: str, *, account: str, model: str, backend: str = "provider") -> Layer:
        try:
            self._check(route, account=account)
        except RouteUnavailable as exc:
            return Layer(origin=origin, route=route, account=account or exc.account, model=model or route.model,
                         backend=backend, usable=False, refused=exc.reason, category=exc.category)
        return Layer(origin=origin, route=route, account=account, model=model or route.model,
                     backend=backend, usable=True)

    def _materialize(self, layer: Layer) -> ResolvedRoute:
        assert layer.route is not None
        base_url, api_key = self._check(layer.route, account=layer.account)
        return ResolvedRoute(route=layer.route, base_url=base_url, api_key=api_key, source=layer.origin,
                             account=layer.account, backend=layer.backend,
                             fallback_account=layer.fallback_account, fallback_model=layer.fallback_model)

    def _check(self, route: Route, *, account: str = "") -> tuple[str, str]:
        account = account or route.account or route.provider
        if self._provider_enabled is not None:
            problem = self._provider_enabled(route, account)
            if problem:
                raise RouteUnavailable(route.id, problem, category="provider_disabled", account=account)
        api_key = ""
        if route.credential_env:
            api_key = self._environ.get(route.credential_env, "").strip()
            if not api_key:
                raise RouteUnavailable(
                    route.id, f"environment variable {route.credential_env} is not set",
                    category="credential_missing", account=account)
        else:
            secret = self._runtime_secret(route) if self._runtime_secret is not None else None
            if secret is None:
                raise RouteUnavailable(
                    route.id, "credential_env is required (secrets are referenced by environment variable)",
                    category="credential_missing", account=account)
            api_key = secret.strip()
            if not api_key:
                raise RouteUnavailable(route.id, f"provider {account or route.provider!r} is not authenticated",
                                       category="credential_missing", account=account)
        if route.base_url.strip():
            base_url = route.base_url.strip()
        elif route.base_url_env:
            base_url = self._environ.get(route.base_url_env, "").strip()
            if not base_url:
                raise RouteUnavailable(route.id, f"environment variable {route.base_url_env} is not set",
                                       category="unreachable", account=account)
        else:
            if route.provider.strip().lower() in ("", "custom", "local"):
                raise RouteUnavailable(route.id, "custom/local routes require base_url_env",
                                       category="unreachable", account=account)
            base_url = (self._runtime_base_url(route) or "").strip() if self._runtime_base_url else ""
            if not base_url:
                raise RouteUnavailable(route.id, f"provider {route.provider!r} has no default endpoint",
                                       category="unreachable", account=account)
        if self._runtime_supports is not None:
            problem = self._runtime_supports(route)
            if problem:
                raise RouteUnavailable(route.id, problem, category="provider_unknown", account=account)
        if self._model_allowed is not None:
            problem = self._model_allowed(route, account)
            if problem:
                raise RouteUnavailable(route.id, problem, category="model_unavailable", account=account)
        return base_url, api_key


def _route(row) -> Route:
    keys = row.keys()
    return Route(
        id=row["id"], label=row["label"], provider=row["provider"], model=row["model"],
        api_mode=row["api_mode"], base_url_env=row["base_url_env"], credential_env=row["credential_env"],
        account=row["account"] if "account" in keys else "",
        base_url=row["base_url"] if "base_url" in keys else "",
    )


def _policy(row) -> RoutePolicy:
    return RoutePolicy(
        scope=row["scope"], scope_id=row["scope_id"], role=row["role"], account=row["account"],
        model=row["model"], backend=row["backend"], fallback_account=row["fallback_account"],
        fallback_model=row["fallback_model"], route_id=row["route_id"],
    )
