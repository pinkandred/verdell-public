"""Verdell's voice for one project: the compiled style, attention-mode focus, and the replies that need no model.

Only Verdell's own prompts carry this. Collective members and agents working beside Verdell keep their own voices and
never receive it.
"""

from __future__ import annotations

from ..identity import VERDELL_ID
from .focus import FORGET_OBJECTIVE, MAKE_OBJECTIVE, NEXT_QUESTION

_WHERE = ("where was i", "where were we", "leave off")


def verdell_style(app, project_id: str, *, response: str = "answer") -> str:
    """The style block for a Verdell prompt, plus (in attention mode) the objective and the one thing that matters
    now. Empty for default settings, so it costs nothing unless Chris set something."""
    settings = getattr(app, "interaction", None)
    if settings is None:
        return ""
    interaction = settings.effective(project_id)
    parts = [interaction.style_block()]
    focus = getattr(app, "focus", None)
    if interaction.adhd_mode and focus is not None and (project_id or "").startswith("prj_"):
        try:
            view = focus.now(project_id)
        except Exception:
            view = {}
        objective = view.get("objective")
        if objective:
            parts.append(("Current objective: " if objective["confirmed"] else "Likely objective (not confirmed by "
                          "Chris; don't present it as his): ") + objective["text"])
        if view.get("next"):
            parts.append(f"What matters now: {view['next']['action']}")
    shaped = {"report": "Chris asked for detail this time: a full answer is right.",
              "explain": "Explain how and why, briefly and concretely.",
              "explore": "Offer a few distinct possibilities, each in a line or two.",
              "short": "A sentence or two is enough."}.get(response)
    if shaped:
        parts.append(shaped)
    elif response == "one_step" and not interaction.adhd_mode:
        parts.append("Chris wants the next step: lead with one.")
    return "\n".join(p for p in parts if p)


def focus_reply(app, project_id: str, text: str) -> str | None:
    """Objective words, and "what next?" / "where was I?" in attention mode, answered from the project's state with no
    model call. The exchange is written to the project's conversation like any other. None means: not these words."""
    focus = getattr(app, "focus", None)
    settings = getattr(app, "interaction", None)
    if focus is None or settings is None or not (project_id or "").startswith("prj_"):
        return None
    words = " ".join((text or "").split())
    reply = None
    made = MAKE_OBJECTIVE.match(words)
    if made:
        what = (made.group("what") or "").strip()
        if what.lower() in ("", "this", "that", "it"):
            candidate = focus.objective(project_id)
            what = candidate["text"] if candidate else ""
        if what:
            focus.set_objective(project_id, what)
            reply = f"Current objective: {what}."
        else:
            reply = "Say what the objective is, for example “make the Pulse markdown fix the current objective”."
    elif FORGET_OBJECTIVE.match(words):
        focus.set_objective(project_id, "")
        reply = "Forgotten. There is no current objective now."
    elif NEXT_QUESTION.match(words) and settings.effective(project_id).adhd_mode:
        recovery = focus.recovery(project_id) if any(w in words.lower() for w in _WHERE) else None
        reply = focus.answer(project_id)
        if recovery:
            reply = f"{recovery}\n\n{reply}"
    if reply is None:
        return None
    conversation = app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
    app.conversations.add_message(conversation.id, "user", words)
    app.conversations.add_message(conversation.id, "assistant", reply)
    return reply
