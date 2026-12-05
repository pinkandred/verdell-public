"""The Godot 2D Gameplay Engineer inside Verdell: backing, grant, prompt, tool, real playtests, evidence and handoff.

No model and no Hermes: tool calls are made with the binding an execution carries. Playtests run the real Godot
binary headless against a tiny side-scroller written into the project's workspace — a player, a gap, and a lantern
bridge with a classic defect (activation keeps going while the player walks into the gap).
Rendering needs a display, so rendered evidence is exercised by giving the probe's result a captured frame.
"""

from __future__ import annotations

import io
import json
import shutil

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from verdell.access import effective_policy
from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.crafts.godot_gameplay import WORKING_CARD, playtest as playtest_module
from verdell.crafts.godot_gameplay.contract import PlayabilityContract
from verdell.projects import AestheticDirection
from verdell.runtime.hermes_backend import CAPABILITY_TOOLS

INHERIT = ToolPolicy("collective-inherit", frozenset())
GODOT = shutil.which("godot") or shutil.which("godot4")
needs_godot = pytest.mark.skipif(not GODOT, reason="Godot is not installed")

PROJECT_GODOT = """[application]
config/name="Gap Probe"
run/main_scene="res://main.tscn"

[display]
window/size/viewport_width=960
window/size/viewport_height=540

[input]
move_left={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":65)]}
move_right={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":68)]}
jump={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":32)]}
activate={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":69)]}
"""

MAIN_TSCN = """[gd_scene load_steps=2 format=3]

[ext_resource path="res://main.gd" type="Script" id="1"]

[node name="Room" type="Node2D"]
script = ExtResource("1")
"""

PLAYER_GD = """extends CharacterBody2D
@export var run_speed := 240.0
@export var ground_acceleration := 1800.0
@export var air_acceleration := 1000.0
@export var deceleration := 2200.0
@export var jump_velocity := -500.0
@export var gravity := 1450.0
@export var coyote_time := 0.12
@export var jump_buffer_time := 0.1
@export var fall_respawn_y := 900.0
var spawn := Vector2(120, 490)
var coyote := 0.0
var buffer := 0.0

func _ready() -> void:
	var shape := CollisionShape2D.new()
	var capsule := CapsuleShape2D.new()
	capsule.radius = 14.0
	capsule.height = 46.0
	shape.shape = capsule
	shape.position.y = -23.0
	add_child(shape)

func _physics_process(delta: float) -> void:
	var grounded := is_on_floor()
	var axis := Input.get_axis("move_left", "move_right")
	if axis != 0.0:
		velocity.x = move_toward(velocity.x, axis * run_speed, (ground_acceleration if grounded else air_acceleration) * delta)
	else:
		velocity.x = move_toward(velocity.x, 0.0, deceleration * delta)
	coyote = coyote_time if grounded else maxf(0.0, coyote - delta)
	buffer = jump_buffer_time if Input.is_action_just_pressed("jump") else maxf(0.0, buffer - delta)
	if buffer > 0.0 and coyote > 0.0:
		velocity.y = jump_velocity
		buffer = 0.0
		coyote = 0.0
	if not grounded:
		velocity.y += gravity * delta
	move_and_slide()
	if global_position.y > fall_respawn_y:
		global_position = spawn
		velocity = Vector2.ZERO
"""

MAIN_GD = """extends Node2D
const Player = preload("res://player.gd")
var player
var bridge: StaticBody2D
var bridge_state := "dormant"
var hold := 0.0

func _ready() -> void:
	_ground(Rect2(0, 500, 400, 40), "Near")
	_ground(Rect2(560, 500, 400, 40), "Far")
	bridge = _ground(Rect2(400, 500, 160, 40), "Bridge")
	bridge.collision_layer = 0
	player = Player.new()
	player.name = "Player"
	player.position = Vector2(120, 490)
	add_child(player)
	var camera := Camera2D.new()
	camera.position = Vector2(480, 270)
	add_child(camera)
	camera.make_current()

func _ground(rect: Rect2, body_name: String) -> StaticBody2D:
	var body := StaticBody2D.new()
	body.name = body_name
	var shape := CollisionShape2D.new()
	var box := RectangleShape2D.new()
	box.size = rect.size
	shape.shape = box
	shape.position = rect.position + rect.size / 2.0
	body.add_child(shape)
	add_child(body)
	return body

func _physics_process(delta: float) -> void:
	# The defect under test: the activation keeps winding while the player walks into the gap.
	if bridge_state == "dormant" and Input.is_action_pressed("activate"):
		hold += delta
		if hold >= 0.45:
			bridge_state = "active"
			bridge.set_deferred("collision_layer", 1)
	elif bridge_state == "dormant":
		hold = 0.0

func reset_room() -> void:
	player.global_position = player.spawn
	player.velocity = Vector2.ZERO
	bridge_state = "dormant"
	hold = 0.0
	bridge.set_deferred("collision_layer", 0)
"""


class Binding:
    def __init__(self, project_id: str, member_id: str, execution_id: str, capabilities=frozenset()) -> None:
        self.project_id, self.member_id, self.execution_id = project_id, member_id, execution_id
        self.tool_policy = ToolPolicy("binding", frozenset(capabilities))
        self.route_snapshot = {"provider": "openai-codex", "model": "gpt-test"}
        self.actual_model = "gpt-test"
        self.session_id, self.segment_seq, self.contract = "vss_test", 1, None
        self.created_artifact_ids: list[str] = []


