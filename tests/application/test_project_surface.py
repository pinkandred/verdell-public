"""One project from any device: the surface a phone uses is the same project, conversation, Brain and machinery."""

from __future__ import annotations

import json

import pytest

from verdell import presence
from verdell.collective import Capability as C
from verdell.lab.craft_scope import CONSULT

from .test_agent_room import room  # noqa: F401
from .test_lab_api import PROPOSAL, _git, _turns, lab  # noqa: F401
from .test_materials import PNG, upload
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

PHONE = {"X-Verdell-Client": "mobile"}


def say(project, text, *, phone=True, **body):
    response = project.client.post(f"/v1/projects/{project.id}/say", json={"text": text, **body},
                                   headers=PHONE if phone else {})
    assert response.status_code == 200, response.text
    return response.json()


def act(project, action, target="", phone=True, **body):
    response = project.client.post(f"/v1/projects/{project.id}/act", json={"action": action, "target": target, **body},
                                   headers=PHONE if phone else {})
    assert response.status_code == 200, response.text
    return response.json()


def now(project):
    return project.client.get(f"/v1/projects/{project.id}/now", headers=PHONE).json()


def test_a_message_from_the_phone_is_the_same_conversation_and_runs_unattended(crew):
    crew.runtime.edits.append(lambda f: "The header reads like debug UI.")
    sent = say(crew, "Iris, what do you think of the header?")
    assert sent["system"] == "lab" and sent["turn_id"]
    turn = _turns(crew)[-1]
    assert turn["context"]["client"] == "mobile" and turn["context"]["specialist"]["name"] == "Iris Vale"
    # Desktop's own view of the project shows the phone's words and Iris's answer: one conversation.
    desktop = crew.client.get(f"/v1/lab/projects/{crew.id}/thread").json()["messages"]
    assert [m["content"] for m in desktop][-2:] == ["Iris, what do you think of the header?",
                                                    "The header reads like debug UI."]
    assert crew.runtime.launches[-1]["origin"] == "mobile"  # this work's lineage: nothing opens on the monitors
    assert presence.away(crew.app, crew.id)  # for display: Chris is on the phone
    # Unrelated work started at the desk on the same project keeps desk behaviour, whatever the phone did.
    crew.runtime.edits.append(lambda f: "ok")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "why is price() so simple?"})
    assert crew.runtime.launches[-1]["origin"] == "desktop"


def test_now_answers_what_matters_without_paths(crew):
    image = upload(crew, PNG, "harbour_sketch.png", "image/png")
    crew.runtime.edits.append(lambda f: "Good silhouette.")
    say(crew, "Iris, what do you think of this?", materials=[image["id"]])
    view = now(crew)
    assert view["project"]["name"] and set(view) >= {"state", "working", "needs_you", "events", "proof", "next"}
    message = [e for e in view["events"] if e["kind"] == "message" and e["role"] == "user"][-1]
    assert message["materials"][0]["name"] == "harbour_sketch.png"
    assert [e["author"] for e in view["events"] if e["kind"] == "message"][-1] == "Iris Vale"
    text = json.dumps(view)
    assert str(crew.app.data_dir) not in text and str(crew.folder) not in text and "/tmp/" not in text
    listed = crew.client.get("/v1/surface/projects").json()["projects"]
    assert crew.id in [p["id"] for p in listed]


def test_a_phone_photo_reaches_the_member_as_shared_material(crew):
    photo = crew.client.post(f"/v1/projects/{crew.id}/materials?device=phone",
                             files={"file": ("IMG_0042.JPG", PNG, "image/jpeg")}, headers=PHONE).json()["material"]
    crew.runtime.edits.append(lambda f: "It reads as our harbour.")
    say(crew, "Iris, what do you think of this?", materials=[photo["id"]])
    launch = crew.runtime.launches[-1]
    assert launch["member_id"] == crew.iris.id and launch["grant"] == CONSULT
    assert "IMG_0042.JPG" in launch["materials"]


