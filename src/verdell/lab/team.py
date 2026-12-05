"""Agent Room: when one agent is not enough, and who the others are.

One agent is the default and stays the default. A team forms only when Chris asks for one in words — a review, a second
opinion, two approaches — or when a plan he approves recommends a review. Three shapes of real collaboration, each a
handoff done by code rather than agents chatting for show:

- review: the builder's change is checked by a second model, read-only; its findings go back to the builder once.
- compare: two agents look at a question independently; Verdell answers with what they agree and differ on.
- contest: two agents each try the change in their own isolated copy; Chris keeps one.

Agents are chosen from connected accounts: those Chris named, otherwise the automatic route and a different model family
for the second, so a second look is actually a different look.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .. import model_choice

REVIEW, COMPARE, CONTEST = "review", "compare", "contest"
#: Mixed teams with Collective members: working a direction out together before LAB builds it, and a member looking at
#: what was built.
TOGETHER, LOOK = "together", "look"

_CONTEST = re.compile(
    r"\btry (?:it |this |that )?(?:two|2|both|a couple of|several|three|3|different) (?:ways|approaches|versions|options|"
    r"designs|takes|directions)\b|\b(?:each|both) (?:try|have a go|take a (?:shot|stab))\b|\beach (?:build|do) (?:it|one|a version)\b",
    re.I)
_COMPARE = re.compile(
    r"\bsecond opinion\b|\bcompare what\b|\b(?:ask|get) (?:both|two|a couple of) (?:agents|models)\b|"
    r"\bindependent(?:ly)? (?:look|check|answer|opinion)|\b(?:both|each) (?:look|investigate|weigh in|take a look)\b|"
    r"\band \w+(?: \w+)? (?:both )?(?:look|investigate|weigh in|take a look)\b", re.I)
_REVIEW = re.compile(
    r"\b(?:have|get|let|with|and) (?:it |this )?(?:\w+(?: code)? )?(?:review|check) (?:it|this|that|the change|the work)\b|"
    r"\bget (?:it |this )?reviewed\b|\bwith a review\b|\bhave (?:someone|another agent|a second agent|a reviewer) "
    r"(?:look|check|review)\b|\bdouble[- ]check(?:ed)?\b|\bsecond pair of eyes\b|\bthen (?:have \w+ )?review\b", re.I)
_TOGETHER = re.compile(
    r"\bwork (?:it|this|that|the [\w\- ]{1,40}?) out together\b|\b(?:work|figure|sort) (?:it|this) out\b|\btogether\b|"
    r"\bcollaborate\b|\bpair (?:up )?on\b|\breview (?:the |this |that )?[\w\- ]{1,40}? before \w+(?: code)? "
    r"(?:implements|builds|codes|makes|does)\b|\bbefore \w+(?: code)? (?:implements|builds) it\b|"
    r"\bthen (?:have )?(?:lab|\w+) builds? (?:what|whatever) (?:they|she|he|it) (?:settle|agree|land)", re.I)
_COLLECTIVE = re.compile(r"\b(?:the )?collective'?s? (?:opinion|view|take|read|thoughts|verdict)\b|\bask the collective\b|"
                         r"\bget the collective\b|\bwhat (?:does|would) the collective (?:think|say)\b", re.I)
_LOOK = re.compile(r"\b(?:look at|looks at|review|check|see) what (?:\w+(?: code)? )?(?:just )?(?:was )?"
                   r"(?:built|made|did|changed|shown|showed|captured|produced)\b|"
                   r"\b(?:look|have a look) at (?:the |this |that )?(?:result|build|change|evidence|capture|screenshot|"
                   r"render|recording|video|what we (?:built|made))s?\b", re.I)
#: "skip the review", "no review": a team Chris does not want.
_NO_REVIEW = re.compile(r"\b(?:skip|drop|without|no) (?:the |a )?review\b", re.I)


@dataclass(frozen=True, slots=True)
class Team:
    kind: str
    #: Model or agent families Chris named ("claude", "codex"), in his order.
    names: tuple[str, ...] = ()
    #: Collective members Chris named (ids), in his order; or ``collective`` for "the Collective's opinion".
    members: tuple[str, ...] = ()
    collective: bool = False

    def as_dict(self) -> dict:
        return {"kind": self.kind, "names": list(self.names), "members": list(self.members),
                "collective": self.collective}


def members_named(text: str, members) -> tuple[str, ...]:
    """Collective members Chris named, by full or first name, in his order. A member's name is a person, not a model:
    it is matched before any model name."""
    found: list[tuple[int, str]] = []
    for member in members:
        for name in dict.fromkeys((member.name, member.name.split()[0])):
            match = re.search(rf"\b{re.escape(name)}\b", text, re.I)
            if match:
                found.append((match.start(), member.id))
                break
    return tuple(dict.fromkeys(mid for _, mid in sorted(found)))


def read(text: str, mode: str, members=()) -> Team | None:
    """What team, if any, a message asks for. ``mode`` is what the message would otherwise be (think, act, ...);
    ``members`` are the Collective members who could be meant by name."""
    raw = " ".join((text or "").split())
    people = members_named(raw, members)
    blocked = {w.lower() for m in members if m.id in people for w in m.name.split()}
    names = tuple(n for n in named(raw) if n not in blocked)
    collective = bool(_COLLECTIVE.search(raw))
    if people or collective:
        if _LOOK.search(raw) and people and not collective:
            return Team(LOOK, names, people)
        if collective or _TOGETHER.search(raw) or (names and people):
            return Team(TOGETHER, names, people, collective)
        if mode in ("act", "try", "propose") and _REVIEW.search(raw) and not _NO_REVIEW.search(raw):
            return Team(REVIEW, names, people)
        return None
    if _CONTEST.search(raw) or (len(names) >= 2 and re.search(r"\beach\b", raw, re.I) and mode in ("try", "act",
                                                                                                  "propose")):
        return Team(CONTEST, names)
    if _COMPARE.search(raw) or (len(names) >= 2 and mode == "think"):
        return Team(COMPARE, names)
    if mode in ("act", "try", "propose") and _REVIEW.search(raw) and not _NO_REVIEW.search(raw):
        return Team(REVIEW, names[-1:] if names else ())
    return None


def wants_no_review(text: str) -> bool:
    return bool(_NO_REVIEW.search(text or ""))


def named(text: str) -> tuple[str, ...]:
    """Every model or agent family Chris named, in the order he named them."""
    found: list[tuple[int, str]] = []
    for alias in sorted(model_choice.ALIASES, key=len, reverse=True):
        for match in re.finditer(rf"\b{re.escape(alias)}\b", text, re.I):
            if any(start <= match.start() < start + len(name) for start, name in found):
                continue  # "claude code" already covers "claude"
            if model_choice._THING.match(text[match.end():]):
                continue  # "the Gemini API" is something to build with, not someone to build it
            found.append((match.start(), alias))
    return tuple(dict.fromkeys(name for _, name in sorted(found)))


#: The order a second opinion is looked for in, when Chris did not name one.
_SECOND_LOOK = ("claude-code", "openai-codex", "anthropic", "deepseek", "xai-oauth", "gemini", "xai", "openrouter", "ollama")


def choose(app, project_id: str, team: Team, *, count: int, lead: dict | None = None
           ) -> tuple[list[model_choice.ModelChoice], list[str]]:
    """``count`` distinct agents for a team: the ones Chris named (when they can be honoured), then the automatic
    route, then other model families. Returns the choices and notes about names that could not be used."""
    chosen: list[model_choice.ModelChoice] = []
    notes: list[str] = []
    used = {lead.get("account")} if lead and lead.get("account") else set()
    for name in team.names:
        choice, why = model_choice.resolve(app, name)
        if choice is None:
            notes.append(why)
        elif (choice.account, choice.model) not in {(c.account, c.model) for c in chosen}:
            chosen.append(choice)
            used.add(choice.account)
    if len(chosen) < count and not lead:
        automatic = _automatic(app, project_id)
        if automatic and (automatic.account, automatic.model) not in {(c.account, c.model) for c in chosen}:
            chosen.append(automatic)
            used.add(automatic.account)
    accounts = model_choice.available_accounts(app)
    for account in _SECOND_LOOK:
        if len(chosen) >= count:
            break
        if account in accounts and account not in used:
            preference = {"openrouter": "anthropic/claude"}.get(account, "")
            model = model_choice._pick(app, account, preference)
            if model:
                chosen.append(model_choice.ModelChoice(account, model, model_choice._label(accounts[account], model),
                                                       "a second look"))
                used.add(account)
    return chosen[:count], notes


def _automatic(app, project_id: str) -> model_choice.ModelChoice | None:
    try:
        snapshot = app.route_resolver.resolve(None, project_id, role="conversation").snapshot()
    except Exception:
        return None
    account, model = snapshot.get("account", ""), snapshot.get("model", "")
    if not account or not model:
        return None
    views = model_choice.available_accounts(app)
    label = model_choice._label(views.get(account, {"label": account}), model)
    return model_choice.ModelChoice(account, model, label, "automatic")


def short(choice: dict) -> str:
    """How an agent is named in the thread: a Collective member by name, a model by its model."""
    return choice.get("name") or choice.get("model") or choice.get("label") or "another agent"


#: What a Collective member may do in LAB: read, look, research, and suggest Canon. Never write files, run commands or
#: code, drive production or direct others — joining LAB does not make a creative member a coder.
MEMBER_IN_LAB = ("workspace.read", "artifact.read", "artifact.inspect", "vision", "canon.read", "canon.propose",
                 "web.research", "skills")


def relevant_members(members, text: str, limit: int = 2):
    """For "the Collective's opinion": the members whose roles fit what is being asked about, else the first ones."""
    words = set(re.findall(r"[a-z]{4,}", text.lower()))
    visual = {"design", "visual", "look", "layout", "colour", "color", "style", "typography", "character", "animation",
              "art", "illustration", "screen", "page", "board", "interface", "brand", "feel"}
    def score(member):
        role = member.role.lower()
        return sum(1 for w in words if w in role) + (2 if any(v in role for v in ("design", "art", "illustrat",
                                                                                  "animat", "visual", "director"))
                                                      and words & visual else 0)
    ranked = sorted(members, key=lambda m: -score(m))
    return ranked[:limit]


# ── what each role is told ─────────────────────────────────────────────────
REVIEWER = """REVIEW: another agent just made a change for Chris. You are the second pair of eyes, read-only. Check the change
against what Chris asked, the project's Canon and memory, and whether it actually works (read the code, run the checks
yourself). Report only real problems — wrong behaviour, a missed requirement, a broken Canon constraint, a risk — not
style preferences.
Your first line is exactly one of:
Approve: <one sentence>
Changes needed: <how many> finding(s)
Then, for changes needed, one line per finding: the file, what is wrong, what to change. Do not change any file.
Put your working and reasoning after the verdict and findings, never before them."""

INVESTIGATOR = """SECOND OPINION: Chris asked more than one agent to look at this independently. Give your own reading from the
project's own files; do not guess what anyone else will say. Name the files and functions your answer rests on, and say
how sure you are. Do not change any file."""

CONTENDER = """TWO APPROACHES: Chris asked more than one agent to try this, each in its own isolated copy, so he can keep the
better one. Take your own approach, make it work properly, and prove it with the project's checks. The first line of
your report names your approach in a few words ("A toggle with two themes"); then a few lines on why, what you
verified, and its trade-offs."""

SYNTHESIS_MARKER = "AGENT ROOM SYNTHESIS"
SYNTHESIS = f"""You are Verdell. Several agents answered Chris's question independently. Write the one answer he reads.

