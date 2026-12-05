"""Choosing who does the work, in Chris's words.

Automatic routing is the default everywhere: the route resolver picks the configured route for the role. This module
lets Chris override it in plain language ("use Claude for this", "have Grok try it", "from now on use DeepSeek",
"back to automatic") and from an advanced picker, without a model menu in the normal surface. It belongs to no single
working system: LAB uses it today, and anything that launches work for a project can.

An override becomes an ordinary route (``choice:<account>:<model>``) passed to the resolver as its explicit layer, so
availability checks, credentials and provenance behave exactly as they do for any other route. A choice that cannot be
honoured is never silently replaced: the caller is told why, and automatic routing answers instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Words Chris uses → (account, model preference) to try in order. A preference is a case-insensitive substring of a
#: model id offered by that account; empty means the account's usual model.
ALIASES: dict[str, tuple[tuple[str, str], ...]] = {
    "claude code": (("claude-code", "opus"),),
    "claude": (("claude-code", "opus"), ("anthropic", "opus"), ("openrouter", "anthropic/claude-opus")),
    "opus": (("claude-code", "opus"), ("anthropic", "opus"), ("openrouter", "anthropic/claude-opus")),
    "sonnet": (("claude-code", "sonnet"), ("anthropic", "sonnet"), ("openrouter", "anthropic/claude-sonnet")),
    "haiku": (("claude-code", "haiku"), ("anthropic", "haiku"), ("openrouter", "anthropic/claude-haiku")),
    "fable": (("anthropic", "fable"), ("openrouter", "anthropic/claude-fable")),
    "codex": (("openai-codex", ""),),
    "gpt": (("openai-codex", ""), ("openai-api", ""), ("openrouter", "openai/gpt")),
    "openai": (("openai-codex", ""), ("openai-api", ""), ("openrouter", "openai/gpt")),
    "chatgpt": (("openai-codex", ""), ("openai-api", "")),
    "grok": (("xai-oauth", "grok"), ("xai", "grok"), ("openrouter", "x-ai/grok")),
    "xai": (("xai-oauth", "grok"), ("xai", "grok"), ("openrouter", "x-ai/grok")),
    "gemini": (("gemini", "gemini"), ("openrouter", "google/gemini")),
    "deepseek": (("deepseek", ""), ("openrouter", "deepseek/")),
    "qwen": (("ollama", "qwen"), ("openrouter", "qwen/")),
    "ollama": (("ollama", ""),),
    "local model": (("ollama", ""),),
}
_VERBS = r"(?:use|using|with|via|have|let|ask|get|switch to|try it with|run it on|run this on)"
_NAME = r"(?P<name>[A-Za-z][\w.\-:/]*(?:\s(?:code|model|[\d.]+[a-z]*))?)"
#: "use the Gemini API", "with the Claude SDK": a thing to build with, not who builds.
_THING = re.compile(r"^\W*(?:'s\s+)?(?:api|apis|sdk|library|package|endpoint|client|key|keys|models? list|docs|"
                    r"integration|provider|pricing|tokeni[sz]er)\b", re.I)
_PER_TURN = re.compile(rf"\b{_VERBS}\s+(?:the\s+)?{_NAME}", re.I)
_STANDING = re.compile(rf"\b(?:from now on|always|by default|for this project)\b[^.?!]*?\b{_VERBS}\s+(?:the\s+)?{_NAME}",
                       re.I)
_ONLY_NAME = re.compile(rf"\b{_NAME}\s+only\b|\bonly\s+(?:use\s+|with\s+)?(?:the\s+)?{_NAME.replace('name', 'name2')}",
                        re.I)
_NO_SUBSTITUTE = re.compile(r"\b(?:no (?:fallback|substitut\w*)|don'?t (?:switch|substitute|fall ?back))\b", re.I)
_AUTOMATIC = re.compile(r"\b(?:back to automatic|use automatic|automatic(?:ally)? (?:model|choice|routing)|"
                        r"let verdell (?:choose|pick|decide)|you (?:choose|pick) the model)\b", re.I)
#: Model ids that are not chat models, whatever their family.
_NOT_CHAT = re.compile(r"(?:image|embed|tts|audio|:batch|^~|vision-preview|realtime)", re.I)


@dataclass(frozen=True, slots=True)
class ModelChoice:
    account: str
    model: str
    label: str
    #: The words Chris used ("Grok").
    asked_for: str

    def as_dict(self) -> dict:
        return {"account": self.account, "model": self.model, "label": self.label, "asked_for": self.asked_for}


@dataclass(frozen=True, slots=True)
class Request:
    """What a message asks about who does the work: ``name`` for one turn or (``standing``) from now on;
    ``automatic`` to go back to Verdell's own choice."""

    name: str = ""
    standing: bool = False
    automatic: bool = False
    #: "Claude only", "only use Claude": no substitute, even when it is unavailable.
    only: bool = False


