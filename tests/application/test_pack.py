"""Applying the example pack sets the project up once and leaves Canon for the director to decide."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from verdell.app import VerdellApp
from verdell.canon import ACCEPTED, PROPOSED
from verdell.packs import apply_pack, install_job

REAL = Path(__file__).resolve().parents[2] / "packs" / "example"


def test_the_pack_sets_up_the_project_once_and_proposes_canon(tmp_path):
    folder = tmp_path / "pack"
    shutil.copytree(REAL, folder)
    workspace = tmp_path / "slugify"
    workspace.mkdir()
    spec = json.loads((folder / "project.json").read_text())
    spec["workspace"] = str(workspace)
    (folder / "project.json").write_text(json.dumps(spec))
    app = VerdellApp(tmp_path / "verdell")

    first = apply_pack(app, folder)
    pid = first["project_id"]
    again = apply_pack(app, folder)

    assert again["project_id"] == pid and again["canon_proposed"] == [] and again["lessons"] == 0
    assert app.projects.get(pid).workspace == workspace
    assert app.projects.systems(pid) == {"lab", "collective"}
    assert app.work.autonomy(pid).profile == "guided" and app.work.autonomy(pid).confirm_starts
    assert len(first["canon_proposed"]) == 3
    assert {e.status for e in app.canon.list(pid, status=None)} == {PROPOSED}
    assert app.canon.list(pid, status=ACCEPTED) == []
    assert app.review_loop.enabled(pid)
    assert app.product_settings.mcp_grants(pid) == set()
    assert first["lessons"] == 5 and first["references"] == {"found": ["style-guide.md"], "missing": []}
    assert first["members"] == ["Ada Park", "Milo", "Rowan Hale"]
    assert "single hyphens" in " ".join(e.content for e in app.canon.list(pid, status=PROPOSED))


def test_every_proposed_entry_asks_in_needs_you_with_its_whole_text(tmp_path):
    folder = tmp_path / "pack"
    shutil.copytree(REAL, folder)
    spec = json.loads((folder / "project.json").read_text())
    spec["workspace"] = str(tmp_path)
    (folder / "project.json").write_text(json.dumps(spec))
    app = VerdellApp(tmp_path / "verdell")
    pid = apply_pack(app, folder)["project_id"]
    apply_pack(app, folder)

    def asked():
        return [i for i in app.attention.open_items(pid) if i.kind == "canon"]

    entries = {e.id: e for e in app.canon.list(pid, status=PROPOSED)}
    assert len(asked()) == 3 and all(i.needs_user for i in asked())
    assert all(i.detail == entries[i.payload["canon_id"]].content for i in asked())
    first, second = asked()[:2]
    app.product.respond_attention(first.id, "accept")
    app.product.respond_attention(second.id, "reject")
    apply_pack(app, folder)
    assert [e.id for e in app.canon.list(pid)] == [first.payload["canon_id"]]
    assert len(asked()) == 1


def test_a_job_waits_at_start_with_what_it_will_be_graded_against(tmp_path, monkeypatch):
    folder = tmp_path / "pack"
    shutil.copytree(REAL, folder)
    spec = json.loads((folder / "project.json").read_text())
    spec["workspace"] = str(tmp_path)
    (folder / "project.json").write_text(json.dumps(spec))
    app = VerdellApp(tmp_path / "verdell")
    for name in ("CLAUDE", "CODEX", "AGY"):
        monkeypatch.setenv(f"VERDELL_CLI_{name}", "/bin/true")
    pid = apply_pack(app, folder)["project_id"]
    launched = []
    monkeypatch.setattr(app.work, "_launch", lambda record, **kw: launched.append(record.id))
    monkeypatch.setattr(app.work, "_defer", lambda fn, delay=0.0: fn())
    monkeypatch.setattr(app.runner, "complete_once", lambda **kw: ("- Every Canon rule has its own test", {}))

    job = folder / "jobs" / "slugify.json"
    out = install_job(app, pid, job)
    assert install_job(app, pid, job) == out

    assert launched == [] and len(out["waiting_for_go"]) == 1
    (item,) = [i for i in app.attention.open_items(pid) if i.kind == "start"]
    assert "slugify()" in item.title and "Every Canon rule has its own test" in item.detail
