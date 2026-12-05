"""The Godot 2D Gameplay Engineer's craft as data and checks: no app, no model, no Godot.

What is checked is the professional knowledge that must not live only in prose: feel words become ranges, contracts
carry only what the mechanic needs, the envelope computes what the tunables imply (including coyote travel), the
failure catalogue answers symptoms, the static checks catch the defects the handbook names, and the playtest analysis
turns telemetry into the measures a contract is judged by.
"""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image

from verdell.crafts import godot_gameplay as craft
from verdell.crafts.godot_gameplay import looking, requirements
from verdell.crafts.godot_gameplay.contract import INVARIANTS, PlayabilityContract, draft, evaluate
from verdell.crafts.godot_gameplay.envelope import envelope, gap_verdict, map_roles
from verdell.crafts.godot_gameplay.library import (FAILURES, FEEL, MEASURES, MECHANICS, RECIPES, combine_feel, diagnose,
                                                   feel_words, mechanics_in)
from verdell.crafts.godot_gameplay.playtest import SEQUENCES, analyze, framerate_drift, script_errors, sequence
from verdell.crafts.godot_gameplay.project_checks import inspect_project
from verdell.crafts.registry import ASSIGNMENT, specialist, specialists
from verdell.godot import _sprite_frames_tres, _sprite_scene_tscn

RAVINE_PLAYER = {"run_speed": 245.0, "ground_acceleration": 1800.0, "air_acceleration": 1050.0, "stop_friction": 2200.0,
                 "air_friction": 450.0, "jump_velocity": -500.0, "gravity": 1450.0, "coyote_time": 0.12,
                 "jump_buffer_time": 0.12, "fall_respawn_y": 1520.0, "pose_fps": 12.0}


# ── the package ──────────────────────────────────────────────────────────────
def test_both_crafts_are_registered_with_versions_and_how_they_back_members():
    found = specialists()
    assert set(found) == {"godot_2d_gameplay_engineer", "unreal_level_builder", "asset_3d_preparer",
                          "mocap_animator", "concept_artist"}
    engineer = specialist("godot_2d_gameplay_engineer")
    assert engineer.name == "Godot 2D Gameplay Engineer" and engineer.version and engineer.tool == "verdell_gameplay"
    assert engineer.backing == ASSIGNMENT
    with pytest.raises(LookupError):
        specialist("level_designer")


def test_handbook_carries_the_craft_sections_the_tools_point_to():
    sections = craft.handbook_sections()
    for name in ("Role charter", "Player movement", "Movement feel", "Camera", "Collision", "animation / gameplay",
                 "Interactions", "Recovery", "Performance", "Playability Contract", "Tools", "Recipes",
                 "Quality rubric", "Failure library", "Handoff contract", "Provenance", "Learned notes"):
        assert craft.handbook_section(name) is not None, name
    tools = craft.handbook_section("tools")[1]
    for real in ("verdell_godot", "mcp__godot__", "screenshot_game", "godot_game_time", "verdell_gameplay", "playtest"):
        assert real in tools
    assert "What does not exist" in tools
    assert len(sections) >= 19


def test_working_card_is_bounded_and_points_at_the_tool_not_the_handbook_text():
    card = craft.WORKING_CARD
    assert len(card) < 3500
    assert "verdell_gameplay" in card and "handoff" in card and "code" in card
    assert craft.handbook_text()[:2000] not in card


def test_charter_owns_play_and_not_final_art_or_scope():
    assert "collisions" in craft.OWNS and "instrumentation" in craft.OWNS
    assert "final sprite creation" in craft.DOES_NOT_OWN and "expanding game scope" in craft.DOES_NOT_OWN


def test_gameplay_work_is_recognised_from_the_brief():
    assert craft.is_gameplay_work("Tune the jump so the ravine crossing feels calm")
    assert craft.is_gameplay_work("playtest the traversal and check collision")
    assert not craft.is_gameplay_work("paint a dusk woodland backdrop")


