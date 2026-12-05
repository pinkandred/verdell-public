"""Project Materials: one material layer for Chris, every client, both working systems, agents and the Brain."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability as C
from verdell.collective import ToolPolicy
from verdell.lab.craft_scope import CONSULT, SCOPES
from verdell.materials.service import MaterialRefused

from .test_agent_room import room  # noqa: F401
from .test_lab_api import _git, _turns, lab  # noqa: F401
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
GLB = b"glTF\x02\x00\x00\x00" + b"\x01" * 200
HTML = b"<!doctype html><html><body><h1>Lantern Hop</h1><script>alert(1)</script></body></html>"


def upload(project, data: bytes, name: str, content_type: str = "application/octet-stream", **params):
    response = project.client.post(f"/v1/projects/{project.id}/materials", content=data,
                                   params={"name": name, **params}, headers={"Content-Type": content_type})
    assert response.status_code == 200, response.text
    return response.json()["material"]


def binding(project, execution_id: str, member_id: str, capabilities, workspace=None):
    return SimpleNamespace(project_id=project.id, member_id=member_id, execution_id=execution_id,
                           tool_policy=ToolPolicy("t", frozenset(capabilities)), workspace=workspace or project.folder,
                           roots=())


def test_a_client_uploads_lists_previews_and_downloads_without_any_path(lab):
    card = upload(lab, PNG, "IMG_0042.PNG", "image/png", device="phone", note="Chris's photo of the lantern")
    assert card["family"] == "image" and card["role"] == "reference" and card["by"]["name"] == "Chris"
    assert card["made_in"]["device"] == "phone"
    # Multipart, as a phone sends it.
    form = lab.client.post(f"/v1/projects/{lab.id}/materials", files={"file": ("spec.pdf", b"%PDF-1.7\nhud", "application/pdf")},
                           data={"role": "source"})
    assert form.status_code == 200 and form.json()["material"]["role"] == "source"
    listed = lab.client.get(f"/v1/projects/{lab.id}/materials").json()["materials"]
    assert [m["name"] for m in listed] == ["spec.pdf", "IMG_0042.PNG"]
    everything = json.dumps(listed) + json.dumps(lab.client.get(card["urls"]["self"]).json())
    assert str(lab.app.data_dir) not in everything and "/tmp" not in everything
    content = lab.client.get(card["urls"]["content"])
    assert content.content == PNG and content.headers["content-type"] == "image/png"
    assert content.headers["x-content-type-options"] == "nosniff"
    ranged = lab.client.get(card["urls"]["content"], headers={"Range": "bytes=8-15"})
    assert ranged.status_code == 206 and ranged.content == PNG[8:16]
    assert ranged.headers["content-range"] == f"bytes 8-15/{len(PNG)}"
    cached = lab.client.get(card["urls"]["content"], headers={"If-None-Match": content.headers["etag"]})
    assert cached.status_code == 304
    download = lab.client.get(card["urls"]["download"])
    assert download.headers["content-disposition"].startswith("attachment")
    limits = lab.client.get("/v1/materials/limits").json()
    assert limits["max_bytes"] > 100_000_000 and "evidence" in limits["roles"]


def test_served_files_never_run_in_verdells_origin(lab):
    card = upload(lab, HTML, "prototype.html", "text/html")
    served = lab.client.get(card["urls"]["content"])
    assert "sandbox" in served.headers["content-security-policy"]
    program = upload(lab, b"\x7fELF\x02\x01\x01" + b"\x00" * 40, "run-me", "application/x-executable")
    assert program["detected"]["executable"] is True
    assert lab.client.get(program["urls"]["content"]).headers["content-disposition"].startswith("attachment")


def test_a_lie_about_the_type_is_caught_and_kept(lab):
    card = upload(lab, PNG, "../../notes.html", "text/html")
    assert card["name"] == "notes.html" and card["media_type"] == "image/png"
    assert "sent as text/html" in card["detected"]["mismatch"]


def test_a_new_version_supersedes_and_keeps_the_original(lab):
    first = upload(lab, PNG, "walk_anchor.png", "image/png")
    newer = lab.client.post(f"/v1/materials/{first['id']}/versions", content=PNG + b"x",
                            params={"note": "tighter pose"}, headers={"Content-Type": "image/png"}).json()["material"]
    assert newer["replaces"] == first["id"]
    detail = lab.client.get(f"/v1/materials/{first['id']}").json()
    assert detail["state"] == "superseded" and detail["replaced_by"] == newer["id"]
    assert [v["id"] for v in detail["versions"]] == [first["id"], newer["id"]]
    assert lab.client.get(first["urls"]["content"]).content == PNG  # the original bytes are never overwritten


def test_another_projects_material_is_not_reachable_by_id(lab, tmp_path):
    card = upload(lab, PNG, "walk_anchor.png", "image/png")
    assert lab.client.get(f"/v1/materials/{card['id']}", params={"project": "prj_somewhere_else"}).status_code == 404
    assert lab.client.get(card["urls"]["content"], params={"project": "prj_somewhere_else"}).status_code == 404


def test_attached_to_a_consultation_the_member_gets_it_read_only(crew):
    image = upload(crew, PNG, "harbour_sketch.png", "image/png")
    crew.runtime.edits.append(lambda f: "The silhouette reads; the lantern should sit lower.")
    sent = crew.client.post(f"/v1/lab/projects/{crew.id}/turns",
                            json={"text": "Iris, what do you think of this?", "materials": [image["id"]]}).json()
    launch = crew.runtime.launches[-1]
    assert launch["member_id"] == crew.iris.id and launch["grant"] == CONSULT
    assert "harbour_sketch.png" in launch["materials"] and image["id"] in launch["materials"]
    assert [r.mode for r in launch["material_roots"]] == ["read"]
    assert sent["turn"]["context"]["materials"] == [image["id"]]
    user = [m for m in crew.client.get(f"/v1/lab/projects/{crew.id}/thread").json()["messages"] if m["role"] == "user"][-1]
    assert [m["name"] for m in user["materials"]] == ["harbour_sketch.png"]
    history = crew.client.get(f"/v1/materials/{image['id']}").json()["history"]
    assert {"attached", "given"} <= {h["relation"] for h in history}

    # The same material, later, for a LAB agent: found by name, handed over, never re-uploaded.
    crew.runtime.edits.append(lambda f: "Used it.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "what does harbour_sketch.png show?"})
    later = crew.runtime.launches[-1]
    assert "harbour_sketch.png" in later["prompt"]  # the project's materials are in every system's context
    agent = binding(crew, later["execution_id"], later["member_id"], {C.ARTIFACT_READ})
    brought = crew.app.materials.bring(agent, "harbour_sketch")
    assert Path(brought["path"]).read_bytes() == PNG and brought["id"] == image["id"]
    assert not Path(brought["path"]).stat().st_mode & 0o222  # read-only copy


def test_permissions_hold_when_a_material_is_referenced_directly(crew):
    image = upload(crew, PNG, "walk_anchor.png", "image/png")
    secret = upload(crew, PNG + b"s", "contract.png", "image/png")
    crew.client.patch(f"/v1/materials/{secret['id']}", json={"access": {"scope": "private"}})
    only_iris = upload(crew, PNG + b"i", "iris_only.png", "image/png")
    crew.client.patch(f"/v1/materials/{only_iris['id']}", json={"access": {"scope": "members", "members": [crew.iris.id]}})
    crew.runtime.edits.append(lambda f: "ok")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ivo, what do you think of the jump?"})
    ivo = crew.runtime.launches[-1]
    assert ivo["member_id"] == crew.ivo.id
    ivo_reads = binding(crew, ivo["execution_id"], crew.ivo.id, CONSULT)
    crew.app.materials.check(ivo_reads, image["id"])  # an ordinary project material
    for refused in (secret["id"], only_iris["id"]):
        with pytest.raises(MaterialRefused):
            crew.app.materials.check(ivo_reads, refused)
        with pytest.raises(PermissionError):
            crew.app.look.resolve(ivo_reads, [refused])
        with pytest.raises(PermissionError):
            crew.app.artifact_tools.read(SimpleNamespace(**vars(ivo_reads), services=crew.app, kind="conversation",
                                                         visible_artifact_ids=set(), created_artifact_ids=[]),
                                         {"artifact_id": refused}, executed_tool="verdell_artifact_read", session_id="")
    # A consultation cannot place material in the project, whatever it references.
    with pytest.raises(MaterialRefused, match="cannot change the project"):
        crew.app.materials.place(ivo_reads, image["id"], "assets/walk_anchor.png")
    # Another project's work is not reachable by id, even for Verdell.
    other = crew.app.projects.create(title="Northlight", brief="", direction=crew.app.projects.get(crew.id).direction)
    foreign = crew.app.materials.add(other.id, data=PNG + b"f", name="foreign.png")
    with pytest.raises(PermissionError):
        crew.app.materials.check(binding(crew, ivo["execution_id"], "verdell", CONSULT), foreign["id"])
    with pytest.raises(LookupError):
        crew.app.work._find_artifact(crew.id, foreign["id"])
    refused = [h for h in crew.app.materials.store.links_of(secret["id"]) if h.relation == "refused"]
    assert refused and refused[0].actor == crew.ivo.id


def test_the_engineer_places_a_model_only_within_the_craft(crew):
    glb = upload(crew, GLB, "lantern.glb", "model/gltf-binary")
    scene = upload(crew, b"[gd_scene format=3]\n", "lantern.tscn", "text/plain")
    assert glb["family"] == "model" and glb["role"] == "asset"
    crew.runtime.edits.append(lambda f: "Placed.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns",
                     json={"text": "Godot Engineer, put the lantern in the player scene", "materials": [glb["id"]]})
    launch = crew.runtime.launches[-1]
    assert launch["grant"] == SCOPES["godot_2d_gameplay_engineer"].capabilities and "lantern.glb" in launch["materials"]
    ivo = binding(crew, launch["execution_id"], crew.ivo.id, launch["grant"], workspace=Path(launch["workspace"]))
    with pytest.raises(MaterialRefused, match="outside the files your craft"):
        crew.app.materials.place(ivo, glb["id"], "assets/lantern.glb")  # *.glb is not the gameplay craft's
    with pytest.raises(MaterialRefused, match="inside the project"):
        crew.app.materials.place(ivo, scene["id"], "../../escape.tscn")
    placed = crew.app.materials.place(ivo, scene["id"], "scenes/lantern.tscn")
    assert (Path(launch["workspace"]) / "scenes" / "lantern.tscn").read_bytes() == b"[gd_scene format=3]\n"
    with pytest.raises(MaterialRefused, match="already exists"):
        crew.app.materials.place(ivo, scene["id"], "scenes/lantern.tscn")
    assert placed["placed"] == "scenes/lantern.tscn"
    assert not (crew.folder / "scenes").exists()  # the copy, not the real folder


def test_show_me_captures_are_evidence_and_the_member_reviews_them(crew):
    def made(folder, record):
        crew.app.ledger.record(
            data=PNG, kind="image", title="jump_arc.png", media_type="image/png",
            provenance={"project_id": crew.id, "member_id": record.member_id, "execution_id": record.id,
                        "hermes_session_id": "", "segment_seq": 0, "route": {}, "executed_tool": "verdell_artifact_submit",
                        "contract": ArtifactContract(purpose="evidence"), "extra": {}})
        return "Shown: the arc is short and certain."
    crew.runtime.edits.append(made)
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "show me the jump working"})
    shown = _turns(crew)[-1]
    capture = shown["evidence"]["artifacts"][0]["id"]
    card = crew.client.get(f"/v1/materials/{capture}").json()
    assert card["role"] == "evidence" and card["system"] == "lab" and card["made_in"]["turn_id"] == shown["id"]
    evidence = crew.client.get(f"/v1/projects/{crew.id}/materials", params={"role": "evidence"}).json()["materials"]
    assert [m["id"] for m in evidence] == [capture]
    # Something to look at was built earlier? The look still hands Iris the captures, and her read is kept on them.
    crew.runtime.edits.append(lambda f: "Certain footing; the arc card reads like debug.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ask Iris to look at what was built"})
    look = crew.runtime.launches[-1]
    assert look["member_id"] == crew.iris.id and "jump_arc.png" in look["materials"]
    history = crew.client.get(f"/v1/materials/{capture}").json()["history"]
    reviewed = [h for h in history if h["relation"] == "reviewed"]
    assert reviewed and reviewed[0]["actor"] == crew.iris.id and "debug" in reviewed[0]["note"]


def test_the_brain_keeps_pointers_to_materials_and_remember_brings_them_back(crew):
    image = upload(crew, PNG, "walk_anchor.png", "image/png")
    crew.runtime.edits.append(lambda f: "Good anchor.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns",
                     json={"text": "Iris, is this our movement reference?", "materials": [image["id"]]})
    crew.runtime.consolidation = {"title": "Movement reference", "summary": "s", "operations": [
        {"op": "add", "kind": "decision", "text": "walk_anchor.png is the accepted movement reference.",
         "why": "Chris and Iris settled it", "materials": [image["id"], "art_not_ours"]}]}
    crew.client.post(f"/v1/lab/projects/{crew.id}/sessions/close")
    consolidated = next(p["consolidate"] for p in crew.runtime.plans if "consolidate" in p)
    assert "walk_anchor.png (id " in consolidated and "attached by Chris" in consolidated
    brain = crew.client.get(f"/v1/projects/{crew.id}/brain").json()
    memory = next(m for m in brain["active"] if "movement reference" in m["text"])
    assert memory["source"]["materials"] == [image["id"]]  # never another project's id
    assert memory["materials"][0]["name"] == "walk_anchor.png"
    assert "walk_anchor.png" in crew.app.brain.context_block(crew.id)

    recalled = crew.client.post(f"/v1/projects/{crew.id}/remember", json={"query": "movement reference"}).json()
    assert [m["id"] for m in recalled["materials"]] == [image["id"]]
    assert "accepted movement reference" in recalled["materials"][0]["memories"][0]
    used = crew.client.post(f"/v1/projects/{crew.id}/remember/use", json={"materials": [image["id"]]}).json()
    assert used["attached"][0]["id"] == image["id"]
    crew.runtime.edits.append(lambda f: "Using it.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "why does the walk feel off?"})
    assert "walk_anchor.png" in crew.runtime.launches[-1]["materials"]  # handed to whoever answered next


def test_a_collective_upload_is_the_same_material_in_lab(crew):
    card = crew.client.post(f"/v1/projects/{crew.id}/library/upload", content=PNG, params={"name": "moodboard.png"},
                            headers={"Content-Type": "image/png"}).json()["file"]
    assert card["material"]["system"] == "collective" and card["material"]["role"] == "reference"
    lab_view = crew.client.get(f"/v1/projects/{crew.id}/materials").json()["materials"]
    assert card["id"] in [m["id"] for m in lab_view]
    assert not (crew.app.projects.get(crew.id).workspace / "from-chris").exists()  # no second copy


def test_a_resumed_session_does_not_retag_earlier_work(crew):
    def made(title):
        def edit(folder, record):
            crew.app.ledger.record(
                data=PNG + title.encode(), kind="image", title=title, media_type="image/png",
                provenance={"project_id": crew.id, "member_id": record.member_id, "execution_id": record.id,
                            "hermes_session_id": "", "segment_seq": 0, "route": {}, "executed_tool": "verdell_artifact_submit",
                            "contract": ArtifactContract(purpose="work"), "extra": {}})
            return "Shown: it works." if "capture" in title else "Made it."
        return edit
    crew.runtime.edits.append(made("sprite.png"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "what would a sprite look like?"})
    crew.runtime.edits.append(made("capture.png"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "show me it working"})
    roles = {m["name"]: m["role"] for m in crew.client.get(f"/v1/projects/{crew.id}/materials").json()["materials"]}
    assert roles == {"sprite.png": "generated", "capture.png": "evidence"}


@pytest.mark.parametrize("text", ["Ask Iris to look at what was shown", "Iris, look at the evidence from Show Me",
                                  "have Iris look at the screenshot"])
def test_asking_a_member_to_look_at_evidence_is_a_look(crew, text):
    from verdell.lab import team as team_mod
    assert team_mod.read(text, "think", crew.app.members.list()).kind == "look"


@pytest.mark.parametrize("text,mode", [
    ("Inspect this HTML prototype of a title card. Does it fit? Don't change anything.", "think"),
    ("examine the jump code", "think"), ("have Haiku raise the speed a bit", "act"), ("fix the header", "act")])
def test_looking_is_thinking(text, mode):
    from verdell.lab.shaping import shape
    assert shape(text).mode == mode


def test_show_me_without_fresh_captures_is_asked_once_then_not_claimed(crew):
    crew.runtime.edits.append(lambda f: "Shown: it works (from the earlier capture).")
    crew.runtime.edits.append(lambda f: "Shown: still the earlier capture.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "show me the jump working"})
    assert "filed no captures" in crew.runtime.launches[-1]["message"]
    turn = _turns(crew)[-1]
    assert turn["evidence"]["shown"] is None and "no captures were filed" in turn["evidence"]["verdict"]
