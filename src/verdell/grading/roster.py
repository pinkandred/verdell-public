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


def apply_roster(app, project_id: str, path: Path) -> dict:
    """Create or rewrite each member, archive the ones the pack retires, and set Verdell's own route for this
    project. Applying it again changes nothing that already matches."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for name in data.get("archive") or []:
        try:
            app.members.archive(app.members.by_name(name).id)
        except MemberNotFound:
            pass
    made: dict[str, str] = {}
    for entry in data["members"]:
        identity = {IdentityKind(k): v for k, v in entry["identity"].items()}
        route = _route(app, entry["route"]["program"], entry["route"]["model"])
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
    route = _route(app, lead["program"], lead["model"])
    for role in lead["roles"]:
        if role == "worker":
            continue  # a worker route would also catch the members; theirs are their own
        app.routes.set_policy(scope="project", scope_id=project_id, role=role, account=route.account,
                              model=route.model, route_id=route.id)
    app.settings.put(f"verdell-route:{project_id}", {"route_id": route.id, "model": route.model, "by": VERDELL_ID})
    return made