# ── feel, mechanics, contracts ───────────────────────────────────────────────
def test_feel_words_are_found_in_intent_and_become_ranges():
    assert feel_words("calm confidence") == ["calm", "confident"]
    assert feel_words("snappy but forgiving") == ["responsive", "forgiving"]
    combined = combine_feel(["calm", "confident"])
    assert combined["ranges"]["coyote_time"] == (0.08, 0.15)
    assert combined["ranges"]["destination_visible"] == (1, 1)
    assert not combined["conflicts"]


def test_conflicting_feel_words_are_named_not_hidden():
    combined = combine_feel(["floaty", "twitchy"])
    assert any(c.startswith("time_to_apex") and "floaty" in c and "twitchy" in c for c in combined["conflicts"])
    assert "time_to_apex" in combined["ranges"]  # the first word's range stands until someone decides


def test_every_feel_hypothesis_is_a_known_measure():
    for feel in FEEL.values():
        for key, (lo, hi) in feel.hypotheses.items():
            assert key in MEASURES, (feel.word, key)
            assert lo <= hi
    for mechanic in MECHANICS.values():
        assert all(key in MEASURES for key in mechanic["measures"])


def test_traversal_contract_carries_only_traversal_measures():
    contract = draft(title="Ravine crossing", intent="calm confidence; the lantern reveals a bridge across an otherwise "
                                                     "uncrossable ravine", mechanics=["traversal", "gated_gap",
                                                                                      "temporary_surface"],
                     regions={"takeoff": [440, 440, 120, 64], "landing": [720, 440, 160, 64]})
    assert contract.feel == ["calm", "confident"]
    assert "startup" not in contract.measures and "hitstop" not in contract.measures
    assert contract.measures["gap_crossable_without_route"]["range"] == [0, 0]
    assert contract.measures["surface_on_inside_player"]["range"] == [0, 0]
    assert contract.measures["fall_recovery_time"]["range"] == [0.0, 1.2]
    assert contract.measures["reads_clearly"]["source"] == "judgement"
    assert contract.evidence[0] == "screenshots from the running game"
    text = contract.text()
    assert "Must be visible together" in text and "provisional" in text
    assert PlayabilityContract.from_dict(json.loads(json.dumps(contract.as_dict()))).measures == contract.measures


def test_combat_contract_uses_frame_data_instead_of_jump_values():
    contract = draft(title="Sword swing", intent="a committed, weighty melee attack", mechanics=["melee_combat"])
    assert {"startup", "active", "recovery", "hitstop", "knockback", "invulnerability"} <= set(contract.measures)
    assert "jump_height" not in contract.measures


def test_mechanics_are_read_from_the_intent_when_not_named():
    assert {"jump", "temporary_surface", "camera"} <= set(mechanics_in("the jump onto the revealed bridge with the camera"))
    with pytest.raises(ValueError):
        draft(title="x", intent="make it nice")


def test_evaluation_separates_pass_fail_unmeasured_and_judgement():
    contract = draft(title="Jump", intent="precise jump", mechanics=["jump"], overrides={"jump_height": [1.5, 2.0]})
    result = evaluate(contract, {"jump_height": 1.88, "framerate_drift": 9.0, "input_latency": 0})
    by = {r["measure"]: r["status"] for r in result["rows"]}
    assert by["jump_height"] == "pass" and by["framerate_drift"] == "fail" and by["time_to_apex"] == "unmeasured"
    assert result["counts"]["fail"] == 1
    assert INVARIANTS["surface_off_under_player"] == (0, 0)


# ── the envelope ─────────────────────────────────────────────────────────────
def test_envelope_from_the_ravine_player_includes_coyote_travel():
    env = envelope(RAVINE_PLAYER, player_height=48, player_width=30)
    assert env["roles"]["deceleration"] == "stop_friction" and env["roles"]["jump_buffer"] == "jump_buffer_time"
    px = env["px"]
    assert px["jump_height"] == pytest.approx(86.2, abs=0.1)
    assert px["time_to_apex"] == pytest.approx(0.345, abs=0.001)
    assert px["jump_reach"] == pytest.approx(169.0, abs=0.1)
    assert px["gap_reach_with_coyote"] == pytest.approx(198.4, abs=0.1)
    assert px["fall_ratio"] == 1.0 and px["air_control"] == pytest.approx(0.58, abs=0.01)
    assert env["ch"]["jump_height"] == pytest.approx(1.8, abs=0.01)
    verdict = gap_verdict(160, env)
    assert verdict["crossable"] is True and verdict["margin"] > 30


