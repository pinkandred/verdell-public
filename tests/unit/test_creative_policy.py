"""Creative production policy without a runtime: what a job may ask, how routes see, how the editor is prepared."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.autonomy import policy_for
from verdell.godot import _enable_plugin


def test_production_budgets_grow_with_autonomy():
    assert policy_for("guided").production_jobs < policy_for("balanced").production_jobs < policy_for("high").production_jobs
    assert policy_for("custom", {"autoCreateSpecialists": False}).assign_specialists is False


def test_the_vision_role_never_borrows_a_default_route(tmp_path):
    app = VerdellApp(tmp_path / "v")
    route = app.routes.create(label="talker", provider="custom", model="talker", base_url_env="X_URL",
                              credential_env="X_KEY")
    app.routes.set_policy(scope="global", scope_id="", role="", account="custom", model="talker", route_id=route.id)
    assert app.route_resolver.resolve_role("", "vision") is None
    looker = app.routes.create(label="looker", provider="custom", model="looker", base_url_env="X_URL",
                               credential_env="X_KEY")
    app.routes.set_policy(scope="global", scope_id="", role="vision", account="custom", model="looker",
                          route_id=looker.id)
    assert app.product_settings.vision_models() == {"custom": ["looker"]}


def test_enabling_the_godot_mcp_addon_keeps_other_plugins(tmp_path):
    config = tmp_path / "project.godot"
    config.write_text('[application]\nconfig/name="X"\n\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/a/plugin.cfg")\n')
    _enable_plugin(config)
    text = config.read_text()
    assert 'PackedStringArray("res://addons/a/plugin.cfg", "res://addons/godot_mcp/plugin.cfg")' in text
    bare = tmp_path / "bare.godot"
    bare.write_text('[application]\nconfig/name="Y"\n')
    _enable_plugin(bare)
    assert 'enabled=PackedStringArray("res://addons/godot_mcp/plugin.cfg")' in bare.read_text()


def test_a_video_is_looked_at_as_frames_across_the_clip(tmp_path):
    import shutil
    import subprocess
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg is not installed")
    from verdell.vision import LookService, VIDEO_FRAMES
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=24",
                    str(clip)], check=True, timeout=60)
    app = VerdellApp(tmp_path / "v")
    frames = LookService(app)._frames(clip, "test clip")
    assert len(frames) == VIDEO_FRAMES and all(path.is_file() for path, _ in frames)
    assert frames[0][1].startswith("test clip, frame 1 of 6 at 0.08s")
