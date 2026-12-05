"""Each studio craft's checks fail on a planted fault, and its tool is granted by backing alone."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from verdell.access import effective_policy
from verdell.app import VerdellApp
from verdell.collective import Capability
from verdell.crafts import registry
from verdell.crafts.animation.checks import clip_checks
from verdell.crafts.asset_3d.checks import asset_checks
from verdell.crafts.concept_art.checks import prompt_checks
from verdell.crafts.unreal_level.checks import level_checks, licensing_guard
from verdell.grading.roster import apply_roster
from verdell.projects import AestheticDirection

NOGEN = ["NoGenKit"]
#: A roster whose members are backed by the studio crafts (the example pack's members carry none).
ROSTER = {
    "verdell": {"program": "claude", "model": "claude-opus-5-5", "roles": ["planning", "reviewer"]},
    "members": [
        {"name": name, "craft": craft, "role": role, "route": {"program": "claude", "model": "claude-sonnet-5-5"},
         "capabilities": ["artifact.read", "artifact.submit", "workspace.read", "workspace.write"],
         "identity": {"philosophy": "p", "directives": "d"}}
        for name, craft, role in (("Lena Ford", "unreal_level_builder", "level builder"),
                                  ("Iris Vale", "concept_artist", "concept artist"),
                                  ("Noor Haddad", "mocap_animator", "animator"),
                                  ("Hollis Wren", "asset_3d_preparer", "3D asset preparer"))
    ] + [{"name": "Milo", "role": "validator", "route": {"program": "claude", "model": "claude-sonnet-5-5"},
          "capabilities": ["artifact.read", "workspace.read"], "validator": True,
          "identity": {"philosophy": "p", "directives": "d"}}],
}


def failed(results):
    return [r["check"] for r in results if not r["ok"]]


def level():
    stone = {"name": "stone-1", "location": [0, 0, 0], "height_cm": 120, "tags": ["stone"], "assets": ["/Game/Forest/SM_Stone"],
             "grounded": True, "ground_gap_cm": 0.0}
    crate = {**stone, "name": "crate-1", "tags": [], "height_cm": 80, "assets": ["/Game/Kit/SM_Crate"]}
    return {"actors": [stone, crate], "cameras": ["Gate", "Overhead"],
            "route": [{"from": "waypoint 1", "to": "waypoint 2", "ok": True}],
            "frame_share": [{"point": 1, "actor": "stone-1", "share": 0.04}],
            "shot_visible": {"Gate": ["stone-1", "crate-1"]}}


def judge(snapshot):
    return failed(level_checks(snapshot, table={"stone": 120, "crate-1": 80}, cameras=["Gate", "Overhead"]))


def test_a_sound_level_passes_every_check():
    assert judge(level()) == [] and licensing_guard(level(), "Gate", NOGEN)["ok"]


def test_each_level_check_fails_on_its_planted_fault():
    floating = level()
    floating["actors"][1]["ground_gap_cm"] = 40.0
    assert judge(floating) == ["no floating objects"]
    hanging = level()
    hanging["actors"][1].update(ground_gap_cm=300.0, tags=["floats"])
    assert judge(hanging) == []  # a lantern that hangs by canon
    blocked = level()
    blocked["route"] = [{"from": "waypoint 1", "to": "waypoint 2", "ok": False, "at": [1, 2, 3], "by": "oak"}]
    assert judge(blocked) == ["route walkable"]
    canopy = level()
    canopy["frame_share"] = [{"point": 3, "actor": "canopy", "share": 0.55}]
    assert judge(canopy) == ["nothing blocks the gameplay camera"]
    huge = level()
    huge["actors"][0]["height_cm"] = 360
    assert judge(huge) == ["scale matches the table"]
    unsaved = level()
    unsaved["cameras"] = ["Gate"]
    assert judge(unsaved) == ["every fixed camera is saved"]


def test_a_barred_asset_in_view_keeps_the_shot_from_any_generator():
    snapshot = level()
    snapshot["actors"][1].update(name="fern", assets=["/Game/NoGenKit/Plants/SM_Fern"])
    snapshot["shot_visible"]["Gate"] = ["fern"]
    result = licensing_guard(snapshot, "Gate", NOGEN)
    assert not result["ok"] and "fern" in result["found"]
    assert not licensing_guard(snapshot, "Nowhere", NOGEN)["ok"]  # unknown is not clean


def image(path: Path, grey: np.ndarray):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "256x256", "-i", "-",
                    "-frames:v", "1", str(path)], input=grey.tobytes(), check=True)


def test_asset_checks_fail_on_a_scene_background_a_barred_source_and_no_grade(tmp_path):
    clean = np.full((256, 256), 255, np.uint8)
    clean[60:200, 90:170] = 40
    image(tmp_path / "ok.png", clean)
    image(tmp_path / "scene.png", np.full((256, 256), 90, np.uint8))
    assert failed(asset_checks(image=tmp_path / "ok.png", concept_grade="A", nogen_paths=NOGEN)) == []
    assert len(failed(asset_checks(image=tmp_path / "scene.png", sources=["/Game/NoGenKit/x"], concept_grade="B",
                                   nogen_paths=NOGEN))) == 3


def clip(path: Path, boxes, shift=0):
    frames = []
    for n, (top, left) in enumerate(boxes):
        frame = np.full((272, 480), 200, np.uint8)
        frame[top:240, left:left + 40] = 60
        if shift and n > 10:
            frame[:34, :60] = 120
        frames.append(frame)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "480x272", "-r", "24",
                    "-i", "-", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path)],
                   input=np.stack(frames).tobytes(), check=True)


def test_clip_checks_fail_on_a_slide_a_cut_blade_and_a_moving_camera(tmp_path):
    clip(tmp_path / "still.mp4", [(60, 200)] * 24)
    assert failed(clip_checks(tmp_path / "still.mp4")) == []
    clip(tmp_path / "slide.mp4", [(60, 200 + min(60, n * 6)) for n in range(24)])
    assert "feet do not slide" in failed(clip_checks(tmp_path / "slide.mp4"))
    clip(tmp_path / "cut.mp4", [(60, 200)] * 10 + [(0, 200)] * 4 + [(60, 200)] * 10)
    assert failed(clip_checks(tmp_path / "cut.mp4")) == ["whole figure and blade in frame"]
    clip(tmp_path / "pan.mp4", [(60, 200)] * 24, shift=1)
    assert "locked camera" in failed(clip_checks(tmp_path / "pan.mp4"))


def test_prompt_checks_fail_on_a_thin_character_a_borrowed_look_and_a_barred_source():
    character = {"Wren": ("red scarf", "grey coat", "brass compass")}
    good = ("Wren, red scarf, grey coat, brass compass, A-pose, plain white background. Stone circles, NOT Stonehenge.")
    assert failed(prompt_checks(good, kind="character", characters=character)) == []
    bad = "Wren in a Tim Burton forest"
    assert len(failed(prompt_checks(bad, kind="character", sources=["shot_NoGenKit.png"], nogen_paths=NOGEN,
                                    characters=character))) == 4


@pytest.fixture()
def studio(tmp_path, monkeypatch):
    for name in ("CLAUDE", "CODEX", "AGY"):
        monkeypatch.setenv(f"VERDELL_CLI_{name}", "/bin/true")
    app = VerdellApp(tmp_path / "verdell")
    project = app.projects.create(title="Harbor", brief="b", direction=AestheticDirection("d", (), ()))
    roster = tmp_path / "members.json"
    roster.write_text(json.dumps(ROSTER))
    return app, project, apply_roster(app, project.id, roster)


def test_the_four_crafts_back_their_members_and_grant_one_tool(studio):
    app, project, members = studio
    backed = {name: getattr(app.crafts.backing(mid, project.id), "id", None) for name, mid in members.items()}
    assert backed == {"Lena Ford": "unreal_level_builder", "Iris Vale": "concept_artist",
                      "Noor Haddad": "mocap_animator", "Hollis Wren": "asset_3d_preparer", "Milo": None}
    assert all(registry.craft(c).handbook() and registry.craft(c).working_card for c in backed.values() if c)
    for name, member_id in members.items():
        policy = app.work._policy(app.members.get(member_id), app.work.autonomy(project.id), project.id,
                                  background=True)
        assert policy.allows(Capability.STUDIO_CRAFT) == bool(backed[name])
        assert not policy.allows(Capability.GAMEPLAY_CRAFT)  # the Godot crafts are parked for this project
    assert not effective_policy(None, app.work.autonomy(project.id), background=True).allows(Capability.STUDIO_CRAFT)


def test_checks_run_through_the_tool_are_kept_for_the_reviewer(studio, tmp_path):
    app, project, members = studio
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "outside.png").write_bytes(b"x")
    binding = SimpleNamespace(member_id=members["Iris Vale"], project_id=project.id, execution_id="exe_1",
                              workspace=work)
    out = app.studio_crafts.handle(binding, {"action": "prompt_check", "prompt": "a forest in the style of Tim Burton"})
    assert out["passed"] is False and "asks for tim burton" in app.studio_crafts.report("exe_1")
    with pytest.raises(PermissionError):
        app.studio_crafts.handle(binding, {"action": "asset_check", "path": str(tmp_path / "outside.png")})
    assert app.studio_crafts.caveats(members["Iris Vale"], project.id) == ()
    with pytest.raises(PermissionError, match="licensing guard"):
        app.studio_crafts.handle(binding, {"action": "paintover_gate", "cameras": ["Gate"]})