def test_envelope_accepts_designer_units_and_fall_multipliers():
    env = envelope({"speed": 300, "jump_height": 96, "time_to_apex": 0.4, "fall_gravity_multiplier": 2.0})
    assert env["px"]["jump_height"] == pytest.approx(96, abs=0.1)
    assert env["px"]["fall_ratio"] == pytest.approx(0.71, abs=0.01)
    assert map_roles({"Player": {"move_speed": 1, "gravity": 2}})["run_speed"] == "Player.move_speed"


# ── recipes and failures ─────────────────────────────────────────────────────
def test_the_six_production_recipes_exist_with_checks_and_evidence():
    assert [r.name[0] for r in RECIPES.values()] == ["A", "B", "C", "D", "E", "F"]
    for recipe in RECIPES.values():
        assert len(recipe.steps) >= 5 and recipe.checks and recipe.evidence


def test_failure_catalogue_covers_the_named_failures_and_answers_symptoms():
    symptoms = {f.symptom for f in FAILURES}
    for required in ("Technically moves but feels sluggish", "Jump reaches the target but feels floaty",
                     "Camera hides the destination", "Animation delays player control",
                     "Visual platform and collision disagree", "Mechanic activates visually before mechanically",
                     "Mechanic activates mechanically before visually", "Temporary platform disappears under the player",
                     "Controller works at one frame rate but changes at another", "Imported sprites contain blank frames",
                     "Pivot shifts between animations", "State machine gets stuck", "Respawn leaves stale mechanic state",
                     "Interaction zone is too precise", "Gameplay works only because the developer knows what to do"):
        assert required in symptoms, required
    for failure in FAILURES:
        assert failure.causes and failure.diagnose and failure.repair
    assert diagnose("the jump feels floaty")[0].id == "floaty"
    assert diagnose("the bridge vanished and I fell through")[0].id == "surface_vanishes_under_player"
    assert diagnose("players jump across without using the lantern, it skips the mechanic")[0].id in ("gap_bypassed",
                                                                                                      "developer_knowledge")


# ── static project checks ────────────────────────────────────────────────────
PROJECT = """[application]
config/name="Probe"
run/main_scene="res://main.tscn"

[input]
move_left={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":65)]}
move_right={"deadzone":0.3,"events":[Object(InputEventKey,"physical_keycode":68)]}
jump={"deadzone":0.3,"events":[]}
"""


def test_inspect_finds_missing_actions_process_movement_and_hidden_tunables(tmp_path):
    (tmp_path / "project.godot").write_text(PROJECT)
    (tmp_path / "player.gd").write_text(
        "extends CharacterBody2D\nvar gravity := 900.0\n@export var speed := 200.0\n"
        "func _process(delta):\n\tvelocity.x = speed\n\tmove_and_slide()\n"
        "func _physics_process(delta):\n\tvelocity.y += gravity\n\tvelocity.x = lerp(velocity.x, 0.0, 0.2)\n")
    result = inspect_project(tmp_path, expected_actions=["move_left", "move_right", "jump", "activate"])
    messages = [(f["check"], f["status"], f["message"]) for f in result["findings"]]
    assert ("input_actions", "fail", "input action 'jump' has no bound key or button") in messages
    assert ("input_actions", "fail", "input action 'activate' is not defined in project.godot") in messages
    assert any(c == "physics_tick" and s == "fail" for c, s, _ in messages)
    assert any(c == "frame_rate" and "without delta" in m for c, _, m in messages)
    assert any(c == "frame_rate" and "lerp" in m for c, _, m in messages)
    assert any(c == "tunables_exposed" and "gravity is a plain variable" in m for c, _, m in messages)
    assert result["tunables"] == {"player.gd": {"speed": 200.0}}


