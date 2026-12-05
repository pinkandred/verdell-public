"""Retrieval with or without Needle: long Canon comes back in whole sections, and a member's index holds only its own
text."""

from __future__ import annotations

import pytest

from verdell import context
from verdell.app import VerdellApp
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.context import CANON_BUDGET_TOKENS, SECTION_CHARS, ContextScope, ScopeViolation
from verdell.projects import AestheticDirection

FILLER = "The marsh keeps its own hours and nothing in it is ever quite still. "


@pytest.fixture(params=["needle", "built-in"])
def app(request, tmp_path, monkeypatch):
    """Every test runs with Needle when it is installed, and always with the built-in matcher (Needle absent)."""
    if request.param == "needle":
        pytest.importorskip("needle")
    else:
        monkeypatch.setattr(context, "Needle", None)
    return VerdellApp(tmp_path / "verdell")


def _member(app, name, private):
    route = app.routes.upsert_labeled(label=f"r-{name}", provider="claude-cli", model="m", api_mode="cli",
                                      account="claude-cli")
    return app.members.create(name=name, role="maker", default_route_id=route.id,
                              identity={IdentityKind.PHILOSOPHY: private},
                              tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))


def _project(app):
    return app.projects.create(title="Marsh", brief="a quiet fantasy marsh", direction=AestheticDirection("d", (), ()))


def _paragraphs(topic: str, count: int) -> str:
    return "\n\n".join(f"{topic} note {n}. " + FILLER * 6 for n in range(count))


FACT = ("The causeway toll is paid in heron feathers, counted twice by the ferryman, and a short count wakes the "
        "bridge monster.")


def test_a_long_canon_entry_is_retrievable_in_full_slices(app):
    project = _project(app)
    # Far past the old 3,000-character cap, and far past what one prompt carries: the fact sits near the end.
    content = _paragraphs("Weather", 15) + "\n\n" + FACT + "\n\n" + _paragraphs("Moss", 2)
    app.canon.add(project_id=project.id, title="The crossing", content=content, category="World & Lore")
    app.canon.add(project_id=project.id, title="Lanterns", content=_paragraphs("Lantern", 16), category="Visual")
    app.canon.add(project_id=project.id, title="Foxes", content=_paragraphs("Fox", 16), category="Characters")
    assert content.index(FACT) > 3000 and len(content) <= 8000

    text = app.context.canon_text(project.id, "what is the causeway toll and who counts the heron feathers")
    assert FACT in text and "The crossing (part " in text
    assert len(text) // 4 <= CANON_BUDGET_TOKENS + 200  # the slice, not the whole Canon
    assert "[Characters] Foxes" in text  # what did not fit is named, so it can be read

    # Every section given is a whole section: exactly as it was written into the index, never cut.
    source = app.context._source
    scope = ContextScope("project", project.id)
    sections = source._records(scope)
    assert all(len(s.text) <= SECTION_CHARS for s in sections)
    given = [s for s in sections if f"{s.heading}: {s.text}" in text]
    assert any(FACT in s.text for s in given) and len(given) == text.count("(part ")


def test_canon_that_fits_is_given_whole_and_only_accepted_canon(app):
    project = _project(app)
    app.canon.add(project_id=project.id, title="Palette", content=FILLER * 60 + " Dusk only.", category="Visual")
    app.canon.add(project_id=project.id, title="Maybe", content="A talking kettle.", status="proposed")
    text = app.context.canon_text(project.id, "anything")
    assert text.endswith("Dusk only.") and len(text) > 3000 and "kettle" not in text


def test_a_retired_entry_leaves_the_index(app):
    project = _project(app)
    entry = app.canon.add(project_id=project.id, title="Ferry", content="The ferry runs at dusk.")
    scope = ContextScope("project", project.id)
    assert "ferry runs at dusk" in app.context._source.search(scope, "when does the ferry run", 400).text
    app.canon.retire(entry.id)
    assert app.context._source.search(scope, "when does the ferry run", 400).text == ""
    assert list(app.context._source.corpus(scope).glob("*.md")) == []


def test_one_members_query_cannot_return_another_members_memory(app):
    mara = _member(app, "Mara", "Mara remembers the quillwort password is heronfall.")
    ivo = _member(app, "Ivo", "Ivo remembers the anvil password is cinderglass.")
    source = app.context._source
    hers, his = ContextScope("member", mara.id), ContextScope("member", ivo.id)
    # Both indexes exist and each answers its owner.
    assert "heronfall" in source.search(hers, "password", 400, requester=mara.id).text
    assert "cinderglass" in source.search(his, "password", 400, requester=ivo.id).text
    # Asking for the other member's words in your own index finds nothing of theirs: it is not in there.
    asked = source.search(hers, "anvil password cinderglass Ivo remembers", 4000, requester=mara.id)
    assert "cinderglass" not in asked.text and "anvil" not in asked.text
    assert source.corpus(hers) != source.corpus(his)
    assert not any("cinderglass" in p.read_text() for p in source.corpus(hers).rglob("*"))
    # And the other index cannot be opened by asking for it.
    with pytest.raises(ScopeViolation):
        source.search(his, "password", 400, requester=mara.id)
    with pytest.raises(ScopeViolation):
        source.search(his, "password", 400)


def test_a_members_prompt_carries_its_own_identity_and_nobody_elses(app):
    mara = _member(app, "Mara", "Mara remembers heronfall.")
    _member(app, "Ivo", "Ivo remembers cinderglass.")
    identity = app.context.member_identity(mara.id)
    assert "heronfall" in identity and "cinderglass" not in identity


def test_without_needle_verdell_says_so_once_and_carries_on(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(context, "Needle", None)
    monkeypatch.setattr(context, "_told_no_needle", False)
    with caplog.at_level("INFO", logger="verdell.context"):
        first, second = VerdellApp(tmp_path / "a"), VerdellApp(tmp_path / "b")
    said = [r.getMessage() for r in caplog.records if "Needle" in r.getMessage()]
    assert said == ["Needle is not installed; context retrieval uses Verdell's built-in keyword matching"]
    project = _project(first)
    first.canon.add(project_id=project.id, title="Ferry", content="The ferry runs at dusk.")
    assert "ferry runs at dusk" in first.context.canon_text(project.id, "when does the ferry run")
    assert second.context.canon_text(_project(second).id, "anything") == ""