@pytest.fixture()
def world(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    project = app.projects.create(title="Lantern Path", brief="A child carries a lantern across a ravine.",
                                  direction=AestheticDirection("dusk paper diorama", (), ()))
    ivo = app.members.create(name="Ivo Mercer", role="2D platforming director", default_route_id="",
                             identity={IdentityKind.TEMPERAMENT: "Plain-spoken about play.",
                                       IdentityKind.PHILOSOPHY: "A miss must feel like the player's own."},
                             tool_policy=INHERIT)
    mara = app.members.create(name="Mara Quill", role="environment illustrator", default_route_id="",
                              identity={IdentityKind.AESTHETIC: "Gouache woodland."}, tool_policy=INHERIT)
    for member in (ivo, mara):
        app.members.associate_project(project.id, member.id, role=member.role)
    return app, project, ivo, mara


def _game(project) -> None:
    root = project.workspace
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(PROJECT_GODOT)
    (root / "main.tscn").write_text(MAIN_TSCN)
    (root / "main.gd").write_text(MAIN_GD)
    (root / "player.gd").write_text(PLAYER_GD)


def _backed(app, project, ivo, **extra):
    app.crafts.back(ivo.id, "godot_2d_gameplay_engineer", project_id=project.id)
    execution = app.executions.create(project_id=project.id, member_id=ivo.id, objective_id="", handoff_id="",
                                      tool_policy={}, workspace=str(project.workspace))
    return Binding(project.id, ivo.id, execution.id, {Capability.GAMEPLAY_CRAFT, Capability.GODOT})


def _render(monkeypatch):
    """Give the probe's result a captured frame: rendering needs a display these tests do not have."""
    real = playtest_module.run_probe

    def rendered(project_path, config, out_dir, *, render=False, fps=60, timeout=120.0):
        telemetry = real(project_path, config, out_dir, render=False, fps=fps, timeout=timeout)
        buffer = io.BytesIO()
        frame = Image.new("RGB", (960, 540), (40, 90, 100))
        for x in range(0, 960):
            for y in range(500, 540):  # a painted "ground" band across the whole width — the gap included
                frame.putpixel((x, y), (30, 50, 40))
        frame.save(buffer, "PNG")
        shots = [s["shot"] for s in config["steps"] if s.get("shot")]
        for name in shots:
            (out_dir / f"{name}.png").write_bytes(buffer.getvalue())
            telemetry["events"].append({"t": 0.5, "type": "shot", "name": name, "path": str(out_dir / f"{name}.png"),
                                        "camera": [0, 0, 960, 540]})
        telemetry["shots"] = {n: str(out_dir / f"{n}.png") for n in shots}
        telemetry["rendered"] = True
        return telemetry

    monkeypatch.setattr("verdell.crafts.godot_gameplay.service.run_probe", rendered)


def _look_at_everything(app, binding, *, answers=None, work=""):
    """Answer every question in the checklist from the first capture (the tests do not run a vision model)."""
    session = _call(app, binding, action="looking", work=work)
    first = session["evidence"][0]["id"]
    given = {q["id"]: {"answer": "yes", "reason": "read it on the captured frame", "evidence": first}
             for q in session["questions"]}
    # The synthetic capture paints ground across the void, so a yes on edges_agree has a measurement to answer.
    given["edges_agree"]["hints_addressed"] = "the test frame is a flat fill; there is no real painted edge to disagree"
    for key, override in (answers or {}).items():
        given[key] = {"evidence": first, **override}
    return session, _call(app, binding, action="visual_verdict", work=work, answers=given)


def _call(app, binding, **args):
    return app.studio_tools.handler("verdell_gameplay")(binding, args, executed_tool="verdell_gameplay",
                                                        session_id="vss_test")


# ── backing, grant, context ──────────────────────────────────────────────────
def test_backing_persists_and_belongs_to_one_project(world, tmp_path):
    app, project, ivo, mara = world
    other = app.projects.create(title="Other", brief="x", direction=AestheticDirection("y", (), ()))
    app.crafts.back(ivo.id, "godot_2d_gameplay_engineer", project_id=project.id)
    reopened = VerdellApp(tmp_path / "verdell")
    assert reopened.crafts.backing(ivo.id, project.id).name == "Godot 2D Gameplay Engineer"
    assert reopened.crafts.backing(ivo.id, other.id) is None
    assert reopened.crafts.backing(mara.id, project.id) is None
    reopened.crafts.back(mara.id, "godot_2d_gameplay_engineer")  # everywhere
    assert reopened.crafts.backing(mara.id, other.id) is not None
    with pytest.raises(LookupError):
        reopened.crafts.back(mara.id, "level_designer")
    assert reopened.crafts.release(ivo.id, project_id=project.id)
    assert reopened.crafts.backing(ivo.id, project.id) is None


def test_the_craft_tool_comes_with_backing_and_only_with_backing(world):
    app, project, ivo, mara = world
    app.crafts.back(ivo.id, "godot_2d_gameplay_engineer", project_id=project.id)
    autonomy = app.work.autonomy(project.id)
    ivo_policy = app.work._policy(ivo, autonomy, project.id, background=True)
    mara_policy = app.work._policy(mara, autonomy, project.id, background=True)
    assert Capability.GAMEPLAY_CRAFT in ivo_policy.capabilities and Capability.GODOT in ivo_policy.capabilities
    assert Capability.GAMEPLAY_CRAFT not in mara_policy.capabilities
    assert mara_policy.capabilities == ivo_policy.capabilities - {Capability.GAMEPLAY_CRAFT}
    assert CAPABILITY_TOOLS[Capability.GAMEPLAY_CRAFT] == ("verdell_gameplay",)
    # A stored grant cannot carry the craft without the backing.
    forged = ToolPolicy("forged", frozenset({Capability.GAMEPLAY_CRAFT}))
    member = app.members.create(name="Forger", role="x", default_route_id="", identity={}, tool_policy=forged)
    assert Capability.GAMEPLAY_CRAFT not in effective_policy(member, autonomy).capabilities
    binding = Binding(project.id, mara.id, "exe_x", mara_policy.capabilities)
    with pytest.raises(PermissionError):
        _call(app, binding, action="handbook")


def test_the_backed_member_works_as_themselves_with_a_bounded_craft_card(world):
    app, project, ivo, mara = world
    app.crafts.back(ivo.id, "godot_2d_gameplay_engineer", project_id=project.id)
    autonomy = app.work.autonomy(project.id)
    ivo_prompt = app.work.member_prompt(ivo, project, autonomy, workspace=project.workspace, roots=[], background=True)
    mara_prompt = app.work.member_prompt(mara, project, autonomy, workspace=project.workspace, roots=[], background=True)
    block = app.work.craft_block(ivo, project.id)
    assert "backed by the Godot 2D Gameplay Engineer" in block and "You stay Ivo Mercer" in block
    assert WORKING_CARD in ivo_prompt and "A miss must feel like the player's own." in ivo_prompt
    assert len(block) < 4000 and "## 3. Player movement" not in ivo_prompt
    assert "Godot 2D Gameplay Engineer" not in mara_prompt and "verdell_gameplay" not in mara_prompt


def test_a_projects_own_godot_workspace_wins_over_a_shared_connection(world, tmp_path):
    app, project, ivo, mara = world
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "project.godot").write_text(PROJECT_GODOT)
    app.product_settings.save_mcp_server({"kind": "godot", "project_path": str(elsewhere), "projects": "all"})
    assert app.godot.project_path(project.id) == str(elsewhere)
    _game(project)
    assert app.godot.project_path(project.id) == str(project.workspace)