def _sheet(tmp_path, *, blank_last: bool) -> dict:
    image = Image.new("RGBA", (192, 64), (0, 0, 0, 0))
    for index in range(3 if blank_last else 4):
        for x in range(10, 50):
            for y in range(10, 60):
                image.putpixel((index * 48 + (x % 48), y), (200, 40, 40, 255))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    folder = tmp_path / "assets"
    folder.mkdir(exist_ok=True)
    (folder / "hero_walk.png").write_bytes(buffer.getvalue())
    return {"frame_width": 48, "frame_height": 64, "columns": 4, "rows": 1, "fps": 12, "loop": True,
            "pivot": {"x": 24, "y": 60}, "animation": "walk",
            "frames": [{"index": i, "x": i * 48, "y": 0, "w": 48, "h": 64} for i in range(4)]}


def test_sprite_resources_are_checked_against_metadata_and_pixels(tmp_path):
    (tmp_path / "project.godot").write_text(PROJECT)
    meta = _sheet(tmp_path, blank_last=False)
    godot = {"texture": "res://assets/hero_walk.png", "sprite_frames": "res://assets/hero_walk_frames.tres",
             "animation": "walk", "frame_count": 4, "hframes": 4, "vframes": 1, "offset": [-24, -60], "loop": True}
    (tmp_path / "assets" / "hero_walk.sprite.json").write_text(json.dumps({**meta, "godot": godot}))
    (tmp_path / "assets" / "hero_walk_frames.tres").write_text(
        _sprite_frames_tres(godot["texture"], meta["frames"], "walk", 12, True))
    (tmp_path / "assets" / "hero_walk.tscn").write_text(_sprite_scene_tscn(godot, name="HeroWalk"))
    good = {f["check"]: f["status"] for f in inspect_project(tmp_path)["findings"] if f["check"].startswith("sprite")}
    assert good == {"sprite_frame_count": "pass", "sprite_blank_frames": "pass", "sprite_loop": "pass",
                    "sprite_pivot": "pass"}

    # A sheet whose last cell is empty, imported as the whole grid, as a one-shot, centered: every defect is named.
    meta = _sheet(tmp_path, blank_last=True)
    meta["qa"] = {"empty": [False, False, False, True]}
    (tmp_path / "assets" / "hero_walk.sprite.json").write_text(json.dumps({**meta, "godot": godot}))
    (tmp_path / "assets" / "hero_walk_frames.tres").write_text(
        _sprite_frames_tres(godot["texture"], meta["frames"], "walk", 12, False))
    (tmp_path / "assets" / "hero_walk.tscn").write_text('[gd_scene format=3]\n[node name="HeroWalk" type="AnimatedSprite2D"]\n')
    bad = {f["check"]: (f["status"], f["message"]) for f in inspect_project(tmp_path)["findings"]
           if f["check"].startswith("sprite")}
    assert bad["sprite_frame_count"][0] == "fail" and "blank cells included" in bad["sprite_frame_count"][1]
    assert bad["sprite_blank_frames"] == ("fail", "frames [3] are fully transparent")
    assert bad["sprite_loop"][0] == "fail" and bad["sprite_pivot"][0] == "fail"


# ── playtest analysis ────────────────────────────────────────────────────────
def _telemetry(frames, events, **extra):
    return {"frames": frames, "events": events, "inventory": {"physics_fps": 60, "player_shapes": [
        {"rect": [0, 0, 30, 48], "type": "CapsuleShape2D"}], "camera": {"visible": [0, 0, 1152, 648]}}, **extra}


