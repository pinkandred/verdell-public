"""Chris's standing wishes about fallback, in a few settings and a few rules, set in words or in Settings.

* ``mode``: ``auto`` (continue automatically when an equivalent fallback exists; the default), ``ask`` (ask before
  switching providers) or ``off`` (never switch; wait and say so).
* ``rules``: "if Claude is unavailable, use Codex" — a failing name and the name to use. A rule also answers for a
  model Chris named himself: it is his own standing permission.
* ``never``: names never used as a fallback ("never fall back to Grok automatically").
* ``ask_costlier``: ask before a fallback that costs meaningfully more (on by default).
* ``allow_openrouter``: whether OpenRouter may be a fallback at all (on by default).

Names are the words Chris uses (``claude``, ``codex``, ``grok``), matched to accounts through the same aliases as
:mod:`verdell.model_choice`, so "Claude" covers Claude Code and the Anthropic API alike.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..model_choice import ALIASES

MODES = ("auto", "ask", "off")
_KEY = "fallback:prefs"


@dataclass
class Preferences:
    mode: str = "auto"
    rules: list[dict] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    ask_costlier: bool = True
    allow_openrouter: bool = True

    def as_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict | None) -> "Preferences":
        data = data if isinstance(data, dict) else {}
        mode = data.get("mode") if data.get("mode") in MODES else "auto"
        rules = [{"when": str(r.get("when", "")).lower(), "use": str(r.get("use", "")).lower()}
                 for r in (data.get("rules") or []) if isinstance(r, dict) and r.get("when") and r.get("use")]
        never = [str(n).lower() for n in (data.get("never") or []) if str(n).strip()]
        return Preferences(mode=mode, rules=rules, never=never, ask_costlier=bool(data.get("ask_costlier", True)),
                           allow_openrouter=bool(data.get("allow_openrouter", True)))

    def rule_for(self, account: str, model: str = "") -> str:
        """The name Chris said to use when this route is unavailable, if he said one."""
        for rule in self.rules:
            if names(rule["when"], account, model):
                return rule["use"]
        return ""

    def refuses(self, account: str, model: str = "") -> bool:
        if account == "openrouter" and not self.allow_openrouter:
            return True
        return any(names(name, account, model) for name in self.never)


def names(name: str, account: str, model: str = "") -> bool:
    """Does a word Chris uses ('claude') mean this route (claude-code / opus)?"""
    name = (name or "").strip().lower()
    account = (account or "").lower()
    if not name:
        return False
    if name == account:
        return True
    for alias_account, preference in ALIASES.get(name, ()):
        if alias_account != account:
            continue
        if alias_account != "openrouter":
            return True
        # OpenRouter serves everyone: the model says who it is ("anthropic/claude-opus").
        if preference.lower() in (model or "").lower():
            return True
    return bool(model) and name in (model or "").lower()


class PreferenceStore:
    def __init__(self, settings) -> None:
        self._settings = settings

    def get(self) -> Preferences:
        return Preferences.from_dict(self._settings.get(_KEY))

    def put(self, prefs: Preferences) -> Preferences:
        self._settings.put(_KEY, prefs.as_dict())
        return prefs

    def patch(self, patch: dict) -> Preferences:
        current = self.get().as_dict()
        for key in ("mode", "ask_costlier", "allow_openrouter", "rules", "never"):
            if key in patch and patch[key] is not None:
                current[key] = patch[key]
        return self.put(Preferences.from_dict(current))


# ── in Chris's words ─────────────────────────────────────────────────────────
_NAME = r"(?P<{g}>[A-Za-z][\w.\-]*(?:\s(?:code|api))?)"
_DOWN = (r"(?:unavailable|down|out(?: of (?:usage|credits|quota))?|not available|offline|failing|broken|"
         r"rate[- ]?limited|over (?:its|the) limit|hits? (?:its|the|a) limit|runs? out|isn'?t (?:available|working))")
_RULE = re.compile(
    rf"\b(?:if|when(?:ever)?)\s+(?:the\s+)?{_NAME.format(g='when')}\s+(?:is|goes|are|gets|has|hits|runs)?\s*{_DOWN}"
    rf"[\s,]*(?:then\s+)?(?:just\s+)?(?:use|switch to|go to|fall ?back to|try|continue with)\s+(?:the\s+)?"
    rf"{_NAME.format(g='use')}", re.I)
_NEVER = re.compile(rf"\b(?:never|don'?t|do not)\s+(?:ever\s+)?(?:fall ?back|switch|go|use)\s+(?:to\s+|on\s+)?(?:the\s+)?"
                    rf"{_NAME.format(g='name')}(?:\s+(?:automatically|as a fallback|for fallback))?", re.I)
_COSTLIER = re.compile(r"\bask (?:me )?(?:first |before )?(?:before )?(?:switching|falling back|moving|you switch)"
                       r"[^.?!]*\b(?:expensive|costl|pricier|paid|premium|cost more)", re.I)
_COSTLIER_OK = re.compile(r"\b(?:don'?t|no need to|never) ask\b[^.?!]*\b(?:expensive|cost|paid|premium)", re.I)
_ASK = re.compile(r"\b(?:always\s+)?ask (?:me )?(?:first )?before (?:switching|falling back|changing|moving)"
                  r"(?: (?:providers?|models?|to (?:another|a different) (?:provider|model)))?\b(?![^.?!]*"
                  r"(?:expensive|costl|pricier|paid|premium|cost more))", re.I)
_OFF = re.compile(r"\bnever (?:switch|fall ?back|change) (?:providers?|models?)?\s*(?:automatically|at all|on your own)\b|"
                  r"\b(?:no|disable|turn off) (?:automatic )?fallback\b", re.I)
_AUTO = re.compile(r"\b(?:just )?(?:switch|fall ?back|continue) automatically\b|\bdon'?t ask(?: me)? before switching\b|"
                   r"\bturn on (?:automatic )?fallback\b", re.I)
_OPENROUTER_OFF = re.compile(r"\b(?:never|don'?t|do not) (?:use|fall ?back to|switch to) openrouter\b", re.I)


def _known(name: str) -> str:
    words = (name or "").strip(" .,:;!?").lower()
    if words in ALIASES:
        return words
    first = words.split()[0] if words else ""
    return first if first in ALIASES else ""


def read(text: str) -> dict | None:
    """A fallback preference said in words, as a patch description, or None when the message is not one.

    Returns ``{"rule": {"when", "use"}}``, ``{"never": name}``, ``{"ask_costlier": bool}``, ``{"mode": ...}`` or
    ``{"allow_openrouter": False}``. Only unmistakable phrasing counts; anything else is ordinary work.
    """
    raw = " ".join((text or "").split())
    if not raw:
        return None
    match = _RULE.search(raw)
    if match:
        when, use = _known(match.group("when")), _known(match.group("use"))
        if when and use and when != use:
            return {"rule": {"when": when, "use": use}}
    if _OPENROUTER_OFF.search(raw):
        return {"allow_openrouter": False}
    if _COSTLIER_OK.search(raw):
        return {"ask_costlier": False}
    if _COSTLIER.search(raw):
        return {"ask_costlier": True}
    match = _NEVER.search(raw)
    if match and re.search(r"fall ?back|automatic|as a fallback|switch", raw, re.I):
        name = _known(match.group("name"))
        if name:
            return {"never": name}
    if _OFF.search(raw):
        return {"mode": "off"}
    if _ASK.search(raw):
        return {"mode": "ask"}
    if _AUTO.search(raw):
        return {"mode": "auto"}
    return None


def apply(store: PreferenceStore, said: dict) -> tuple[Preferences, str]:
    """Save what Chris said and return the confirmation line Verdell says back."""
    prefs = store.get()
    if "rule" in said:
        rule = said["rule"]
        prefs.rules = [r for r in prefs.rules if r["when"] != rule["when"]] + [rule]
        prefs.never = [n for n in prefs.never if n != rule["use"]]
        line = f"Noted: if {rule['when'].title()} is unavailable, I'll continue with {rule['use'].title()}."
    elif "never" in said:
        name = said["never"]
        prefs.never = sorted(set(prefs.never) | {name})
        prefs.rules = [r for r in prefs.rules if r["use"] != name]
        line = f"Noted: I won't fall back to {name.title()}."
    elif "ask_costlier" in said:
        prefs.ask_costlier = bool(said["ask_costlier"])
        line = ("Noted: I'll ask before switching to a more expensive model." if prefs.ask_costlier
                else "Noted: I won't ask just because a fallback costs more.")
    elif "allow_openrouter" in said:
        prefs.allow_openrouter = bool(said["allow_openrouter"])
        line = "Noted: OpenRouter won't be used as a fallback."
    else:
        prefs.mode = said.get("mode", prefs.mode)
        line = {"auto": "Noted: when a provider is unavailable, I'll continue with an equivalent one automatically.",
                "ask": "Noted: I'll ask before switching providers.",
                "off": "Noted: I won't switch providers on my own; I'll wait and tell you."}[prefs.mode]
    store.put(prefs)
    return prefs, line