def test_contract_recipes_vocabulary_and_diagnosis_through_the_tool(world):
    app, project, ivo, mara = world
    binding = _backed(app, project, ivo)
    assert [r["id"] for r in _call(app, binding, action="recipe")["recipes"]] == [
        "controller", "traversal", "sprite_integration", "temporary_surface", "tune_jump", "feels_bad"]
    assert "safety-gated" in " ".join(_call(app, binding, action="recipe", name="temporary_surface")["steps"])
    words = _call(app, binding, action="vocabulary", words=["calm", "confident"])
    assert words["combined_ranges"]["jump_buffer"] == [0.1, 0.18] or words["combined_ranges"]["jump_buffer"] == (0.1, 0.18)
    assert _call(app, binding, action="diagnose", symptom="camera hides the landing")["matches"][0]["failure"] == \
        "Camera hides the destination"
    with pytest.raises(LookupError):
        _call(app, binding, action="playtest", sequence="jumps")
    made = _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence",
                 mechanics=["traversal", "gated_gap", "temporary_surface"], regions={"landing": [560, 440, 160, 60]})
    assert made["contract"]["measures"]["gap_crossable_without_route"]["range"] == [0, 0]
    shown = _call(app, binding, action="contract")
    assert shown["work"] == "Ravine crossing" and "calm" in shown["text"]
    work = app.gameplay.current(binding)
    assert work["specialist"] == "godot_2d_gameplay_engineer" and work["version"] == "1.4"
    assert work["member_id"] == ivo.id and work["model"] == {"provider": "openai-codex", "model": "gpt-test"}


# ── real playtests ───────────────────────────────────────────────────────────
@needs_godot
def test_inspect_and_envelope_read_the_real_project(world):
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence", mechanics=["jump", "gated_gap"])
    found = _call(app, binding, action="inspect", actions=["move_left", "move_right", "jump", "activate", "reset"])
    statuses = {(f["check"], f["status"]) for f in found["findings"]}
    assert ("input_actions", "fail") in statuses  # no reset action
    assert ("tunables_exposed", "pass") in statuses
    env = _call(app, binding, action="envelope", gap=160, player_height=46)
    assert env["px"]["jump_reach"] == pytest.approx(165.5, abs=0.5) and env["gap"]["crossable"] is True


@needs_godot
def test_playtests_measure_the_scene_and_find_the_bypassable_gap(world):
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence",
          mechanics=["jump", "gated_gap", "temporary_surface"])
    jumps = _call(app, binding, action="playtest", sequence="jumps", fps=[30, 60, 120], player="Player")
    metrics = jumps["metrics"]
    assert metrics["jump_height_px"] == pytest.approx(86.2, abs=6) and metrics["input_latency"] == 0
    assert metrics["framerate_drift"] < 5
    assert not jumps["rendered"] and jumps["script_errors"] == []

    sweep = _call(app, binding, action="playtest", sequence="gap_sweep", label="sweep, bridge off",
                  params={"edge_x": 400, "far_x": 560, "offsets": [-20, 0, 10, 20, 26], "fall_y": 700})
    assert sweep["metrics"]["gap_crossable_without_route"] == 1
    assert any(row["crossed"] and row["offset"] > 0 for row in sweep["metrics"]["sweep"])
    assert "gap_crossable_without_route" in [f["measure"] for f in sweep["contract"]["failed"]]

    unsafe = _call(app, binding, action="playtest", sequence="activate_while_entering", label="activate while entering",
                   watch={"bridge": ".:bridge_state"}, params={"edge_x": 400, "lead": 0.25})
    assert unsafe["metrics"]["surface_on_inside_player"] >= 1, unsafe["metrics"]
    assert unsafe["metrics"]["timeline"]["bridge"][0][1] == "active"

    reset = _call(app, binding, action="playtest", sequence="reset_mid_mechanic", label="reset",
                  watch={"bridge": ".:bridge_state"}, reset_watch=["bridge"], params={"reset": ".:reset_room"})
    assert reset["metrics"]["reset_clean"] == 1

    runs = app.gameplay.runs(app.gameplay.current(binding)["id"])
    assert [r["label"] for r in runs] == ["jumps", "sweep, bridge off", "activate while entering", "reset"]
    assert runs[0]["tunables"]["Player"]["gravity"] == 1450.0 and runs[0]["fps"] == [60, 30, 120]