def read(text: str, known: set[str] | None = None) -> Request:
    """Find a model or agent choice in a message. Only names that mean something here count, so "use the cache"
    or "with care" is not a choice. ``known`` adds exact model ids offered by configured accounts."""
    raw = " ".join((text or "").split())
    if _AUTOMATIC.search(raw):
        return Request(automatic=True)
    for pattern, standing in ((_STANDING, True), (_PER_TURN, False)):
        for match in pattern.finditer(raw):
            if _THING.match(raw[match.end():]):
                continue
            name = _meaningful(match.group("name"), known or set())
            if name:
                return Request(name=name, standing=standing, only=_only(raw, name, known))
    for match in _ONLY_NAME.finditer(raw):
        name = _meaningful(match.group("name") or match.group("name2") or "", known or set())
        if name:
            return Request(name=name, only=True)
    return Request()


def _only(raw: str, name: str, known: set[str] | None) -> bool:
    if _NO_SUBSTITUTE.search(raw):
        return True
    for match in _ONLY_NAME.finditer(raw):
        if _meaningful(match.group("name") or match.group("name2") or "", known or set()) == name:
            return True
    return False


def _meaningful(name: str, known: set[str]) -> str:
    words = name.strip(" .,:;!?").lower()
    if words in ALIASES or words in {k.lower() for k in known}:
        return words
    first = words.split()[0] if words else ""
    if first in ALIASES:
        return first
    return ""


def available_accounts(app) -> dict[str, dict]:
    """Accounts that are switched on and can actually be used (credential present, runtime adapter available)."""
    out = {}
    for view in app.product_settings.list_providers():
        if view.get("enabled") and view.get("credential_present") and view.get("adapter_available", True) \
                and view.get("reachable", True):
            out[view["id"]] = view
    return out


def models_for(app, account: str) -> list[str]:
    try:
        rows = app.product_settings.list_models(account)
    except Exception:
        return []
    return [str(r.get("id")) for r in rows if r.get("id") and not _NOT_CHAT.search(str(r.get("id")))]


def resolve(app, name: str) -> tuple[ModelChoice | None, str]:
    """Turn a name Chris used into a usable account and model, or say why it cannot be honoured."""
    wanted = name.strip().lower()
    accounts = available_accounts(app)
    candidates = list(ALIASES.get(wanted, ()))
    if not candidates:
        # An exact model id: find the account that offers it.
        for account in accounts:
            for model in models_for(app, account):
                if model.lower() == wanted:
                    return ModelChoice(account, model, _label(accounts[account], model), name), ""
        return None, f"no connected account offers “{name}”"
    missing = []
    for account, preference in candidates:
        if account not in accounts:
            missing.append(account)
            continue
        model = _pick(app, account, preference)
        if model:
            return ModelChoice(account, model, _label(accounts[account], model), name), ""
    return None, (f"{name.title()} isn't connected here" + (f" (set up {', '.join(missing)} in Settings)"
                                                             if missing else ""))


def _pick(app, account: str, preference: str) -> str:
    offered = models_for(app, account)
    saved = []
    try:
        saved = app.product_settings._saved_models(account)
    except Exception:
        pass
    if preference:
        for pool in (saved, offered):
            matches = [m for m in pool if preference.lower() in m.lower()]
            if matches:
                return matches[0]
        return ""
    for pool in (saved, offered):
        if pool:
            return pool[0]
    return ""


def _label(view: dict, model: str) -> str:
    return f"{model} ({view.get('label') or view.get('id')})"


def route_id(app, choice: ModelChoice) -> str:
    """The route this choice runs on: an ordinary labelled route, so the resolver checks it like any other."""
    rec = app.providers.get(choice.account)
    if rec is None:
        raise LookupError(choice.account)
    return app.routes.upsert_labeled(
        label=f"choice:{rec.id}:{choice.model}", provider=rec.hermes_provider, model=choice.model,
        api_mode=rec.api_mode, credential_env=rec.credential_env, account=rec.id, base_url=rec.base_url,
        base_url_env=rec.base_url_env).id


def options(app) -> list[dict]:
    """For the advanced picker: every usable account with the chat models it offers."""
    out = []
    for account, view in available_accounts(app).items():
        models = models_for(app, account)
        if account == "openrouter":
            models = [m for m in models if not m.startswith("~")][:60]
        if models:
            out.append({"account": account, "label": view.get("label") or account, "models": models})
    return out


def standing(app, project_id: str) -> ModelChoice | None:
    value = app.settings.get(f"model_choice:{project_id}") or {}
    if isinstance(value, dict) and value.get("account") and value.get("model"):
        return ModelChoice(value["account"], value["model"], value.get("label") or value["model"],
                           value.get("asked_for") or "")
    return None


def set_standing(app, project_id: str, choice: ModelChoice | None) -> None:
    app.settings.put(f"model_choice:{project_id}", choice.as_dict() if choice else {})
