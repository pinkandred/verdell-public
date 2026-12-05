"""What a project's pack gives the grader: its taste, its starter lessons and its locked references."""

from __future__ import annotations

import hashlib
import mimetypes
import re
from pathlib import Path

from ..artifacts.ledger import MARK_PRIME
from ..artifacts.models import ArtifactContract
from ..brain.practice import METHOD as PRACTICE_METHOD, OBSERVED

PROVENANCE = "a starter lesson from the project's pack, graded before Verdell graded"
#: Words that make a starter lesson fit a task, by the handbook's Part C headings.
_SECTION_TRIGGERS = {
    "Code and tests": ("code", "function", "test"),
    "Art and prompts": ("art", "concept", "prompt", "keyframe"),
    "Levels (Unreal)": ("level", "unreal"),
    "Characters, creatures, animation": ("character", "creature", "animation", "enemy"),
    "Music and systems": ("music", "sound"),
    "Reports and research": ("report", "research", "readme", "docs"),
}
_BULLET = re.compile(r"^- \*\*(?P<head>.+?)\*\*(?P<aside>[^→]*)→\s*(?P<lesson>.+)$")
_REFERENCE_ROW = re.compile(r"^\|\s*(?P<name>[^|]+?)\s*\|\s*(?P<files>`[^|]+)\|\s*(?P<locks>[^|]+?)\s*\|\s*$", re.M)


def set_taste(app, project_id: str, path: Path) -> None:
    """Keep this project's taste where every review of it will read it."""
    text = Path(path).read_text(encoding="utf-8")
    app.settings.put(f"grading:{project_id}", {"taste": text, "source": str(path)})


def taste(app, project_id: str) -> str:
    return (app.settings.get(f"grading:{project_id}") or {}).get("taste", "")


def lessons(text: str) -> list[dict]:
    """The starter lessons of Part C, one per bullet."""
    part = text.split("## Part C: starter lessons", 1)
    if len(part) < 2:
        return []
    out, section, bullet = [], "", ""

    def flush() -> None:
        match = _BULLET.match(bullet)
        if match:
            out.append({"section": section, "head": " ".join(f"{match['head']} {match['aside']}".split()),
                        "lesson": " ".join(match["lesson"].split())})

    for line in part[1].split("\n## ", 1)[0].splitlines():
        if line.startswith("- "):
            flush()
            bullet = line
        elif line.startswith("  ") and bullet:
            bullet += " " + line.strip()
        else:
            flush()
            bullet = ""
            if line.startswith("### "):
                section = line[4:].strip()
    flush()
    return out


def import_lessons(app, project_id: str, text: str) -> int:
    """Each starter lesson becomes one Practice Memory record, observed only, so anything proven or accepted
    outranks it. Importing again adds nothing."""
    store = app.brain.practices.store
    rows = app.db.read("SELECT title FROM proj_practices WHERE project_id = ?", (project_id,))
    known = {r["title"] for r in rows}
    added = 0
    for item in lessons(text):
        title = item["head"][:160]
        if title in known:
            continue
        area = title.split("·")[0].strip().lower()
        store.add(project_id=project_id, kind=PRACTICE_METHOD, title=title,
                  body={"situation": item["head"], "method": item["lesson"], "applies_when": item["section"]},
                  triggers=[area, *_SECTION_TRIGGERS.get(item["section"], ())],
                  evidence=[{"kind": "grade", "note": PROVENANCE}], strength={OBSERVED},
                  source={"by": "pack", "provenance": PROVENANCE})
        known.add(title)
        added += 1
    return added


def reference_table(text: str) -> list[dict]:
    """The locked references named in the handbook's table: each file and what it locks."""
    out = []
    for row in _REFERENCE_ROW.finditer(text):
        for name in re.findall(r"`([^`]+\.(?:png|webp|jpg|md))`", row["files"]):
            if not Path(name).name.startswith("-"):  # "(+ `-v4.webp`)" is a variant, not a file name
                out.append({"name": Path(name).name, "reference": row["name"], "locks": row["locks"].strip()})
    return out


def register_references(app, project_id: str, folder: Path, text: str) -> dict:
    """Record each locked reference found in ``folder`` as a Prime artifact. Returns what is there and what is not."""
    found, missing = [], []
    have = {a.title for a in app.ledger.marked(project_id, MARK_PRIME)}
    for ref in reference_table(text):
        path = Path(folder) / ref["name"]
        if not path.is_file():
            missing.append(ref["name"])
            continue
        found.append(ref["name"])
        title = f"{ref['reference']}: {ref['name']}"
        if title in have:
            continue
        data = path.read_bytes()
        artifact = app.ledger.record(
            data=data, kind="reference", title=title,
            media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            provenance={"project_id": project_id, "member_id": "verdell", "execution_id": "", "hermes_session_id": "",
                        "segment_seq": 0, "route": {}, "executed_tool": "pack_apply", "source_path": str(path),
                        "contract": ArtifactContract(purpose="a locked reference"),
                        "extra": {"locks": ref["locks"], "sha256": hashlib.sha256(data).hexdigest()}})
        app.ledger.mark(artifact.id, MARK_PRIME, note=ref["locks"], marked_by="human:chris")
        have.add(title)
    return {"found": found, "missing": missing}