@needs_godot
def test_handoff_needs_running_game_evidence_and_leads_with_it(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence", mechanics=["traversal"],
          regions={"landing": [560, 440, 160, 60]})
    _call(app, binding, action="playtest", sequence="jumps", label="headless jumps")
    with pytest.raises(ValueError, match="no rendered running-game evidence"):
        _call(app, binding, action="handoff", summary="Jumps measured.")
    blocked = _call(app, binding, action="handoff", summary="Measured only.", blocked="no display for capture")
    assert blocked["status"] == "blocked"

    real = playtest_module.run_probe

    def rendered(project_path, config, out_dir, *, render=False, fps=60, timeout=120.0):
        telemetry = real(project_path, config, out_dir, render=False, fps=fps, timeout=timeout)
        buffer = io.BytesIO()
        Image.new("RGB", (960, 540), (40, 90, 100)).save(buffer, "PNG")
        shots = [s["shot"] for s in config["steps"] if s.get("shot")]
        for name in shots:
            (out_dir / f"{name}.png").write_bytes(buffer.getvalue())
            telemetry["events"].append({"t": 0.5, "type": "shot", "name": name, "path": str(out_dir / f"{name}.png"),
                                        "camera": [0, 0, 960, 540]})
        telemetry["shots"] = {n: str(out_dir / f"{n}.png") for n in shots}
        telemetry["rendered"] = True
        return telemetry

    monkeypatch.setattr("verdell.crafts.godot_gameplay.service.run_probe", rendered)
    binding2 = _backed(app, project, ivo)
    _call(app, binding2, action="contract", title="Gap crossing", intent="calm confidence", mechanics=["traversal"],
          regions={"landing": [560, 440, 160, 60]})
    run = _call(app, binding2, action="playtest", label="decision frame", player="Player",
                steps=[{"label": "settle", "for": 0.4, "shot": "start"},
                       {"label": "run", "hold": ["move_right"], "until": "x >= 380", "max": 3, "shot": "takeoff"},
                       {"hold": [], "for": 0.2}])
    assert run["rendered"] and len(run["look"]) == 3
    roles = [app.ledger.provenance(a["id"]).extra.get("evidence") for a in run["evidence"]]
    assert roles[0] == "evidence_board" and roles.count("screenshot") == 2
    with pytest.raises(ValueError, match="has not been looked at"):
        _call(app, binding2, action="handoff", summary="Measured and captured.")
    _look_at_everything(app, binding2)
    _call(app, binding2, action="accept", values={"Player.coyote_time": 0.12}, reason="landings read; left alone")
    done = _call(app, binding2, action="handoff", summary="The crossing plays as before; measured and captured.",
                 scene="res://main.tscn", controls="A/D move, Space jump, E lantern",
                 known_limitations=["not yet played by a person"], safe_for_art=["far shelf top at y=500"],
                 implementation=["no code changed"])
    assert done["status"] == "handed_off" and done["evidence_first"][0] == run["evidence"][0]["id"]
    report = app.ledger.bytes_of(done["handoff_artifact"]).decode()
    assert report.index("Review evidence") < report.index("Looking review") < report.index("Playability Contract") \
        < report.index("Implementation details")
    assert done["review_ready"] and done["visual_verdict"] == "passed"
    assert "Godot 2D Gameplay Engineer 1.4" in report and "backing Ivo Mercer" in report
    view = app.gameplay.project_view(project.id)[0]
    assert view["status"] == "handed_off" and view["accepted"] == {"Player.coyote_time": 0.12}
    assert view["evidence"] and view["tests"]["rendered"] == 1


@needs_godot
def test_accepted_values_must_be_what_the_project_holds(world):
    """The live ravine proof ended with movement values the run had tried and a handoff that recorded the originals."""
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence", mechanics=["jump"])
    _call(app, binding, action="playtest", sequence="jumps", label="jumps")
    clean = _call(app, binding, action="accept", values={"run_speed": 240.0, "ravine_width": 160},
                  reason="left as they are")
    assert clean["accepted"]["drift"] == [] and "drift" not in clean
    player = project.workspace / "player.gd"
    player.write_text(player.read_text().replace("@export var run_speed := 240.0", "@export var run_speed := 210.0"))
    drifted = _call(app, binding, action="accept", values={"run_speed": 240.0}, reason="still say 240")
    assert drifted["drift"] == [{"tunable": "run_speed", "accepted": 240.0, "in_project": 210.0}]
    with pytest.raises(ValueError, match="accepted values are not what the project holds"):
        _call(app, binding, action="handoff", summary="done", blocked="no display")


