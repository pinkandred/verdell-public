"""A pack member can work through an API route in Hermes (Grok here) and can be optional: it joins only where its
route can run, and it is held to its grant like any other member."""

from __future__ import annotations

from pathlib import Path

import pytest

from verdell.app import VerdellApp
from verdell.collective import Capability
from verdell.packs import apply_pack
from verdell.runtime.hermes_backend import HermesBackend

PACK = Path(__file__).resolve().parents[2] / "packs" / "example"


@pytest.fixture(autouse=True)
def programs(monkeypatch, tmp_path):
    for name in ("CLAUDE", "CODEX", "AGY"):
        monkeypatch.setenv(f"VERDELL_CLI_{name}", "/bin/true")


def _pack(tmp_path) -> Path:
    """The example pack, on a project folder inside the test's own folder."""
    folder = tmp_path / "pack"
    folder.mkdir()
    for path in PACK.rglob("*"):
        if path.is_file():
            target = folder / path.relative_to(PACK)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    workspace = tmp_path / "work"
    workspace.mkdir()
    project = folder / "project.json"
    project.write_text(project.read_text().replace('"~/verdell-example"', f'"{workspace}"'))
    return folder


def test_the_optional_grok_member_is_left_out_without_a_grok_sign_in(tmp_path, monkeypatch):
    monkeypatch.setattr(HermesBackend, "_grok_token", staticmethod(lambda: ""))
    app = VerdellApp(tmp_path / "verdell")
    result = apply_pack(app, _pack(tmp_path))
    assert result["members"] == ["Ada Park", "Milo", "Rowan Hale"]
    assert list(result["members_skipped"]) == ["Juno Reyes"]
    assert "xai-oauth" in result["members_skipped"]["Juno Reyes"]


def test_with_a_grok_sign_in_the_member_works_through_hermes_on_its_grant(tmp_path, monkeypatch):
    monkeypatch.setattr(HermesBackend, "_grok_token", staticmethod(lambda: "signed-in"))
    app = VerdellApp(tmp_path / "verdell")
    pack = _pack(tmp_path)
    result = apply_pack(app, pack)
    assert result["members"] == ["Ada Park", "Juno Reyes", "Milo", "Rowan Hale"] and result["members_skipped"] == {}
    # Applying again changes nothing.
    assert apply_pack(app, pack)["members"] == result["members"]

    member = app.members.by_name("Juno Reyes")
    route = app.route_resolver.resolve(member, result["project_id"], role="worker").route
    assert (route.provider, route.model, route.api_mode, route.account) == \
        ("xai-oauth", "grok-4.7", "codex_responses", "xai-oauth")

    # The grant is the tool list Hermes is given: what the member may do and nothing else.
    tools = set(app.backend.tools_for(member.tool_policy))
    assert {"read_file", "write_file", "patch", "terminal", "verdell_artifact_submit"} <= tools
    assert not tools & {"delegate_task", "web_search", "execute_code", "memory", "image_generate"}
    assert Capability.DELEGATE not in member.tool_policy.capabilities
    # The validator stays the read-only Claude member.
    assert app.settings.get(f"validator:{result['project_id']}") == app.members.by_name("Milo").id
