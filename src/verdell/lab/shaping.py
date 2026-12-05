"""How much ceremony a LAB message needs: think, act now, or propose first.

A fast deterministic read, so the answer is instant and free. It only chooses the first step; Chris can always say
"just do it" or "think first", and a proposal the planner finds trivial runs straight away.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

THINK, ACT, PROPOSE, TRY, SHOW = "think", "act", "propose", "try", "show"
MODES = (THINK, ACT, PROPOSE, TRY, SHOW)

_ASK = re.compile(r"^(?:ok(?:ay)?,?\s+|so,?\s+|hey,?\s+|verdell,?\s+)*(?:(?:can|could|would|will) you\s+(?:please\s+)?|"
                  r"please\s+|let'?s\s+|go ahead and\s+|i (?:want|need) you to\s+|i'?d like you to\s+)", re.I)
_QUESTION = re.compile(
    r"^(?:why|how|what|where|when|which|who|whose|is|are|was|were|does|do|did|has|have|had|should|shall|"
    r"explain|investigate|inspect|examine|critique|look (?:at|over|through)|look into|find out|figure out|tell me|"
    r"walk me through|help me understand|review|audit|"
    r"compare|summari[sz]e|research|think about|diagnose|analy[sz]e|assess|evaluate|check whether|check if|"
    r"is there|are there|any idea|thoughts on|what'?s|show me (?:how|why|where|what|which|when))\b", re.I)
_SMALL = re.compile(
    r"^(?:fix|rename|change|update|bump|remove|delete|drop|replace|move|tweak|adjust|correct|format|reword|"
    r"revert|undo|set|swap|increase|decrease|raise|lower|tighten|loosen|shorten|lengthen|add a|add an|add the|add one|comment out|"
    r"uncomment|capitali[sz]e|lowercase|sort|typo)\b", re.I)
_BIG = re.compile(
    r"\b(?:implement|build|create|design|redesign|refactor|rewrite|migrate|architect|introduce|integrate|port|"
    r"overhaul|restructure|new feature|end[- ]to[- ]end|across|every|all of|whole|entire|system|pipeline|"
    r"subsystem|framework|from scratch)\b", re.I)
#: "prove it", "show me it working", "let me see the new header": evidence, not an explanation.
_SHOW = re.compile(r"^(?:(?:ok(?:ay)?|so|now|great|nice),?\s+)*(?:show me(?!\s+(?:how|why|where|what|which|when)\b)|prove (?:it|that|this|to me)\b|"
                   r"let me see\b|can i see\b|demo(?:nstrate)?\b|screenshot\b|does (?:it|this|that) (?:actually |really )?work\b)",
                   re.I)
#: "try making the header sticky", "what if we cached this": an experiment, kept only if it is good.
_TRY = re.compile(r"^(?:(?:ok(?:ay)?|so|maybe|hmm),?\s+)*(?:try(?!\s+(?:again|to|and)\b)\s+\w|try it\b|experiment with\b|"
                  r"what if (?:we|you|i)\b|what would (?:it|this) look like\b|prototype\b|spike\b|see what happens if\b)",
                  re.I)
#: "… don't change anything": Chris said it is only to be looked at.
_HANDS_OFF = re.compile(r"\b(?:don'?t|do not|without|no need to) (?:change|changing|touch|touching|modify|modifying|"
                        r"edit|editing|fix|fixing) (?:any|anything|a thing|the (?:code|files?|project))\b", re.I)
_JUST = re.compile(r"\b(?:just do it|just (?:fix|change|do)|no need to plan|don'?t plan|quick(?:ly)?)\b", re.I)


#: "have Haiku make those changes", "get Claude and Codex to fix it": a request handed to someone named.
_HANDED = re.compile(r"^(?:ok(?:ay)?,?\s+|so,?\s+|now,?\s+)*(?:have|get|let)\s+(?:the\s+)?(?-i:[A-Z][\w-]*)"
                     r"(?:\s+(?-i:[A-Z][\w-]*))?(?:\s+(?:and|&)\s+(?:the\s+)?(?-i:[A-Z][\w-]*))?\s+(?:to\s+)?", re.I)


@dataclass(frozen=True, slots=True)
class Shape:
    mode: str
    reason: str


def shape(text: str) -> Shape:
    raw = " ".join((text or "").split())
    if not raw:
        return Shape(THINK, "empty")
    request = _HANDED.sub("", _ASK.sub("", raw, count=1), count=1)
    if re.match(r"^try again\b", request, re.I):
        return Shape(ACT, "doing it again, checkpointed and proven")
    request = re.sub(r"^try to\s+", "", request, count=1, flags=re.I)  # "try to fix X" is "fix X"
    asked_politely = request != raw
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
    if _SHOW.match(raw):
        return Shape(SHOW, "you want to see it working: Verdell runs it and brings back evidence")
    if _TRY.match(request):
        return Shape(TRY, "an experiment: done in an isolated copy, kept only if you like it")
    if _HANDS_OFF.search(raw):
        return Shape(THINK, "you asked for a look only: nothing will change")
    if _JUST.search(raw):
        return Shape(ACT, "you asked for it to be done directly")
    # A request phrased as a question ("can you rename X?") is still a request.
    if not asked_politely and (_QUESTION.match(request) or (raw.endswith("?") and not _SMALL.match(request))):
        return Shape(THINK, "a question: Verdell investigates and answers without changing files")
    if _SMALL.match(request) and len(raw) <= 160 and len(sentences) <= 2 and not _BIG.search(raw):
        return Shape(ACT, "a small, specific change: done now, checkpointed and proven")
    return Shape(PROPOSE, "a substantial change: Verdell says how it will do it first")