def test_product_shows_the_craft_and_lets_chris_back_a_member(world):
    app, project, ivo, mara = world
    client = TestClient(build_app(app.product))
    response = client.put(f"/v1/product/members/{ivo.id}/craft",
                          json={"specialist_id": "godot_2d_gameplay_engineer", "project_id": project.id})
    assert response.status_code == 200 and response.json()["crafts"][0]["name"] == "Godot 2D Gameplay Engineer"
    snapshot = app.product.snapshot(project)
    cards = {m["name"]: m for m in snapshot["collective"]}
    assert [c["name"] for c in cards["Ivo Mercer"]["crafts"]] == ["Godot 2D Gameplay Engineer"]
    assert cards["Mara Quill"]["crafts"] == [] and snapshot["gameplay"] == []
    assert client.put(f"/v1/product/members/{ivo.id}/craft", json={"specialist_id": "wizard"}).status_code == 404
    assert client.put(f"/v1/product/members/{ivo.id}/craft", json={"project_id": project.id}).status_code == 200
    assert app.crafts.backing(ivo.id, project.id) is None
    assert json.dumps(snapshot)  # serialisable for the UI


# ── looking at its own evidence ──────────────────────────────────────────────
@needs_godot
def test_looking_review_is_required_and_must_be_answered_from_the_captures(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence",
          mechanics=["traversal", "gated_gap", "temporary_surface"])
    _call(app, binding, action="playtest", sequence="jumps", label="headless")
    with pytest.raises(LookupError, match="no captured frames"):
        _call(app, binding, action="looking")

    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"},
                 {"label": "after", "hold": ["move_right"], "for": 0.4, "shot": "after"}])
    session = _call(app, binding, action="looking")
    asked = {q["id"] for q in session["questions"]}
    assert {"player_reads", "edges_agree", "takeoff_clear", "destination_clear", "route_reads_solid",
            "state_agrees"} <= asked
    assert "attack_reads" not in asked  # no combat in this contract
    assert {e.get("name") or e["role"] for e in session["evidence"]} >= {"before", "after", "evidence_board"}
    assert session["collision_agreement"]["measured"] is True
    assert [q["fixed_by"] for q in session["questions"] if q["id"] == "edges_agree"] == ["art"]

    first = session["evidence"][0]["id"]
    complete = {q["id"]: {"answer": "yes", "reason": "clear on the frame", "evidence": first}
                for q in session["questions"]}
    with pytest.raises(ValueError, match="unanswered"):
        _call(app, binding, action="visual_verdict", answers={k: v for k, v in list(complete.items())[:2]})
    with pytest.raises(ValueError, match="must be yes, no or uncertain"):
        _call(app, binding, action="visual_verdict", answers={**complete, "player_reads": {
            "answer": "looks fine I think", "reason": "the child stands out", "evidence": first}})
    with pytest.raises(ValueError, match="say briefly what you saw"):
        _call(app, binding, action="visual_verdict", answers={**complete, "player_reads": {
            "answer": "yes", "reason": "ok", "evidence": first}})
    with pytest.raises(ValueError, match="`evidence` must be one of the captures"):
        _call(app, binding, action="visual_verdict", answers={**complete, "player_reads": {
            "answer": "yes", "reason": "the child stands out", "evidence": "art_imagined"}})

    with pytest.raises(ValueError, match="the measurement disagrees with a yes on edges_agree"):
        _call(app, binding, action="visual_verdict", answers=complete)
    complete["edges_agree"]["hints_addressed"] = "the test frame is a flat fill; no real painted edge disagrees here"
    passed = _call(app, binding, action="visual_verdict", answers=complete, notes="looked at both states")
    assert passed["visual_verdict"] == "passed" and passed["recorded"] == len(complete)
    work = app.gameplay.current(binding)
    assert work["visual"]["answers"]["edges_agree"]["evidence"] == first
    assert work["visual"]["by"] == ivo.id

    # An uncertain answer stays uncertain and is carried, not rounded up.
    unsure = _call(app, binding, action="visual_verdict", answers={**complete, "void_distinguishable": {
        "answer": "uncertain", "reason": "the void reads dark but I cannot judge it at this scale", "evidence": first}})
    assert unsure["visual_verdict"] == "open" and unsure["uncertain"] == ["void_distinguishable"]
    done = _call(app, binding, action="handoff", summary="Measured, captured and looked at.",
                 needs_human_play=["whether the void reads at speed"])
    assert done["status"] == "handed_off" and done["review_ready"] is True
    assert "uncertain" in app.ledger.bytes_of(done["handoff_artifact"]).decode()


