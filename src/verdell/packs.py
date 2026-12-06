"""A pack: a folder of plain files that sets one project up through the existing services.

``project.json`` names the project, its folder, systems, autonomy and connections; ``members.json`` the Collective;
``canon/*.md`` the Canon entries, which always arrive proposed; ``grading.md`` the taste and starter lessons; and
``references/`` the locked reference files. Applying a pack twice adds nothing twice, and never changes an entry
Chris has already decided on. There is no registry and no runtime idea of a pack.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import attention as att
from .canon import PROPOSED
from .grading import pack as grading
from .grading.roster import apply_roster
from .projects import AestheticDirection
from .work import WorkRefused
from .workbench import WorkPieceDraft


def canon_entries(folder: Path) -> list[dict]:
    """``canon/*.md`` files that start with a ``---`` header naming the category and title."""
    out = []
    for path in sorted((Path(folder) / "canon").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---\n"):
            continue
        head, _, content = text[4:].partition("\n---\n")
        fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
        out.append({"title": fields["title"], "category": fields.get("category", "Other"), "content": content.strip()})
    return out


def apply_pack(app, folder: Path) -> dict:
    folder = Path(folder)
    spec = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    workspace = Path(spec["workspace"]).expanduser() if spec.get("workspace") else None
    if workspace is not None and not workspace.is_dir():
        raise FileNotFoundError(f"the pack's project folder is not here: {workspace}")
    project = next((p for p in app.projects.list() if p.title == spec["title"]), None)
    if project is None:
        project = app.projects.create(title=spec["title"], brief=spec["brief"], workspace=workspace,
                                      direction=AestheticDirection(statement=spec.get("direction", "")))
    for system in spec.get("systems", []):
        app.projects.add_system(project.id, system)
    if spec.get("autonomy"):
        app.product_settings.put_project_autonomy(project.id, spec["autonomy"])
    if workspace is not None:
        app.work.access.grant(workspace, "write", project_id=project.id)
    if spec.get("unreal"):
        app.settings.put(f"unreal:{project.id}", spec["unreal"])
    for server in spec.get("mcp", []):
        if not any(r["name"] == server["name"] for r in app.product_settings.mcp_servers()):
            app.product_settings.save_mcp_server({**server, "projects": [project.id]})

    taste = folder / "grading.md"
    lessons, references = 0, {"found": [], "missing": []}
    if taste.is_file():
        grading.set_taste(app, project.id, taste)
        text = taste.read_text(encoding="utf-8")
        lessons = grading.import_lessons(app, project.id, text)
        references = grading.register_references(app, project.id, folder / "references", text)

    skipped: dict[str, str] = {}
    members = apply_roster(app, project.id, folder / "members.json", skipped) \
        if (folder / "members.json").is_file() else {}

    known = {e.title for e in app.canon.list(project.id, status=None)}
    added = []
    for entry in canon_entries(folder):
        if entry["title"] in known:
            continue
        app.canon.add(project_id=project.id, status=PROPOSED, proposed_by="system:verdell", **entry)
        added.append(entry["title"])
    # A proposed entry is only decidable from Needs You, so each one asks there, with its whole text. Applying again
    # asks for any that is still proposed and has no open question; an accepted or rejected one is left alone.
    for entry in app.canon.list(project.id, status=PROPOSED):
        app.attention.raise_item(kind=att.CANON, needs_user=True, project_id=project.id, detail=entry.content,
                                 title=f"Make Canon: {entry.title}", dedupe_key=f"canon:{entry.id}",
                                 payload={"canon_id": entry.id})
    return {"project_id": project.id, "title": project.title, "workspace": str(project.workspace),
            "members": sorted(members), "members_skipped": skipped, "canon_proposed": added, "lessons": lessons, "references": references}


def install_job(app, project_id: str, path: Path) -> dict:
    """Put one job on the project's workbench and leave it at the door: Guided autonomy asks before it starts."""
    job = json.loads(Path(path).read_text(encoding="utf-8"))
    if not app.work.autonomy(project_id).confirm_starts:
        raise ValueError("this project does not ask before starting work; set it to Guided first")
    objective = app.workbench.current_objective(project_id)
    if objective is not None and objective.title != job["title"]:
        raise ValueError(f"this project already has an active job: {objective.title}")
    if objective is None:
        members = {m.name: m.id for m in app.members.list()}
        pieces = tuple(WorkPieceDraft(
            key=p["key"], title=p["title"], description=p["description"], owner_id=members[p["owner"]],
            artifact_expectation=p.get("expectation", ""), depends_on=tuple(p.get("depends_on", ())))
            for p in job["pieces"])
        objective = app.workbench.install(
            project_id=project_id, title=job["title"], intent=job["intent"], criteria=tuple(job["criteria"]),
            pieces=pieces, member_ids=frozenset(d.owner_id for d in pieces), source="pack")
    # Verdell asks to start what is ready. Under Guided that raises the START item and runs nothing.
    for piece in app.workbench.ready_pieces(objective.id):
        try:
            app.work.run_piece(piece.id, author="system:verdell", autonomous=True)
        except WorkRefused:
            pass
    return {"objective": objective.title,
            "waiting_for_go": [i.title for i in app.attention.open_items(project_id) if i.kind == "start"]}
