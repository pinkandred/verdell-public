"""A prompt before it goes to an image generator: the lessons already paid for."""

from __future__ import annotations

import re

#: Looks that read as somebody else's signature style.
DERIVATIVE = ("tim burton", "burton", "dali", "dalí", "hogwarts", "stonehenge", "grey alien", "gray alien", "synthwave")


def _result(check, problems, clean):
    return {"check": check, "ok": not problems, "found": "; ".join(problems) or clean}


def _asked_for(prompt: str, term: str) -> bool:
    """The term is asked for, not ruled out ("NOT Stonehenge" is the right way to write it)."""
    for match in re.finditer(rf"\b{re.escape(term)}\b", prompt):
        if not re.search(r"\b(not|no|never|avoid|without)\b[^.;]{0,30}$", prompt[: match.start()]):
            return True
    return False


def prompt_checks(prompt: str, *, kind: str = "scene", sources=(), nogen_paths=(), characters=None) -> list[dict]:
    """``kind``: scene, character, prop or creature. ``characters``: a recurring character's name to the terms that
    must appear whenever the prompt names them (from the project's Canon)."""
    text = prompt.lower()
    missing = [f"{name}: {term}" for name, terms in (characters or {}).items()
               if re.search(rf"\b{re.escape(name.lower())}\b", text) for term in terms if term.lower() not in text]
    layout = []
    if kind == "character" and not ("a-pose" in text and "white" in text):
        layout.append("a character is asked for high-res, plain white background, A-pose")
    if kind in ("prop", "creature") and not ("front view" in text and "white" in text):
        layout.append("a prop or creature is asked for in a straight front view on white")
    banned = [str(p).lower() for p in nogen_paths or []] + ["noai"]
    barred = [str(s) for s in sources if any(b in str(s).lower() for b in banned)]
    return [
        _result("recurring characters are spelled out", [f"missing {', '.join(missing)}"] if missing else [],
                "complete or absent"),
        _result("nothing derivative is asked for", [f"asks for {t}" for t in DERIVATIVE if _asked_for(text, t)],
                "no borrowed look"),
        _result("the layout fits the use", layout, "fits"),
        _result("licensing guard", [f"do not send to a generator: {s}" for s in barred], "nothing barred"),
    ]