@needs_godot
def test_a_visual_no_blocks_review_and_another_craft_s_defect_is_handed_over(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence", mechanics=["traversal", "gated_gap"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    session, verdict = _look_at_everything(app, binding, answers={"edges_agree": {
        "answer": "no", "reason": "the painting shows bank across the gap where the collision is a void"}})
    assert verdict["visual_verdict"] == "failed" and verdict["failed"] == ["edges_agree"]
    assert "cross_handoff" in verdict["next"]
    with pytest.raises(ValueError, match="which another craft owns"):
        _call(app, binding, action="handoff", summary="Mechanics good; the picture is not.")

    with pytest.raises(ValueError, match="a cross-craft handoff needs"):
        _call(app, binding, action="cross_handoff", issue="the art is wrong")
    with pytest.raises(ValueError, match="`geometry`"):
        _call(app, binding, action="cross_handoff", target_craft="environment_gameplay_artist",
              issue="the painted bank runs across the collision void and promises ground that is not there",
              requested_outcome="Repaint the ravine mouth", evidence=[session["evidence"][0]["id"]])
    with pytest.raises(ValueError, match="`evidence`"):
        _call(app, binding, action="cross_handoff", target_craft="environment_gameplay_artist",
              issue="the painted bank runs across the collision void and promises ground that is not there",
              requested_outcome="Repaint the ravine mouth", geometry={"void": "x 400→560"},
              acceptance=["the void reads as void"], evidence=["art_imagined"])
    shown = session["evidence"][0]["id"]
    handed = _call(app, binding, action="cross_handoff", target_craft="environment_gameplay_artist",
                   issue="the painted bank runs across the collision void and promises ground that is not there",
                   requested_outcome="Repaint the ravine mouth to the collision void",
                   geometry={"void": "x 400→560 at y 500", "far shelf starts": 560}, evidence=[shown],
                   acceptance=["the void reads as void all the way to x 560"])
    assert handed["target_craft"] == "environment_gameplay_artist" and handed["status"] == "proposed"
    waiting = _call(app, binding, action="handoff", summary="Mechanics measured; the picture disagrees with them.")
    assert waiting["status"] == "awaiting_craft" and waiting["review_ready"] is False
    report = app.ledger.bytes_of(waiting["handoff_artifact"]).decode()
    assert "not review-ready" in report and "Handed to Environment Gameplay Artist" in report
    assert "Repaint the ravine mouth to the collision void" in report
    assert "x 400→560 at y 500" in report and shown in report
    view = [v for v in app.gameplay.project_view(project.id) if v["title"] == "Gap"][0]
    assert view["visual"]["verdict"] == "failed"
    assert view["cross_handoffs"][0]["craft_id"] == "environment_gameplay_artist"

    # Who fixes a no is the answer's to say, not the checklist's: the same symptom can be ours or theirs.
    _look_at_everything(app, binding, answers={"surface_reads": {
        "answer": "no", "reason": "the painted bank sits above the collision line under the feet", "fixed_by": "art"}})
    theirs = _call(app, binding, action="handoff", summary="Mechanics measured; two art mismatches handed over.")
    assert theirs["status"] == "awaiting_craft"

    # A defect this craft owns is not handed away: it is fixed and captured again.
    _look_at_everything(app, binding, answers={"surface_reads": {
        "answer": "no", "reason": "the collision capsule sinks the child into the near shelf", "fixed_by": "gameplay"}})
    with pytest.raises(ValueError, match="that is this craft's to fix"):
        _call(app, binding, action="handoff", summary="still not right")


@needs_godot
def test_a_replaced_line_of_work_closes_instead_of_staying_open(world, monkeypatch):
    """The live proof left an open record whose accepted values were an experiment."""
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    first = _call(app, binding, action="contract", title="First idea", intent="calm confidence", mechanics=["jump"])
    _call(app, binding, action="playtest", sequence="jumps", label="jumps")
    second = _call(app, binding, action="contract", title="What we actually did", intent="calm confidence",
                   mechanics=["jump"])
    assert second["work_id"] != first["work_id"]
    replaced = app.gameplay.work(first["work_id"])
    assert replaced["status"] == "superseded" and replaced["superseded_by"] == second["work_id"]
    assert "replaced by" in replaced["closed_reason"]
    assert app.gameplay.runs(first["work_id"]), "its runs and evidence are kept"
    titles = [v["title"] for v in app.gameplay.project_view(project.id)]
    assert titles == ["What we actually did"]

    # A line of work that never ran closes when the run that opened it ends.
    other = _backed(app, project, ivo)
    _call(app, other, action="contract", title="Never played", intent="calm confidence", mechanics=["jump"])
    assert app.gameplay.close_execution(other.execution_id) == 1
    assert app.gameplay.work(app.gameplay.current(other, "Never played")["id"])["status"] == "abandoned"

    # And one can be closed by hand, with a reason, without losing anything.
    closed = _call(app, binding, action="close", work="What we actually did", reason="folded into the ravine work")
    assert closed["status"] == "abandoned"
    assert app.gameplay.runs(second["work_id"]) == []


@needs_godot
def test_a_cross_craft_handoff_sent_wrongly_is_closed_not_deleted(world, monkeypatch):
    """In the live proof every "the painting is wrong" turned out to be the engineer's own to fix."""
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Gap", intent="calm confidence", mechanics=["traversal"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    session, _ = _look_at_everything(app, binding, answers={"edges_agree": {
        "answer": "no", "reason": "the picture shows ground across the collision void", "fixed_by": "art"}})
    _call(app, binding, action="cross_handoff", target_craft="environment_gameplay_artist",
          issue="the painted bank crosses the void where the collision says nothing is there",
          requested_outcome="Repaint the ravine mouth to the collision void", geometry={"void": "x 400→560"},
          acceptance=["the void reads as void"], evidence=[session["evidence"][0]["id"]])
    assert _call(app, binding, action="handoff", summary="waiting on art")["status"] == "awaiting_craft"

    with pytest.raises(LookupError, match="no open cross-craft handoff"):
        _call(app, binding, action="cross_handoff", resolve="animation_craft", reason="not this one")
    with pytest.raises(ValueError, match="say what happened"):
        _call(app, binding, action="cross_handoff", resolve="environment_gameplay_artist", reason="no")
    closed = _call(app, binding, action="cross_handoff", resolve="environment_gameplay_artist", state="misrouted",
                   reason="it was our own: the project drew a stale import, not what the art holds")
    assert closed["still_open"] == [] and closed["final_owner"] == "godot_2d_gameplay_engineer"
    work = app.gameplay.work(app.gameplay.current(binding)["id"])
    entry = work["cross_handoffs"][0]
    assert entry["status"] == "misrouted" and "stale import" in entry["resolution"] and entry["issue"]
    assert entry["history"][-1]["status"] == "misrouted" and entry["target_craft"] == "environment_gameplay_artist"
    assert not app.gameplay.project_view(project.id)[0]["cross_handoffs"]
    # With the handoff closed and the look redone, the work can be review-ready.
    _look_at_everything(app, binding)
    ready = _call(app, binding, action="handoff", summary="the picture and the collision agree now")
    assert ready["status"] == "handed_off" and ready["review_ready"] is True