def test_plan_first_try_it_keep_and_set_aside_from_the_phone(lab):
    lab.runtime.plan_replies.append(PROPOSAL)
    say(lab, "implement currency formatting everywhere")
    view = now(lab)
    proposal = view["proposal"]
    assert proposal and "approve" in proposal["actions"] and proposal["steps"]
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # tried\n"))
    act(lab, "try", proposal["turn_id"])
    experiment = now(lab)["experiment"]
    assert experiment and experiment["actions"] == ["keep", "show", "set_aside"]
    assert "tried" not in (lab.folder / "price.py").read_text()
    act(lab, "keep", experiment["turn_id"])
    assert "tried" in (lab.folder / "price.py").read_text()
    result = [e for e in now(lab)["events"] if e["kind"] == "result"][-1]
    assert result["proof"] and result["proof"][0]["passed"] is True
    # A second experiment, set aside from the phone: the folder never changes.
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return 0\n"))
    say(lab, "try making price return zero")
    act(lab, "set_aside", now(lab)["experiment"]["turn_id"])
    assert "return 0" not in (lab.folder / "price.py").read_text() and now(lab)["experiment"] is None


def test_needs_you_reads_as_a_project_decision(crew):
    crew.runtime.edits.append(lambda f: "ok")
    say(crew, "why is price() so simple?")
    execution = crew.app.lab.store.turn(_turns(crew)[-1]["id"]).execution_id
    crew.app.attention.raise_item(kind="approval", needs_user=True, project_id=crew.id, execution_id=execution,
                                  title="Verdell would open a window on your screen", detail="Heads-up…\n\ngodot --path .",
                                  dedupe_key="v", payload={"command": "godot --path .", "visible": True})
    crew.app.attention.raise_item(kind="canon", needs_user=True, project_id=crew.id, title="Make Canon: Certain footing",
                                  detail="Verdell suggests…", dedupe_key="c", payload={"canon_id": "x"})
    items = {i["kind"]: i for i in now(crew)["needs_you"]}
    visible = items["approval"]
    assert "desktop screen" in visible["question"] and visible["choices"][0] == {"label": "Allow once",
                                                                                 "response": "approve", "primary": True}
    assert "godot --path ." in visible["details"] and "godot" not in visible["question"]
    assert items["canon"]["question"] == "Make this true for the whole project? “Certain footing”"
    act(crew, "respond", visible["id"], text="reject")
    assert "approval" not in {i["kind"] for i in now(crew)["needs_you"]}
    # The desktop sees the same answer at once.
    assert crew.app.attention.get(visible["id"]).response == "reject"


def test_fresh_start_and_remember_from_the_phone_use_the_same_brain(crew):
    image = upload(crew, PNG, "walk_anchor.png", "image/png")
    crew.runtime.edits.append(lambda f: "Good anchor.")
    say(crew, "Iris, is this our movement reference?", materials=[image["id"]])
    crew.runtime.consolidation = {"title": "Reference", "summary": "s", "operations": [
        {"op": "add", "kind": "decision", "text": "walk_anchor.png is the accepted movement reference.",
         "materials": [image["id"]]}]}
    closed = act(crew, "fresh_start")
    assert closed["session"]
    brain = crew.client.get(f"/v1/projects/{crew.id}/brain").json()
    assert any(image["id"] in (m["source"].get("materials") or []) for m in brain["active"])
    found = act(crew, "remember", text="movement reference")
    assert found["materials"][0]["id"] == image["id"]
    act(crew, "bring_back", materials=[image["id"]])
    crew.runtime.edits.append(lambda f: "Using it.")
    say(crew, "why does the walk feel off?")
    assert "walk_anchor.png" in crew.runtime.launches[-1]["materials"]


def test_a_collective_project_takes_the_same_words_and_materials(crew, monkeypatch):
    other = crew.app.projects.create(title="Moth", brief="a lantern moth", direction=crew.app.projects.get(crew.id).direction)
    image = crew.app.materials.add(other.id, data=PNG, name="moth.png")
    heard = {}
    monkeypatch.setattr(crew.app.product, "converse_verdell", lambda **kw: heard.update(kw) or {"reply": "Lovely."})
    response = crew.client.post(f"/v1/projects/{other.id}/say", json={"text": "Use this for the wings",
                                                                     "materials": [image["id"]]}, headers=PHONE)
    assert response.json() == {"system": "collective", "why": "this project is worked in the Collective", "pending": False, "reply": "Lovely."}
    assert heard["text"] == "Use this for the wings" and presence.away(crew.app, other.id)  # the words stay Chris's own
    conversation = crew.app.conversations.for_member(other.id, "verdell")
    assert [l.artifact_id for l in crew.app.materials.store.take_pending("conversation", conversation.id)] == [image["id"]]


