"""Chris's words about later: what to do, when (or on what condition), what that authorizes, and when to stop.

Deterministic reading. A request is scheduled only when its words carry a trigger (a time, a repeat, "when X is
available again", "until it passes", "after this finishes"); anything else is ordinary work now. The action and its
scope come from explicit words:

* "run / check / test / prove …"           → check, read only
* "… and fix (simple) failures"             → check, repair only what fails
* "summarize / recap / what changed"        → summary, read only
* "continue / finish / resume this"          → continue the work already approved
* "work on / implement / build / refactor …" → work, change (explicit implementation)

A time that matters and could mean two things ("at 8") is asked once; a trigger without anything to do is asked
too. Nothing is guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..model_choice import ALIASES
from . import timing
from .service import CHANGE, CHECK, CONTINUE, READ, REPAIR, RESUME, SUMMARY, WORK

_PROVIDER = re.compile(r"\bwhen\s+(?:the\s+)?(?P<name>[a-z][\w.-]*(?:\s+code)?)\s+(?:is\s+(?:available|back|up|working)"
                       r"(?:\s+again)?|comes\s+back|recovers|returns|is\s+available\s+again|becomes\s+available)"
                       r"|\bwhen\s+(?:the\s+)?provider\s+(?:comes\s+back|recovers|is\s+back)", re.I)
_UNTIL_PASS = re.compile(r"\buntil\s+(?:it|this|they|the\s+\w+)\s+(?:pass(?:es)?|is\s+green|works|succeeds)\b", re.I)
_COUNT = re.compile(r"\b(?:for|next)\s+(\d+|two|three|five|seven|ten)\s+(?:days|times|weeks|runs)\b", re.I)
_WHEN_PASSES = re.compile(r"\bwhen\s+(?:this|the)\s+experiment\s+passes\b", re.I)
_CLEAN = re.compile(r"\bwhen\s+(?:the\s+|this\s+)?(?:branch|folder|worktree|working copy)\s+(?:is|becomes)\s+clean\b",
                    re.I)
_FILE = re.compile(r"\bwhen\s+(?P<path>[\w./-]+\.\w{1,6})\s+exists\b", re.I)
_AFTER = re.compile(r"\bafter\s+(?:this|the\s+current)\s+(?:run|review|work|build|task)\s+(?:finishes|completes|is done)\b"
                    r"|\bafter\s+proof\s+passes\b", re.I)
_SUMMARY = re.compile(r"\bsummar(?:y|ize|ise)\b|\brecap\b|\bwhat changed\b|\bwhat happened\b|\bdigest\b", re.I)
_CHECK = re.compile(r"\b(?:run|check|test|verify|prove|re-?run)\b", re.I)
_TESTS = re.compile(r"\b(?:tests?|test suite|suite|proof|checks?|build|passes|still passes|project)\b", re.I)
_FIX = re.compile(r"\b(?:and\s+)?(?:fix|repair)\s+(?:the\s+)?(?:simple\s+|small\s+|any\s+)?(?:failures?|failing|breaks?|"
                  r"problems?|whatever (?:breaks|fails))\b", re.I)
_CONTINUE = re.compile(r"\b(?:continue|resume|finish|carry on with|pick up|complete)\s+(?:this|it|that|the\s+"
                       r"(?:task|work|review|change|job))\b|\bcontinue\b\s*[.!]*$", re.I)
_WORK = re.compile(r"\b(?:work on|implement|build|refactor|make|add|write|redesign|create|update|improve)\b", re.I)
_QUIET = re.compile(r"\b(?:only|just)\s+tell me if (?:anything|something|it) (?:breaks|broke|fails|failed)\b|"
                    r"\btell me if (?:anything|something|it) (?:breaks|broke|fails|failed)\b", re.I)
_LOUD = re.compile(r"\btell me (?:either way|every time|each time|how it went)\b|\balways tell me\b", re.I)
_EXPERIMENT = re.compile(r"\b(?:the|this)\s+experiment\b", re.I)
_TIME_WORDS = re.compile(r"\b(?:later|sometime|at some point|eventually|soon|when you can|whenever)\b", re.I)

# Controls.
LIST = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:what (?:do i have|is|'s) scheduled|what(?:'s| is) (?:coming up|planned)|"
                  r"show (?:me )?(?:my |the )?schedule[sd]?|what are you (?:checking|watching))\b", re.I)
AWAY = re.compile(r"\bwhat did (?:you|verdell) do (?:while i was (?:away|out|gone|asleep)|overnight|last night|while "
                  r"i was sleeping)\b|\bwhat happened (?:overnight|while i was (?:away|out|gone|asleep))\b", re.I)
_CANCEL = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:stop|cancel|forget|drop|don'?t)\s+(?:checking|watching|running|doing)?\s*"
                     r"(?P<what>.*?)[.!]*$", re.I)
_PAUSE = re.compile(r"^(?:ok(?:ay)?,?\s+)?pause\s+(?P<what>.+?)[.!]*$", re.I)
_RESUME_CTL = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:un-?pause|resume|restart)\s+(?P<what>(?:the\s+)?\w+.*?"
                         r"(?:summary|check|checks|schedule|job|watch|tests?))[.!]*$", re.I)
_WHY = re.compile(r"^(?:ok(?:ay)?,?\s+)?why is (?:this|that|it|the\s+\w+(?:\s+\w+)?) (?:still\s+)?waiting\b", re.I)
_NEXT = re.compile(r"^(?:ok(?:ay)?,?\s+)?when will (?:this|that|it|the\s+\w+(?:\s+\w+)?) run(?: again)?\b", re.I)


@dataclass(frozen=True)
class Request:
    action: str
    scope: str
    work_text: str = ""
    when: timing.When | None = None
    condition: dict = field(default_factory=dict)
    until: dict = field(default_factory=dict)
    notify: str = "failures"
    label: str = ""
    target_experiment: bool = False


@dataclass(frozen=True)
class Clarify:
    question: str


def read(text: str, now: float) -> Request | Clarify | None:
    """A scheduled request in the words, a question to ask, or None (not about later: ordinary work)."""
    raw = " ".join((text or "").split())
    if not raw or LIST.search(raw) or AWAY.search(raw):
        return None
    condition: dict = {}
    until: dict = {}
    label = ""
    provider = _PROVIDER.search(raw)
    if provider:
        name = (provider.group("name") or "").lower().strip()
        accounts = [a for a, _ in ALIASES.get(name, ())] or ([name] if name else [])
        if provider.group("name") and not ALIASES.get(name) and name not in ("provider",):
            accounts = [name]
        condition = {"kind": "provider", "accounts": list(dict.fromkeys(accounts)), "name": name or "the provider"}
        label = f"When {name.title() if name else 'the provider'} is available again"
    elif _WHEN_PASSES.search(raw):
        condition = {}
        until = {"condition": "passes"}
        label = "Until the experiment passes"
    elif _CLEAN.search(raw):
        condition, label = {"kind": "clean"}, "When the branch is clean"
    elif _FILE.search(raw):
        path = _FILE.search(raw).group("path")
        condition, label = {"kind": "file", "path": path}, f"When {path} exists"
    elif _AFTER.search(raw):
        condition, label = {"kind": "work_done"}, "After the current work finishes"
    if _UNTIL_PASS.search(raw):
        until = {"condition": "passes"}
    count = _COUNT.search(raw)
    if count:
        words = {"two": 2, "three": 3, "five": 5, "seven": 7, "ten": 10}
        until = {**until, "count": int(words.get(count.group(1), count.group(1)))}
    try:
        when = timing.read(raw, now)
    except timing.Ambiguous as exc:
        return Clarify(exc.question)
    if when is None and not condition and not until:
        return None
    if when is None and until.get("condition") and not condition:
        # "check it until it passes" with no time: once a day, from now.
        when = timing.read("every day", now)
    if when is not None and not condition:
        label = when.label + (", until it passes" if until.get("condition") == "passes" else "")
    action, scope = _action(raw)
    if action is None:
        return Clarify("What should I do then?")
    rest = _strip(raw, when, extra=[m.group(0) for m in (provider, _QUIET.search(raw), _LOUD.search(raw),
                                                           _UNTIL_PASS.search(raw), _CLEAN.search(raw),
                                                           _AFTER.search(raw)) if m])
    target_experiment = bool(_EXPERIMENT.search(raw))
    if action == RESUME and not condition and when is None:
        return None
    notify = "never" if re.search(r"\b(?:don'?t tell me|quietly|no need to tell me)\b", raw, re.I) else \
        "always" if _LOUD.search(raw) else "failures"
    if action == SUMMARY:
        notify = "always"
    return Request(action=action, scope=scope, work_text=rest, when=when, condition=condition, until=until,
                   notify=notify, label=label or (when.label if when else ""), target_experiment=target_experiment)


def ambiguous_timing(text: str) -> bool:
    """Words that sound like later but name no time ("later", "sometime"): a candidate for the shadow question."""
    return bool(_TIME_WORDS.search(text or ""))


def _action(raw: str) -> tuple[str | None, str]:
    if _SUMMARY.search(raw):
        return SUMMARY, READ
    if _CONTINUE.search(raw):
        return RESUME, CONTINUE
    if _CHECK.search(raw) and (_TESTS.search(raw) or _EXPERIMENT.search(raw)):
        return CHECK, (REPAIR if _FIX.search(raw) else READ)
    if _WORK.search(raw):
        return WORK, CHANGE
    return None, READ


def _strip(raw: str, when: timing.When | None, extra=()) -> str:
    """The request without the words that were read as its timing (and telling), for the work itself.

    Only what was actually read is taken out, once each: "each job" or a path such as ``nightly-log/`` stays."""
    cut: set[int] = set()
    for parts, haystack in ((when.matched if when else (), timing.mask(raw)), (extra, raw)):
        for part in parts:
            found = part and re.search(rf"(?<!\w){re.escape(part)}(?!\w)", haystack, re.I)
            if found:
                cut.update(range(*found.span()))
    rest = "".join(" " if n in cut else c for n, c in enumerate(raw))
    rest = re.sub(r"\s+([,.!?])(?=\s|$)", r"\1", " ".join(rest.split())).strip(" ,.")
    rest = re.sub(r"\s+(?:and|,)\s*$", "", rest).strip(" ,.")
    return rest[:1].upper() + rest[1:] if rest else raw


def control(text: str) -> tuple[str, str] | None:
    """A control phrase: (kind, what). Kinds: list, away, cancel, pause, resume, why, next."""
    raw = " ".join((text or "").split())
    if LIST.search(raw):
        return "list", ""
    if AWAY.search(raw):
        return "away", ""
    for kind, pattern in (("why", _WHY), ("next", _NEXT), ("pause", _PAUSE), ("resume", _RESUME_CTL)):
        match = pattern.search(raw)
        if match:
            return kind, (match.groupdict().get("what") or "").strip()
    cancel = _CANCEL.match(raw)
    if cancel and re.search(r"\b(?:checking|watching|summary|schedule|scheduled|job|nightly|tests? tonight|that check|"
                            r"the check|the watch|the friday|every)\b", raw, re.I):
        return "cancel", cancel.group("what").strip()
    return None