@needs_godot
def test_a_contract_for_work_this_project_already_has_continues_it(world):
    """The live proof forked a twin record with the same title and orphaned what the first had handed to art."""
    app, project, ivo, mara = world
    _game(project)
    first = _backed(app, project, ivo)
    made = _call(app, first, action="contract", title="Ravine crossing", intent="calm confidence",
                 mechanics=["traversal"])
    _call(app, first, action="playtest", sequence="jumps", label="jumps")

    later = _backed(app, project, ivo)  # a new run, days later
    again = _call(app, later, action="contract", title="Ravine crossing", intent="calm confidence, checked again",
                  mechanics=["traversal", "camera"])
    assert again["work_id"] == made["work_id"], "the same work, carried on"
    assert again["continued"]["runs"] == 1
    assert len(app.gameplay.runs(made["work_id"])) == 1
    assert [w["title"] for w in app.gameplay.project_view(project.id)] == ["Ravine crossing"]
    # A different title is a different line of work, and the first is left as it was.
    other = _call(app, later, action="contract", title="Hill-house finish", intent="calm confidence",
                  mechanics=["traversal"])
    assert other["work_id"] != made["work_id"]
    assert app.gameplay.work(made["work_id"])["status"] == "open"


# ── what a continuation may and may not change ───────────────────────────────
@needs_godot
def test_a_thinner_continuation_cannot_stop_the_work_being_checked(world, monkeypatch):
    """The live proof's continuation omitted the temporary surface and the checklist shrank from ten to six."""
    app, project, ivo, mara = world
    _game(project)
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence",
          mechanics=["traversal", "gated_gap", "temporary_surface"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    full = {q["id"] for q in _call(app, binding, action="looking")["questions"]}
    assert {"route_reads_solid", "state_agrees"} <= full

    later = _backed(app, project, ivo)
    thin = _call(app, later, action="contract", title="Ravine crossing", intent="calm confidence, checked again",
                 mechanics=["traversal"])
    assert thin["continued"]["kept_despite_omission"] == ["gated_gap", "temporary_surface"]
    assert {q["id"] for q in _call(app, later, action="looking")["questions"]} == full
    assert "temporary_surface" in PlayabilityContract.from_dict(thin["contract"]).mechanics
    assert [r["mechanic"] for r in thin["requirements"] if r["status"] == "active"] == \
        ["gated_gap", "temporary_surface", "traversal"]

    # A range an earlier contract set by hand is not loosened by a continuation that forgets it either.
    _call(app, later, action="contract", title="Ravine crossing", intent="calm confidence",
          mechanics=["traversal"], overrides={"fall_recovery_time": [0, 0.9]})
    again = _call(app, later, action="contract", title="Ravine crossing", intent="calm confidence",
                  mechanics=["traversal"])
    assert again["contract"]["measures"]["fall_recovery_time"]["range"] == [0.0, 0.9]

    # Retiring is explicit, and only then does the checking stop.
    retired = _call(app, later, action="contract", title="Ravine crossing", intent="calm confidence",
                    mechanics=["traversal"], retire=["temporary_surface"],
                    retire_reason="the lantern route is permanent in this pass; nothing appears or disappears")
    assert retired["continued"]["retired"] == ["temporary_surface"]
    assert "state_agrees" not in {q["id"] for q in _call(app, later, action="looking")["questions"]}
    record = [r for r in retired["requirements"] if r["mechanic"] == "temporary_surface"][0]
    assert record["status"] == "retired" and "permanent" in record["retire_reason"]


@needs_godot
def test_retiring_a_check_on_work_already_handed_back_asks_chris_first(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    app.settings.put("autonomy", {"profile": "guided"})
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence",
          mechanics=["traversal", "temporary_surface"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    _look_at_everything(app, binding)
    _call(app, binding, action="handoff", summary="Handed back once already.")

    asked = _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence",
                  mechanics=["traversal"], retire=["temporary_surface"],
                  retire_reason="the route is permanent now")
    assert asked["continued"]["retirement_needs_chris"] == ["temporary_surface"]
    assert "temporary_surface" in PlayabilityContract.from_dict(asked["contract"]).mechanics, "still checked"
    item = [i for i in app.attention.open_items(project.id) if i.payload.get("gameplay_retire")][0]
    assert "Stop checking" in item.title and item.needs_user

    app.work.respond(item.id, "no", author="human:chris")
    assert "temporary_surface" in app.gameplay.effective_mechanics(app.gameplay.current(binding))
    asked = _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence",
                  mechanics=["traversal"], retire=["temporary_surface"], retire_reason="the route is permanent now")
    item = [i for i in app.attention.open_items(project.id) if i.payload.get("gameplay_retire")][0]
    app.work.respond(item.id, "yes", author="human:chris")
    assert "temporary_surface" not in app.gameplay.effective_mechanics(app.gameplay.current(binding))


# ── a handoff becomes someone's work ─────────────────────────────────────────
def _objective(app, project, members):
    from verdell.workbench import WorkPieceDraft
    return app.workbench.install(
        project_id=project.id, title="The ravine room", intent="A crossing that can be trusted",
        criteria=("the child crosses the lit route without falling", "the gap cannot be jumped unaided"),
        pieces=(WorkPieceDraft(key="a", title="Build the room", description="graybox and mechanic",
                               owner_id=members[0].id, artifact_expectation="a playable room"),
                WorkPieceDraft(key="b", title="Verify the crossing", description="measure and capture it",
                               owner_id=members[0].id, artifact_expectation="a measured, captured crossing")),
        member_ids=frozenset(m.id for m in members))


@needs_godot
def test_a_cross_craft_handoff_waits_for_a_specialist_then_becomes_their_work(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    _objective(app, project, [ivo, mara])
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence", mechanics=["traversal"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    session, _ = _look_at_everything(app, binding, answers={"edges_agree": {
        "answer": "no", "reason": "the painting shows ground across the collision void", "fixed_by": "art"}})
    shown = session["evidence"][0]["id"]
    ask = dict(action="cross_handoff", target_craft="environment_gameplay_artist",
               issue="the painted bank runs across the collision void, promising ground that is not there",
               requested_outcome="Align the ravine's painted edge with its collision",
               geometry={"void": "x 400→560 at y 500", "far shelf starts": 560},
               acceptance=["the void reads as void all the way to x 560", "the far edge sits on y 500"],
               evidence=[shown])

    # Nobody is backed by that craft yet: it waits, and says exactly why (the craft is declared, not built).
    waiting = _call(app, binding, **ask)
    assert waiting["status"] == "proposed" and "nobody in this project is backed by the Environment Gameplay Artist" \
        in waiting["pending"] and "declared, not built yet" in waiting["pending"]
    assert [p.owner_id for p in app.workbench.list_pieces(app.workbench.current_objective(project.id).id)] == \
        [ivo.id, ivo.id], "nothing was invented for a member who is not backed by that craft"

    # Asking again does not file it twice.
    again = _call(app, binding, **ask)
    assert again["already_open"] and len(app.gameplay.current(binding)["cross_handoffs"]) == 1

    # Chris backs Mara with that craft; the waiting work becomes hers.
    routed = app.product.set_member_craft(mara.id, specialist_id="environment_gameplay_artist", project_id=project.id)
    assert [r["outcome"] for r in routed["routed"]] == ["Align the ravine's painted edge with its collision"]
    pieces = app.workbench.list_pieces(app.workbench.current_objective(project.id).id)
    piece = [p for p in pieces if p.owner_id == mara.id][0]
    assert piece.title == "Align the ravine's painted edge with its collision"
    assert piece.status == "queued"
    assert "promising ground that is not there" in piece.description
    assert "Ivo Mercer" in piece.description and "Ravine crossing" in piece.description
    assert "x 400→560 at y 500" in piece.description and shown in piece.description
    assert "the void reads as void all the way to x 560" in piece.artifact_expectation

    entry = app.gameplay.current(binding)["cross_handoffs"][0]
    assert entry["status"] == "queued" and entry["piece_id"] == piece.id and entry["routed_to"] == mara.id
    assert entry["source_craft"] == "godot_2d_gameplay_engineer" and entry["provenance"]["member"] == "Ivo Mercer"
    view = app.gameplay.project_view(project.id)[0]["cross_handoffs"][0]
    assert view["craft"] == "Environment Gameplay Artist" and view["owner"] == "Mara Quill" and view["status"] == "queued"

    # Re-filing the same defect still does not duplicate the work.
    assert _call(app, binding, **ask)["already_open"] == entry["id"]
    assert len([p for p in app.workbench.list_pieces(app.workbench.current_objective(project.id).id)
                if p.owner_id == mara.id]) == 1

    # Completing the Workbench piece does not close an Environment Gameplay Artist handoff — that craft's
    # acceptance gate does. The origin stays active, honestly unfinished.
    app.gameplay.piece_finished(piece.id, "complete")
    closed = app.gameplay.current(binding)["cross_handoffs"][0]
    assert closed["status"] == "active" and closed["history"][-1]["piece_status"] == "complete"
    assert closed.get("resolution") in ("", None)


