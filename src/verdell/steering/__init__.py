"""Steering: how Verdell decides when, where, how much and what to pay attention to.

Strong models think and create. A fast decision layer (behind :class:`FastDecisionEngine`) answers bounded questions.
Deterministic code owns truth, permissions, safety and every mutation. Nothing in this package imports a particular
decision provider.
"""

from .engine import DEFER, NO, YES, FastDecisionEngine, NullDecisions, Verdict

__all__ = ["DEFER", "FastDecisionEngine", "NO", "NullDecisions", "Verdict", "YES"]
