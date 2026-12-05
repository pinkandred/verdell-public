"""The fast decisions around Practice Memory: is this worth considering, and does this practice fit this task.

These are control decisions, never authorship: a practice's words are written by a capable model and applied by
code. The controller is an interface so a fast local decision model (none today) can take over
a decision once calibration shows it beats the rule. In this build the deterministic rules below decide; A decision provider answers
the same questions in the shadow (see :class:`verdell.brain.practice.PracticeService`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Words that say a piece of work taught something: a method, a fix after failing, a better way.
_LESSON = re.compile(
    r"\b(?:approach|technique|method|instead|the trick|turned out|works better|worked better|finally worked|"
    r"root cause|because it|the fix was|what worked|what failed|didn'?t work|stopped working|the key (?:was|is)|"
    r"do not|don'?t|avoid|rather than|continuous|pipeline|recipe|workflow|pattern|consistently)\b", re.I)
_STOP = frozenset("""a an the and or but if then than so to of in on at by for with from into onto about as is are was
were be been being it its this that these those there here we you i he she they them our your my me do does did done
make made makes making get got can could would should will just also very more most less some any each every all no
not only same other such what which who whom how when where why please thanks let lets want need like one two three
change changes changed fix fixed add added use using used new now""".split())


def terms(text: str) -> set[str]:
    """Salient words of a text, lightly normalised (plural and -ing endings dropped) so "sheets" meets "sheet"."""
    out = set()
    for word in re.findall(r"[a-z0-9][a-z0-9'-]{1,}", (text or "").lower()):
        word = word.strip("'-")
        if len(word) < 3 or word in _STOP:
            continue
        for suffix in ("ing", "es", "s"):
            if len(word) > 4 + len(suffix) - 1 and word.endswith(suffix):
                word = word[: -len(suffix)]
                break
        out.add(word)
    return out


@dataclass(frozen=True, slots=True)
class Fit:
    score: float
    why: str


class PracticeController:
    """The deterministic rules. A subclass may consult a fast decision model; code keeps authority."""

    #: What makes finished work a candidate: a repaired failure, an accepted experiment, a lesson in the words,
    #: Chris's own statement. A small change that simply passed ("changed the button text, tests pass") is not.
    def worth(self, event: dict) -> tuple[bool, str]:
        score, why = self.assess(event)
        return score >= 2, why

    #: Scores the rule is sure about either way; between them (1 or 2) a fast decision may settle it when live.
    CLEAR_NO, CLEAR_YES = 0, 3

    def assess(self, event: dict) -> tuple[int, str]:
        """The rule's evidence score (2 or more is worth a synthesis) and the words for why."""
        source = event.get("source", "")
        if source in ("user_statement", "explicit"):
            return 99, "Chris said this worked"
        text = " ".join(str(event.get(k) or "") for k in ("task", "outcome", "detail"))
        score, why = 0, []
        if event.get("repairs"):
            score += 2
            why.append("it failed first and a repair made it work")
        if event.get("failed_before"):
            score += 2
            why.append("an earlier approach failed")
        if source in ("keep", "acceptance"):
            score += 1
            why.append("Chris kept or accepted the result")
        if _LESSON.search(text):
            score += 2
            why.append("the work names a method or a lesson")
        if int(event.get("lines_changed") or 0) >= 40 or int(event.get("files_changed") or 0) >= 3:
            score += 1
            why.append("a substantial change")
        if event.get("production"):
            score += 1
            why.append("a production method (prompt, operation, workflow)")
        return score, "; ".join(why) or "a small change that simply passed"

    def fit(self, task_terms: set[str], task_text: str, practice) -> Fit:
        """How well a current practice fits a task: a trigger phrase the practice names is strong; overlap with
        what the practice is about is weak and needs several words."""
        lowered = " " + " ".join(re.findall(r"[a-z0-9]+", task_text.lower())) + " "
        full, partial = [], []
        for trigger in practice.triggers:
            words = terms(trigger)
            shared = words & task_terms
            if (words and words <= task_terms) or (trigger and f" {trigger.lower()} " in lowered):
                full.append(trigger)
            elif len(shared) >= 2 and 3 * len(shared) >= 2 * len(words):
                # Most of a longer trigger ("users table migration" in "orders table migration") counts for half: alone
                # it would also fit any table's migration, so it needs support from what the practice is about.
                partial.append(trigger)
        about = terms(" ".join([practice.title, practice.body.get("situation", ""), practice.body.get("applies_when", "")]))
        overlap = sorted(task_terms & about)
        score = 3.0 * len(full) + 1.5 * len(partial) + 0.5 * min(len(overlap), 6)
        if full or (partial and score >= 3.0):
            return Fit(score, "matches " + ", ".join(f"“{h}”" for h in (full + partial)[:3]))
        if len(overlap) >= 3:
            return Fit(score, "about " + ", ".join(overlap[:4]))
        return Fit(0.0, "")
