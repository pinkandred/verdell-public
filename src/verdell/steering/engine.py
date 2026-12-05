"""The fast decision layer as product code sees it: named, bounded judgments answered ``yes``, ``no`` or ``defer``.

Callers keep a deterministic rule for every judgment. They act on a verdict only when it is ``acting`` (the provider
is trusted to decide this judgment now) and the answer is not ``defer``; otherwise the rule answers. A provider that is
off, slow, failing or unsure is indistinguishable from ``defer``, so a failure can never become a pass.

A provider is anything with :meth:`FastDecisionEngine.judge` and :meth:`FastDecisionEngine.label`. There is
none today (:class:`NullDecisions`); a local model can be added without touching the callers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

YES, NO, DEFER = "yes", "no", "defer"


@dataclass(frozen=True)
class Verdict:
    name: str
    #: question key -> yes / no / defer, as the provider read it. Present in shadow too, for the record only.
    answers: Mapping[str, str] = field(default_factory=dict)
    #: The caller may act on these answers (the judgment is live and the provider answered).
    acting: bool = False
    #: ``provider`` (answered), ``shadow`` (asked for the record), ``off`` (not asked), ``failed``.
    source: str = "off"
    #: Opaque reference for later labels (what actually happened). Never shown to anyone.
    ref: str = ""

    def says(self, key: str) -> str:
        """The answer the caller may act on: ``defer`` unless acting."""
        return self.answers.get(key, DEFER) if self.acting else DEFER


class FastDecisionEngine(Protocol):
    def judge(self, name: str, state: Any, *, origin: str, project_id: str = "", subject: str = "",
              authority: dict | None = None, questions: dict[str, str] | None = None) -> Verdict: ...

    def label(self, verdict: Verdict, key: str, value: bool, source: str) -> None: ...

    def record(self, verdict: Verdict, key: str, *, acted: Any, acted_by: str, authority: Any = None) -> None: ...


class NullDecisions:
    """No provider: every judgment defers, so every caller's rule answers."""

    def judge(self, name: str, state: Any, **_: Any) -> Verdict:
        return Verdict(name)

    def label(self, verdict: Verdict, key: str, value: bool, source: str) -> None:
        return None

    def record(self, verdict: Verdict, key: str, **_: Any) -> None:
        return None


def safely(engine: FastDecisionEngine | None, name: str, state: Any, **kwargs: Any) -> Verdict:
    """Ask, and turn anything that goes wrong into a deferring verdict."""
    if engine is None:
        return Verdict(name)
    try:
        verdict = engine.judge(name, state, **kwargs)
        return verdict if isinstance(verdict, Verdict) else Verdict(name, source="failed")
    except Exception:
        return Verdict(name, source="failed")
