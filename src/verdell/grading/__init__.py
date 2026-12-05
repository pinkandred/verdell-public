"""How Verdell grades: the grade itself, and what a grade does to the work.

The method is :data:`METHOD` (``method.md``, Part A of the grading handbook). A project's taste and starter
lessons come from its pack (:mod:`verdell.grading.pack`). A grade is Verdell policy, never a member's: it is
recorded through :class:`verdell.review.ReviewService` with a ``system`` author.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from ..review import Decision

METHOD = (Path(__file__).with_name("method.md")).read_text(encoding="utf-8")

LETTERS = ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "D", "F")
MAX_FIXES = 5
#: Approved as a step (the handbook's A- and above); D and F are the wrong direction and are rejected.
_APPROVED, _REJECTED = ("A+", "A", "A-"), ("D", "F")

ANSWER_SHAPE = """Answer with one JSON object and nothing else:
{"letter": "A+|A|A-|B+|B|B-|C+|C|D|F",
 "why": "one line: what the work gets right that earns the letter",
 "holds_back": ["each a specific failure you can point at: a frame, a position, a line, a file"],
 "fixes": [{"fix": "what to change", "dont": "the mistake not to repeat", "because": "why it is a mistake", "evidence": "what you will look at to call it fixed"}],
 "lifts_most": "which fix moves the letter",
 "parts": [{"part": "name", "letter": "..."}],
 "unverified": ["what the evidence did not let you check"],
 "worked": "if approved: the method that worked, in one or two sentences, else empty"}
At most 5 fixes, the most important first. "parts" may be empty when the work is one thing."""


class NotAGrade(ValueError):
    """The answer lacks one of the four parts a grade must have."""


@dataclass(frozen=True, slots=True)
class Grade:
    letter: str
    why: str
    holds_back: tuple[str, ...]
    fixes: tuple[dict, ...]
    lifts_most: str = ""
    parts: tuple[dict, ...] = ()
    unverified: tuple[str, ...] = ()
    worked: str = ""

    @property
    def decision(self) -> Decision:
        if self.letter in _APPROVED:
            return Decision.APPROVE
        return Decision.REJECT if self.letter in _REJECTED else Decision.REVISE

    def as_dict(self) -> dict:
        return asdict(self)

    def render(self) -> str:
        lines = [f"Grade: {self.letter}", f"Why: {self.why}"]
        if self.holds_back:
            lines += ["What holds it back:"] + [f"- {h}" for h in self.holds_back]
        if self.fixes:
            lines += ["Fixes, most important first:"] + [
                f"{n}. {f['fix']} (fixed when: {f['evidence']})" for n, f in enumerate(self.fixes, 1)]
        if self.lifts_most:
            lines.append(f"Moves the letter: {self.lifts_most}")
        if self.unverified:
            lines += ["Could not verify:"] + [f"- {u}" for u in self.unverified]
        return "\n".join(lines)


def _words(values) -> tuple[str, ...]:
    return tuple(" ".join(str(v).split()) for v in values or [] if str(v).strip())


def parse_grade(text: str) -> Grade:
    """The grade in a reviewer's answer. An incomplete one is refused, never filled in."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        raise NotAGrade("the answer is not a JSON object") from None
    letter = str(data.get("letter") or "").strip().upper().replace("−", "-")
    why = " ".join(str(data.get("why") or "").split())
    if letter not in LETTERS:
        raise NotAGrade(f"no letter grade ({letter or 'missing'})")
    if not why:
        raise NotAGrade("no line saying why")
    holds = _words(data.get("holds_back"))
    fixes = tuple({"fix": " ".join(str(f.get("fix") or "").split()),
                   "dont": " ".join(str(f.get("dont") or "").split()),
                   "because": " ".join(str(f.get("because") or "").split()),
                   "evidence": " ".join(str(f.get("evidence") or "").split())}
                  for f in data.get("fixes") or [] if isinstance(f, dict) and str(f.get("fix") or "").strip())[:MAX_FIXES]
    if letter != "A+" and not holds:
        raise NotAGrade("nothing says what holds it back")
    if letter not in _APPROVED and (not fixes or any(not f["evidence"] for f in fixes)):
        raise NotAGrade("a grade that sends work back names its fixes and what will show each one done")
    return Grade(letter=letter, why=why, holds_back=holds, fixes=fixes,
                 lifts_most=" ".join(str(data.get("lifts_most") or "").split()),
                 parts=tuple(p for p in data.get("parts") or [] if isinstance(p, dict)),
                 unverified=_words(data.get("unverified")), worked=" ".join(str(data.get("worked") or "").split()))
