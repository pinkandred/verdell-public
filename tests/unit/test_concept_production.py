"""Concept Phase capability selection: real medium over placeholders, no live generation."""

from __future__ import annotations

from verdell.application.concept_production import (
    FALLBACK_SVG, GODOT_PROTOTYPE, NATIVE_TEXT, ConceptCapability,
    GAMEPLAY, VISUAL, WRITING, need_of, select_capability,
)

TEXT = ConceptCapability(NATIVE_TEXT, WRITING, "text", "native writing", "native", 1, True, "text")
SVG = ConceptCapability(FALLBACK_SVG, VISUAL, "svg", "SVG study", "low", 90, True, "svg")
CODEX = ConceptCapability(
    "runtime.image.openai-codex", VISUAL, "image", "Codex image generation", "high", 8, True,
    "image", supports_edit=True, backend="openai-codex")
FAL = ConceptCapability(
    "runtime.image.fal", VISUAL, "image", "FAL image generation", "high", 14, True, "image",
    supports_edit=False, backend="fal")
PROTO = ConceptCapability(
    GODOT_PROTOTYPE, GAMEPLAY, "prototype", "Godot prototype", "high", 30, True, "prototype",
    craft="godot_2d_gameplay_engineer")
DOWN_CODEX = ConceptCapability(
    "runtime.image.openai-codex", VISUAL, "image", "Codex image generation", "high", 8, False,
    "image", unavailable_reason="provider quota exhausted", supports_edit=True, backend="openai-codex")


def test_visual_prefers_real_image_over_svg():
    item = {"title": "Character", "medium": "visual", "kind": "character study", "purpose": "silhouette"}
    choice = select_capability(item, [TEXT, SVG, CODEX, FAL])
    assert choice.capability.id == CODEX.id
    assert choice.capability.form == "image"
    assert not choice.fidelity_drop


def test_visual_prefers_cheapest_real_image_backend():
    item = {"medium": "visual", "kind": "style frame"}
    choice = select_capability(item, [SVG, FAL, CODEX])
    assert choice.capability.backend == "openai-codex"


def test_writing_stays_native_text_even_when_images_exist():
    item = {"title": "Sample scene", "medium": "writing", "kind": "sample passage", "form": "text"}
    choice = select_capability(item, [TEXT, SVG, CODEX, PROTO])
    assert choice.capability.id == NATIVE_TEXT
    assert choice.capability.form == "text"
    assert not choice.fidelity_drop


def test_gameplay_interaction_selects_prototype():
    item = {
        "title": "Jump feel", "medium": "gameplay", "kind": "interaction proof",
        "experience": "play", "uncertainty": "whether the jump feels right",
        "purpose": "the feel of the jump",
    }
    assert need_of(item) == GAMEPLAY
    choice = select_capability(item, [TEXT, SVG, CODEX, PROTO])
    assert choice.capability.id == GODOT_PROTOTYPE
    assert not choice.fidelity_drop


def test_gameplay_visual_direction_does_not_force_a_prototype():
    item = {
        "title": "Biome key image", "medium": "visual", "kind": "environment concept",
        "experience": "see", "purpose": "whether the ravine reads as hostile",
    }
    choice = select_capability(item, [TEXT, SVG, CODEX, PROTO])
    assert choice.capability.form == "image"
    assert choice.capability.id != GODOT_PROTOTYPE


def test_unavailable_image_fallback_is_marked_not_equivalent():
    item = {"medium": "visual", "kind": "character study"}
    choice = select_capability(item, [TEXT, SVG, DOWN_CODEX])
    assert choice.capability.id == FALLBACK_SVG
    assert choice.fidelity_drop is True
    assert "not equivalent" in choice.note.lower()
    assert choice.preferred_id == DOWN_CODEX.id


def test_directed_reroll_prefers_reference_edit():
    class Prior:
        artifact_id = "art_prior"

    item = {"medium": "visual", "kind": "character study"}
    choice = select_capability(
        item, [TEXT, SVG, CODEX, FAL], selected=(Prior(),), reason="reroll")
    assert choice.capability.id == CODEX.id
    assert choice.edit is True
    assert choice.reference_ids == ("art_prior",)