def test_analysis_measures_a_jump_latency_and_run():
    fps = 60
    frames, events = [], []
    y, vy, x, vx = 504.0, 0.0, 100.0, 0.0
    events.append({"t": 0.0, "type": "camera", "rect": [0, 0, 1152, 648]})
    events.append({"t": 5 / fps, "type": "press", "action": "jump"})
    for tick in range(0, 60):
        t = tick / fps
        grounded = y >= 504.0 and vy >= 0
        if tick == 6:  # the tick after the press lands: the jump happened on the press tick
            events.append({"t": t, "type": "jump_start", "position": [x, 495.7], "velocity": [0, -500]})
        frames.append([t, x, y, vx, vy, 1 if grounded else 0])
        if tick == 5:
            vy = -500.0
        if tick >= 5:
            vy += 1450 / fps if tick > 5 else 0
            y = min(504.0, y + vy / fps)
            if y >= 504.0 and tick > 6:
                vy = 0.0
    apex_tick = next(i for i in range(7, 60) if frames[i][4] >= 0)
    events.append({"t": frames[apex_tick][0], "type": "apex", "position": [x, frames[apex_tick - 1][2]]})
    land_tick = next(i for i in range(apex_tick, 60) if frames[i][5])
    events.append({"t": frames[land_tick][0], "type": "land", "position": [x, 504.0], "on": "Ground"})
    events.sort(key=lambda e: e["t"])
    metrics = analyze(_telemetry(frames, events))
    assert metrics["input_latency"] == 0
    jump = metrics["jumps"][0]
    assert jump["held_to_apex"] and jump["landed_on"] == "Ground"
    assert metrics["jump_height_px"] == pytest.approx(86, abs=6)
    assert metrics["jump_height"] == pytest.approx(1.8, abs=0.15)
    assert metrics["time_to_apex"] == pytest.approx(0.345, abs=0.03)


def test_analysis_counts_flicker_falls_unsafe_surfaces_reset_and_framing():
    events = [
        {"t": 0.0, "type": "camera", "rect": [0, 0, 1152, 648]},
        {"t": 1.0, "type": "leave_ground", "position": [728, 502.5]},
        {"t": 1.0167, "type": "land", "position": [729, 504], "on": "Far"},
        {"t": 2.0, "type": "leave_ground", "position": [566, 504]},
        {"t": 3.2, "type": "teleport", "from": [700, 1520], "to": [270, 489]},
        {"t": 3.35, "type": "land", "position": [270, 504], "on": "Near"},
        {"t": 4.0, "type": "watch", "label": "bridge_state", "from": "dormant", "to": "winding"},
        {"t": 4.5, "type": "surface_on", "body": "Bridge"},
        {"t": 4.5, "type": "unsafe_surface_on_inside_player", "body": "Bridge", "depth": 12.0, "position": [600, 520]},
        {"t": 5.0, "type": "call", "target": ".:reset_room"},
        {"t": 5.0167, "type": "watch", "label": "bridge_state", "from": "winding", "to": "dormant"},
        {"t": 6.0, "type": "jump_start", "position": [540, 496], "velocity": [245, -500]},
    ]
    frames = [[i / 60, 100, 504, 0, 0, 1] for i in range(420)]
    telemetry = _telemetry(frames, events, watch_start={"bridge_state": "dormant"})
    metrics = analyze(telemetry, regions={"landing": [720, 440, 160, 64], "offscreen": [1200, 440, 100, 64]})
    assert metrics["ground_flicker"] == 1 and metrics["ground_flicker_at"] == [[728, 502.5]]
    assert metrics["fall_recovery_time"] == pytest.approx(1.35, abs=0.01)
    assert metrics["surface_on_inside_player"] == 1 and metrics["surface_off_under_player"] == 0
    assert metrics["reset_clean"] == 1
    assert metrics["destination_visible"] == 0 and metrics["framing"][0]["hidden"] == ["offscreen"]
    assert metrics["timeline"]["bridge_state"] == [[4.0, "winding"], [5.017, "dormant"]]


def test_frame_rate_drift_ignores_tick_quantised_time_but_not_height():
    drift = framerate_drift({30: {"jump_height_px": 93.7, "time_to_apex": 0.4}, 60: {"jump_height_px": 90.3,
                                                                                    "time_to_apex": 0.367}})
    assert drift["framerate_drift"] == pytest.approx(3.8, abs=0.1)


