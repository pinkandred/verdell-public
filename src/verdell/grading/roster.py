"""A pack's Collective: who they are, which signed-in program each works through, and who checks the work."""

from __future__ import annotations

import json
from pathlib import Path

from ..collective import Capability, IdentityKind, MemberNotFound, ToolPolicy
from ..identity import VERDELL_ID


def _route(app, program: str, model: str):
    account = f"{program}-cli"
    return app.routes.upsert_labeled(label=f"{program}:{model}", provider=account, model=model, api_mode="cli",
                                     account=account)


def _account_route(app, account: str, model: str):
    """An API route through Hermes, on one of the configured accounts (``xai-oauth`` for a Grok sign-in, ``xai`` for
    an xAI key, ``anthropic``, ``openrouter`` and so on). Verdell hands Hermes only the tools the grant allows."""
    rec = app.providers.get(account)
    if rec is None:
        raise ValueError(f"unknown account {account!r} in members.json")
    return app.routes.upsert_labeled(label=f"{account}:{model}", provider=rec.hermes_provider, model=model,
                                     api_mode=rec.api_mode, credential_env=rec.credential_env, account=rec.id,
                                     base_url=rec.base_url, base_url_env=rec.base_url_env)


def route_for(app, spec: dict):
    """``{"program": ..., "model": ...}`` for a signed-in command line program, ``{"account": ..., "model": ...}``
    for an API route through Hermes."""
    if spec.get("account"):
        return _account_route(app, spec["account"], spec["model"])
    return _route(app, spec["program"], spec["model"])


def unavailable(app, route) -> str:
    """Why this route cannot run here, or "" when it can."""
    reason = app.backend.supports_route(route)
    if reason:
        return reason
    if route.api_mode != "cli":
        from ..model_choice import available_accounts
        if route.account not in available_accounts(app):
            return f"the {route.account} account is not switched on and signed in"
    return ""


def apply_roster(app, project_id: str, path: Path, skipped: dict[str, str] | None = None) -> dict:
    """Create or rewrite each member, archive the ones the pack retires, and set Verdell's own route for this
    project. Applying it again changes nothing that already matches. An optional member whose route cannot run
    here is left out and named in ``skipped`` with the reason."""
    skipped = {} if skipped is None else skipped
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for name in data.get("archive") or []:
        try:
            app.members.archive(app.members.by_name(name).id)
        except MemberNotFound:
            pass
    made: dict[str, str] = {}
    for entry in data["members"]:
        identity = {IdentityKind(k): v for k, v in entry["identity"].items()}
        route = route_for(app, entry["route"])
        if entry.get("optional"):
            # An optional member joins only where its route can run; applying again later adds it.
            reason = unavailable(app, route)
            if reason:
                skipped[entry["name"]] = reason
                continue
        policy = ToolPolicy(entry["name"].split()[0].lower(), frozenset(Capability(c) for c in entry["capabilities"]))
        try:
            member = app.members.by_name(entry["name"])
            app.members.rewrite(member.id, role=entry["role"], identity=identity)
            app.members.set_default_route(member.id, route.id)
            app.members.set_tool_policy(member.id, policy)
        except MemberNotFound:
            member = app.members.create(name=entry["name"], role=entry["role"], identity=identity,
                                        default_route_id=route.id, tool_policy=policy)
        app.members.associate_project(project_id, member.id, role=entry["role"])
        app.routes.assign(project_id=project_id, member_id=member.id, route_id=route.id)
        if entry.get("craft"):
            # For this project: it takes the place of any craft the member carries elsewhere.
            app.crafts.back(member.id, entry["craft"], project_id=project_id, by="system:verdell")
        app.settings.put(f"rubric:{member.id}", entry.get("rubric") or [])
        app.settings.put(f"triggers:{member.id}", entry.get("triggers") or [])
        if entry.get("validator"):
            app.settings.put(f"validator:{project_id}", member.id)
        made[entry["name"]] = member.id
    lead = data["verdell"]
    route = route_for(app, lead)
    for role in lead["roles"]:
        if role == "worker":
            continue  # a worker route would also catch the members; theirs are their own
        app.routes.set_policy(scope="project", scope_id=project_id, role=role, account=route.account,
                              model=route.model, route_id=route.id)
    app.settings.put(f"verdell-route:{project_id}", {"route_id": route.id, "model": route.model, "by": VERDELL_ID})
    return made
