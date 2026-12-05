"""The daily spending limit on work. Ported from the Jev tests that were the only ones exercising it."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest

from verdell.app import VerdellApp
from verdell.executions import WorkKind


@pytest.fixture()
def app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


def spend(app, dollars):
    record = app.executions.create(project_id="", member_id="verdell", objective_id="", handoff_id="", tool_policy={},
                                   workspace=str(app.data_dir / "ws"), kind=WorkKind.TASK.value, title="t")
    seq = app.executions.open_segment(record.id, {})
    app.executions.set_segment_usage(record.id, seq, {"estimated_cost_usd": dollars})


def limit(app, dollars):
    return replace(app.work.autonomy(""), daily_spend_limit=dollars)


def test_known_priced_spend_counts_against_the_daily_cap(app):
    spend(app, 0.5)
    assert app.executions.spend_since(0) == pytest.approx(0.5)
    assert app.work._spend_ok(limit(app, 0.4)) is False
    assert app.work._spend_ok(limit(app, 5.0)) is True


def test_no_limit_set_never_blocks(app):
    spend(app, 100.0)
    assert app.work._spend_ok(limit(app, 0)) is True


def test_the_operators_one_day_override_lifts_the_cap_for_today_only(app):
    spend(app, 2.0)
    app.settings.put("budget:override", {"day": "2000-01-01"})
    assert app.work._spend_ok(limit(app, 1.0)) is False
    app.settings.put("budget:override", {"day": datetime.now().date().isoformat()})
    assert app.work._spend_ok(limit(app, 1.0)) is True