def test_sequences_are_reproducible_step_lists():
    assert set(SEQUENCES) >= {"run_stop_turn", "jumps", "gap_sweep", "fall_recovery", "activate_cross",
                              "cancel_activation", "activate_while_entering", "reset_mid_mechanic"}
    sweep = sequence("gap_sweep", {"edge_x": 560, "offsets": [-10, 0, 10]})
    assert len(sweep) == 3 and sweep[2][1]["until"] == "x >= 570.0"
    assert sequence("jumps") == sequence("jumps")
    assert sequence("reset_mid_mechanic", {"reset": ".:reset_room"})[0][2]["call"] == ".:reset_room"
    with pytest.raises(ValueError):
        sequence("gap_sweep")
    with pytest.raises(ValueError):
        sequence("moonwalk")


def test_script_errors_are_read_from_godot_output():
    stderr = ("Godot Engine v4\nSCRIPT ERROR: Invalid access to property 'x'\n   at: _physics_process (res://player.gd:10)\n"
              "ERROR: something in the engine\n   at: core.cpp\nPLAYTEST_ERROR ignored\n")
    assert script_errors(stderr) == ["SCRIPT ERROR: Invalid access to property 'x' at: _physics_process (res://player.gd:10)"]


# ── looking at the evidence ──────────────────────────────────────────────────
def test_the_checklist_adapts_to_the_mechanics_and_names_who_fixes_a_no():
    traversal = {q.id: q for q in looking.questions_for(["traversal", "gated_gap", "temporary_surface", "camera"])}
    assert {"player_reads", "action_lane_clear", "surface_reads", "edges_agree", "takeoff_clear", "destination_clear",
            "void_distinguishable", "camera_frames_decision", "route_reads_solid", "state_agrees"} == set(traversal)
    assert traversal["edges_agree"].owner == "art" and traversal["surface_reads"].owner == "gameplay"
    combat = {q.id for q in looking.questions_for(["melee_combat"])}
    assert "attack_reads" in combat and "route_reads_solid" not in combat
    # Every capture is asked these, whatever the mechanic.
    assert {"player_reads", "action_lane_clear", "surface_reads", "edges_agree"} <= {q.id for q in
                                                                                     looking.questions_for(["jump"])}
    for question in looking.QUESTIONS:
        assert question.text.endswith("?") and question.wants


def test_answers_are_read_generously_but_uncertain_is_never_rounded_up():
    assert looking.normalise("Yes") == "yes" and looking.normalise(True) == "yes"
    assert looking.normalise("no") == "no" and looking.normalise(False) == "no"
    for unsure in ("uncertain", "Unsure", "not sure from this frame", "cannot tell", "?"):
        assert looking.normalise(unsure) == "uncertain", unsure
    assert looking.normalise("probably fine") == ""
    answer = lambda state: {"answer": state}  # noqa: E731
    assert looking.verdict_of({"a": answer("yes"), "b": answer("yes")}) == "passed"
    assert looking.verdict_of({"a": answer("yes"), "b": answer("uncertain")}) == "open"
    assert looking.verdict_of({"a": answer("no"), "b": answer("uncertain")}) == "failed"


def _collision(*bodies) -> dict:
    return {"collision": [{"body": name, "active": active, "shapes": [{"rect": list(rect)}]}
                          for name, rect, active in bodies], "camera": {"visible": [0, 0, 960, 540]}}


def test_surfaces_and_voids_follow_the_collision_state_at_that_moment():
    inventory = _collision(("Near", [0, 500, 400, 40], True), ("Bridge", [400, 500, 160, 40], False),
                           ("Far", [560, 500, 400, 40], True))
    telemetry = {"inventory": inventory, "events": [{"t": 1.0, "type": "surface_on", "body": "Bridge"}]}
    surfaces, voids = looking.surfaces_and_voids(inventory, active=looking.active_at(telemetry, 0.5))
    assert [s["body"] for s in surfaces] == ["Near", "Far"]
    assert voids[0]["x0"] == 400 and voids[0]["x1"] == 560 and voids[0]["between"] == ["Near", "Far"]
    # Once the bridge is solid there is no void left.
    surfaces, voids = looking.surfaces_and_voids(inventory, active=looking.active_at(telemetry, 1.5))
    assert [s["body"] for s in surfaces] == ["Near", "Bridge", "Far"] and voids == []