{SYNTHESIS_MARKER}

Lead with the answer. Say where they agree (that part is well supported) and where they differ, and which reading the
evidence they cite supports better. Name each agent by its model. Keep it short; no preamble. Plain text or a short list."""


DESIGNER = """IN LAB, AS YOURSELF: Chris asked you to work this out with LAB, where the software gets built. You bring your own
role and eye; the coding agent brings the implementation. You do not write code or change files here — you read, look,
and decide what it should be. Be concrete enough to build from: what changes, what it must feel like, what it must
never do (Canon and the approved direction bind you too), and how anyone could tell it is right."""

DESIGN_READ = "First, your read: what should this become, and why? Keep it to what matters; the coding agent answers next."

IMPLEMENTER_FINDINGS = """TECHNICAL FINDINGS: Collective members read the problem first (below). You are the implementation specialist.
Read the project's code and answer them: what is feasible and how, what it costs, what conflicts with the code, Canon or
the proof, and anything they must decide. Concrete and short. Do not change any file."""

SETTLE = """SETTLE IT: the coding agent's findings are below. Settle the direction now, taking what they found seriously.
Start with "Settled direction:" and one or two sentences. Then "Done looks like:" and 2-5 checks anyone could make.
Then, if anything was traded away, one line saying what and why."""

DESIGN_CHECK = """DESIGN CHECK: what the team settled was built, proven, and shown running (evidence below). Look at the evidence
with verdell_look before you judge. Your first line is "Approve: <one sentence>" or "Changes needed: <n>", then one line
per change, concrete enough to build."""

LOOK_AT = """LOOK AT WHAT WAS BUILT: Chris asked for your read of what LAB just built (the change and any evidence are below).
Look at the evidence with verdell_look before you judge, in your own role. Say what works, what does not, and what you
would change, in a few lines. Do not change anything."""


# ── talking to one member directly ─────────────────────────────────────────
_ADDRESS = re.compile(r"^(?:(?:hey|ok(?:ay)?|so|right|and|now)[,!]?\s+)*(?P<who>[A-Za-z][\w'’\- ]{1,40}?)\s*[,:—]\s*"
                      r"(?P<rest>\S.*)$", re.S)
_ASK_ONE = re.compile(r"^(?:(?:ok(?:ay)?|so|now)[,!]?\s+)*(?:ask|let's ask|what does|what would)\s+"
                      r"(?P<who>[A-Za-z][\w'’\- ]{1,40}?)\s+(?P<rest>(?:what|about|how|whether|if|for|think|say|to)\b.*)$",
                      re.I | re.S)


def addressed(text: str, names: dict[str, str]) -> tuple[str, str] | None:
    """Chris talking to one member: "Iris, what do you think of the header?", "Godot Engineer: fix the jump", "ask Iris
    what she thinks". ``names`` maps what a member may be called (full name, first name, their craft here) to their id.
    Returns the member and what was said to them."""
    raw = " ".join((text or "").split())
    for pattern in (_ADDRESS, _ASK_ONE):
        match = pattern.match(raw)
        if match:
            who = match.group("who").strip().lower()
            who = re.sub(r"^(?:the|our)\s+", "", who)
            if who in names:
                rest = match.group("rest").strip()
                rest = re.sub(r"^to\s+", "", rest) if pattern is _ASK_ONE else rest
                return names[who], rest
    return None