def test_one_project_cannot_act_on_anothers_work(lab):
    lab.runtime.plan_replies.append(PROPOSAL)
    say(lab, "implement currency formatting everywhere")
    turn = now(lab)["proposal"]["turn_id"]
    other = lab.app.projects.create(title="Moth", brief="", direction=lab.app.projects.get(lab.id).direction)
    assert lab.client.post(f"/v1/projects/{other.id}/act", json={"action": "approve", "target": turn}).status_code == 404


def test_the_phones_lineage_follows_its_work_and_only_its_work(lab):
    """Mobile origin travels turn → execution → the steps Verdell takes on its own (plan approval, experiment,
    Show Me); a desktop request in between is desktop work."""
    lab.runtime.plan_replies.append(PROPOSAL)
    say(lab, "implement currency formatting everywhere")               # from the phone
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # tried\n"))
    act(lab, "try", now(lab)["proposal"]["turn_id"])                   # the phone says: try it
    assert lab.runtime.launches[-1]["origin"] == "mobile"
    lab.runtime.edits.append(lambda f: "Shown: it works.")
    lab.client.post(f"/v1/lab/turns/{now(lab)['experiment']['turn_id']}/show")  # Show Me pressed at the desk
    assert lab.runtime.launches[-1]["origin"] == "desktop"
    lab.runtime.edits.append(lambda f: "Shown: still works.")
    act(lab, "show", now(lab)["experiment"]["turn_id"])                # and from the phone
    assert lab.runtime.launches[-1]["origin"] == "mobile"


def test_each_turn_goes_to_the_system_it_is_for(crew):
    crew.client.post(f"/v1/projects/{crew.id}/systems", json={"system": "collective"})
    assert {"lab", "collective"} <= set(crew.app.projects.systems(crew.id))
    route = crew.app.surface.route
    assert route(crew.id, "Iris, look at this")[0] == "lab"            # the member path, as Iris
    assert route(crew.id, "fix this regression in price.py")[0] == "lab"
    assert route(crew.id, "have Iris and Haiku work it out together")[0] == "lab"   # a mixed Agent Room
    assert route(crew.id, "what mood should the title card have?")[0] == "collective"
    assert route(crew.id, "what mood should the title card have?", system="lab")[0] == "lab"   # explicit wins
    assert route(crew.id, "in the Collective: what should the palette be?")[0] == "collective"
    heard = {}
    crew.app.product.converse_verdell = lambda **kw: heard.update(kw) or {"reply": "Warm and quiet."}
    said = say(crew, "what mood should the title card have?")
    assert said["system"] == "collective" and heard["project_id"] == crew.id and said["why"]


def test_no_path_reaches_a_client_even_from_a_live_activity_line(crew, monkeypatch):
    monkeypatch.setattr(crew.app.surface, "_working", lambda *a: {"activity": f"Running a command: cd {crew.folder} && godot --headless",
                                                                  "mode": "act", "experiment": False, "team": None})
    view = now(crew)
    assert str(crew.folder) not in json.dumps(view) and "godot --headless" in view["working"]["activity"]


def test_now_carries_lab_facts_and_the_objective_without_paths(lab):
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return round(x, 2)\n"))
    say(lab, "fix the rounding in price.py", mode="act", system="lab")
    view = now(lab)
    facts = view["lab"]
    assert facts is not None and facts["git"] is True and facts["branch"]
    assert facts["proof_checks"] and all(isinstance(label, str) for label in facts["proof_checks"])
    assert facts["last_result"]["state"] in ("proven", "unproven", "changed")
    assert facts["last_result"]["checkpoint"] is True
    assert set(facts["model"]) == {"chosen", "automatic"}
    assert "objective" in view
    text = json.dumps(view)
    assert str(lab.folder) not in text and str(lab.app.data_dir) not in text


def test_a_collective_project_has_no_lab_facts(crew):
    other = crew.app.projects.create(title="Moth", brief="a lantern moth", direction=crew.app.projects.get(crew.id).direction)
    view = crew.client.get(f"/v1/projects/{other.id}/now", headers=PHONE).json()
    assert view["lab"] is None