def _frame(path, *, ground_from=0, ground_to=960, top=500):
    image = Image.new("RGB", (960, 540), (40, 90, 100))
    for x in range(ground_from, ground_to):
        for y in range(top, 540):
            image.putpixel((x, y), (28, 44, 38))
    image.save(path)
    return str(path)


def test_the_picture_is_measured_against_the_collision_as_a_hint(tmp_path):
    inventory = _collision(("Near", [0, 500, 400, 40], True), ("Far", [560, 500, 400, 40], True))
    telemetry = {"inventory": inventory, "events": [{"t": 0.5, "type": "shot", "name": "f", "path": str(tmp_path / "f.png"),
                                                     "camera": [0, 0, 960, 540]}]}
    honest = _frame(tmp_path / "f.png", ground_from=0, ground_to=400)
    _frame(tmp_path / "far.png", ground_from=560, ground_to=960)  # the far shelf drawn separately, same frame in the test
    measured = looking.collision_agreement(honest, telemetry)
    assert measured["measured"] and measured["at"] == 0.5
    near = next(s for s in measured["surfaces"] if s["body"] == "Near")
    assert near["columns_with_a_visible_edge"] > 0.9 and abs(near["median_offset_px"]) <= 2
    assert measured["voids"][0]["columns_that_look_like_a_surface"] == 0
    assert not any("promising ground" in hint for hint in measured["hints"])

    # The ravine's defect: the painting keeps drawing ground across the collision void.
    lying = _frame(tmp_path / "lying.png", ground_from=0, ground_to=960)
    telemetry["events"][0]["path"] = lying
    measured = looking.collision_agreement(lying, telemetry)
    void = measured["voids"][0]
    assert void["columns_that_look_like_a_surface"] > 0.9
    assert void["looks_solid_from_x"] < 420 and void["looks_solid_to_x"] > 540
    assert any("promising ground that is not there" in hint for hint in measured["hints"])
    strip = looking.agreement_strip(lying, telemetry)
    assert strip[:8] == b"\x89PNG\r\n\x1a\n" and len(strip) > 1000


def test_a_capture_that_cannot_be_read_is_said_so_not_guessed(tmp_path):
    missing = looking.collision_agreement(tmp_path / "nothing.png", {"inventory": _collision(("A", [0, 0, 10, 10], True))})
    assert missing["measured"] is False and "could not read" in missing["why"]


def test_stale_imports_are_named_so_a_capture_is_not_of_art_nobody_holds(tmp_path):
    """Half of the ravine's apparent art/collision disagreement was art edited on disk and never reimported."""
    import hashlib
    from verdell.crafts.godot_gameplay.project_checks import stale_imports

    (tmp_path / "project.godot").write_text(PROJECT)
    art = tmp_path / "art"
    art.mkdir()
    source = art / "bank.svg"
    source.write_text("<svg/>")
    cache = tmp_path / ".godot" / "imported"
    cache.mkdir(parents=True)
    (cache / "bank.svg-abc.ctex").write_bytes(b"imported")
    (cache / "bank.svg-abc.md5").write_text(f'source_md5="{hashlib.md5(source.read_bytes()).hexdigest()}"\n')
    (art / "bank.svg.import").write_text('[remap]\n\npath="res://.godot/imported/bank.svg-abc.ctex"\n')
    assert stale_imports(tmp_path) == []
    assert ("stale_imports", "pass") in {(f["check"], f["status"]) for f in inspect_project(tmp_path)["findings"]}

    source.write_text("<svg width='2'/>")  # the ravine widened on disk, never reimported
    assert stale_imports(tmp_path) == [{"source": "art/bank.svg", "status": "stale",
                                        "imported": ".godot/imported/bank.svg-abc.ctex"}]
    stale = next(f for f in inspect_project(tmp_path)["findings"] if f["check"] == "stale_imports")
    assert stale["status"] == "fail" and "does not draw these files as they are now" in stale["message"]


