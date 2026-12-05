"""Which kind of concept a piece needs: the keyword rule."""

from __future__ import annotations

from verdell.application.concept_production import (
    FALLBACK_SVG, GAMEPLAY, NATIVE_TEXT, VISUAL, ConceptCapability, need_of, select_capability,
)

GAME_ITEM = {"title": "The lantern hop", "kind": "study", "medium": "game", "purpose": "how the character carries weight",
             "experience": "see"}


def test_the_keyword_rule_answers_first():
    assert need_of(GAME_ITEM) == VISUAL
    assert need_of({**GAME_ITEM, "purpose": "the jump feel"}) == GAMEPLAY


def test_a_game_concept_that_only_needs_seeing_gets_a_picture_not_a_prototype():
    caps = [ConceptCapability(NATIVE_TEXT, "writing", "text", "native", "native", 1, True, "text"),
            ConceptCapability(FALLBACK_SVG, "visual", "svg", "svg", "low", 90, True, "svg")]
    assert select_capability(GAME_ITEM, caps).capability.id == FALLBACK_SVG