@needs_godot
def test_a_handoff_never_goes_to_a_member_who_is_not_backed_by_the_craft(world, monkeypatch):
    app, project, ivo, mara = world
    _game(project)
    _objective(app, project, [ivo, mara])
    binding = _backed(app, project, ivo)
    _call(app, binding, action="contract", title="Ravine crossing", intent="calm confidence", mechanics=["traversal"])
    _render(monkeypatch)
    _call(app, binding, action="playtest", label="states", player="Player",
          steps=[{"label": "before", "for": 0.4, "shot": "before"}])
    session, _ = _look_at_everything(app, binding)
    shown = session["evidence"][0]["id"]
    with pytest.raises(ValueError, match="a stable craft id"):
        _call(app, binding, action="cross_handoff", target_craft="", issue="the painting is wrong somewhere here",
              requested_outcome="repaint it", geometry={"x": 1}, acceptance=["looks right"], evidence=[shown])
    with pytest.raises(ValueError, match="that is this craft's own work"):
        _call(app, binding, action="cross_handoff", target_craft="godot_2d_gameplay_engineer",
              issue="the painting is wrong somewhere here", requested_outcome="repaint it", geometry={"x": 1},
              acceptance=["looks right"], evidence=[shown])
    unknown = _call(app, binding, action="cross_handoff", target_craft="sound_designer",
                    issue="the crossing needs a sound when the route settles, which nothing provides",
                    requested_outcome="Add a settling sound", geometry={"route": "x 400→560"},
                    acceptance=["the route's settling is audible"], evidence=[shown])
    assert unknown["status"] == "proposed" and "no craft with the id 'sound_designer'" in unknown["pending"]
    # Mara is in the project but backed by nothing: the work does not drift to her.
    assert {p.owner_id for p in app.workbench.list_pieces(app.workbench.current_objective(project.id).id)} == {ivo.id}
    assert app.gameplay.route_pending(project.id) == []