# ── what a line of work keeps checking ───────────────────────────────────────
def test_requirements_inherit_add_and_only_leave_when_retired():
    first = requirements.from_mechanics(["traversal", "temporary_surface"], by="mem_ivo")
    assert requirements.active(first) == ["temporary_surface", "traversal"]

    # A thinner continuation that simply forgets the temporary surface changes nothing.
    thinner, change = requirements.effective(first, ["traversal", "camera"], by="mem_ivo")
    assert requirements.active(thinner) == ["camera", "temporary_surface", "traversal"]
    assert change["added"] == ["camera"] and change["kept_despite_omission"] == ["temporary_surface"]
    assert change["retired"] == []

    # Retiring is explicit, needs a reason, and is recorded with who and why.
    with pytest.raises(ValueError, match="say why"):
        requirements.effective(thinner, ["traversal"], retire=["temporary_surface"], by="mem_ivo")
    with pytest.raises(ValueError, match="cannot retire what this work does not require"):
        requirements.effective(thinner, ["traversal"], retire=["melee_combat"], reason="never had one", by="mem_ivo")
    retired, change = requirements.effective(thinner, ["traversal"], retire=["temporary_surface"],
                                             reason="the lantern route is permanent now; nothing switches", by="mem_ivo")
    assert requirements.active(retired) == ["camera", "traversal"] and change["retired"] == ["temporary_surface"]
    entry = retired["temporary_surface"]
    assert entry["status"] == "retired" and entry["retired_by"] == "mem_ivo" and "permanent" in entry["retire_reason"]
    assert entry["approval"] == "recorded"

    # Asking for it again brings it back.
    back, change = requirements.effective(retired, ["temporary_surface"], by="mem_ivo")
    assert "temporary_surface" in requirements.active(back) and change["added"] == ["temporary_surface"]


def test_a_retirement_that_changes_approved_work_waits_for_chris():
    first = requirements.from_mechanics(["traversal", "temporary_surface"])
    waiting, change = requirements.effective(first, ["traversal"], retire=["temporary_surface"],
                                             reason="the route no longer appears or disappears", needs_approval=True)
    assert change["retirement_needs_chris"] == ["temporary_surface"]
    # Until he answers, it is still checked.
    assert "temporary_surface" in requirements.active(waiting)
    assert waiting["temporary_surface"]["approval"] == "needs_chris"
    approved = requirements.approve_retirement(waiting, "temporary_surface", approved=True, by="human:chris")
    assert requirements.active(approved) == ["traversal"] and approved["temporary_surface"]["approval"] == "approved"
    refused = requirements.approve_retirement(waiting, "temporary_surface", approved=False, by="human:chris")
    assert "temporary_surface" in requirements.active(refused)
    assert refused["temporary_surface"]["approval"] == "refused" and refused["temporary_surface"]["status"] == "active"


def test_the_checklist_follows_the_requirements_not_the_latest_contract():
    """The live proof's thin continuation asked 6 questions instead of 10."""
    full = requirements.from_mechanics(["traversal", "gated_gap", "temporary_surface", "camera"])
    thin, _ = requirements.effective(full, ["traversal", "camera"])
    assert {q.id for q in looking.questions_for(requirements.active(thin))} >= {"route_reads_solid", "state_agrees"}
    assert len(looking.questions_for(requirements.active(thin))) == len(looking.questions_for(requirements.active(full)))
    retired, _ = requirements.effective(thin, ["traversal", "camera"], retire=["temporary_surface"],
                                        reason="the route is permanent in this pass")
    asked = {q.id for q in looking.questions_for(requirements.active(retired))}
    assert "state_agrees" not in asked, "the temporary surface's own question goes with it"
    assert "route_reads_solid" in asked, "but a question another live requirement also needs stays"


def test_declared_crafts_are_listed_but_not_built():
    from verdell.crafts.registry import DECLARED, craft, crafts, specialists
    assert "environment_gameplay_artist" in DECLARED
    assert craft("environment_gameplay_artist").built is False
    assert set(crafts()) == set(specialists()) | set(DECLARED)
    assert craft("godot_2d_gameplay_engineer").built is True
