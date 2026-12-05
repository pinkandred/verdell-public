"""The practice gate and matcher, on triggers of the kind a model writes for a schema-migration practice."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from verdell.brain.practice_control import PracticeController, terms

MIGRATION = SimpleNamespace(
    title="Write schema migrations as one reversible change",
    triggers=("schema migration", "reversible migration", "users table migration", "round trip", "column backfill"),
    body={"situation": "Schema migrations on the users table whose up and down steps must match.",
          "applies_when": "Use for schema migrations, column backfills, or any users table migration where the down "
                          "step must undo the up step exactly."})


@pytest.mark.parametrize("task,fits", [
    ("Write a schema migration that adds a phone column to users", True),
    ("write the users table migration for phone numbers", True),
    ("the column backfill is slow", True),
    ("make a products table migration", False),
    ("Change the settings icon tooltip", False),
    ("fix the HUD label font size", False),
])
def test_a_practice_fits_the_tasks_it_is_for_and_no_others(task, fits):
    assert (PracticeController().fit(terms(task), task, MIGRATION).score > 0) is fits


@pytest.mark.parametrize("event,worth", [
    ({"source": "proof", "task": "change the button text", "lines_changed": 2}, False),
    ({"source": "proof", "task": "round prices", "repairs": 1}, True),
    ({"source": "keep", "task": "try a new jump", "detail": "rather than instant velocity we accelerate"}, True),
    ({"source": "acceptance", "task": "email column migration", "production": {"prompt": "…"}}, True),
    ({"source": "acceptance", "task": "a portrait"}, False),
    ({"source": "user_statement", "task": "that worked"}, True),
])
def test_the_gate_lets_lessons_through_and_keeps_noise_out(event, worth):
    assert PracticeController().worth(event)[0] is worth
