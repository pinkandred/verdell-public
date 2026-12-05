"""A scripted studio model for crystallization: answers each judgement by its prompt marker, like a real model would."""

from __future__ import annotations

import json
import os

from verdell.application.concepting import CLASSIFY_MARKER as CONCEPT_CLASSIFY_MARKER, MAKE_MARKER, PLAN_MARKER
from verdell.application.crystallization import CLASSIFY_MARKER, REFINE_MARKER
from verdell.application.planning import PLANNING_MARKER
from verdell.creative.genesis import MARKERS
from verdell.proof.simulation import message_text, text


def system_of(request: dict) -> str:
    return " ".join(message_text(m) for m in request.get("messages", []) if m.get("role") == "system")


def user_of(request: dict) -> str:
    users = [m for m in request.get("messages", []) if m.get("role") == "user"]
    return message_text(users[-1]) if users else ""


def has_image(request: dict) -> bool:
    for message in request.get("messages", []):
        content = message.get("content")
        if isinstance(content, list) and any(isinstance(p, dict) and p.get("type") == "image_url" for p in content):
            return True
    return False


def marker_of(request: dict) -> str:
    """Which judgement this is. Markers sit at the top of a structured prompt (message) or system prompt."""
    blob = system_of(request) + "\n" + user_of(request)
    for marker in (*MARKERS.values(), CLASSIFY_MARKER, REFINE_MARKER, PLANNING_MARKER,
                   PLAN_MARKER, MAKE_MARKER, CONCEPT_CLASSIFY_MARKER):
        if marker in blob:
            return marker
    return ""


def proposal_json(title: str, members: list[tuple[str, str]], *, first: str, proposition: str = "",
                  direction: str = "", summary: str = "") -> str:
    return json.dumps({
        "title": title,
        "summary": summary or f"{title}: a project worth making.",
        "proposition": proposition or f"The rule {title} grows from.",
        "direction": direction or "A direction in plain words.",
        "members": [{"name": name, "role": role, "specialty": f"{role} craft", "personality": "Exacting and warm",
                     "philosophy": "Make it real, then make it right.", "voice": "Plain and specific",
                     "reason": f"{name} holds the {role} work for this project.",
                     "tension": "Disagrees productively about pace."} for name, role in members],
        "first_objective": {"title": first, "outcome": f"{first}, made and looked at."},
        "approach": ["Settle the direction in one real piece.", "Make it, look at it, revise it."],
        "production": ["The visual artist makes the concept images.", "Godot hosts the playable room."],
    })


def concept_plan_json(*, title: str, kind: str, medium: str, form: str, owner: str) -> str:
    return json.dumps({
        "exploring": f"{title} is still only proposal prose.",
        "rationale": "One inexpensive artifact lets Chris experience the direction before production.",
        "artifacts": [{
            "key": "concept", "title": title, "purpose": "Whether this creative direction actually works",
            "kind": kind, "medium": medium, "owner": owner, "form": form,
        }],
    })


def concept_make_json(*, title: str, form: str) -> str:
    if form == "svg":
        body = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#0A0A0E"/><circle cx="20" cy="18" r="8" fill="#E8198B"/></svg>'
        media = "image/svg+xml"
    else:
        body = f"{title}. A short exploratory treatment of the approved proposal, concrete enough to react to."
        media = "text/plain"
    return json.dumps({"title": title, "body": body, "media": media})


SYNTHESIS = json.dumps({
    "relationship": "The first reference gives the weight, the second the colour collision.",
    "aesthetic": {
        "summary": "Heavy silhouettes against split-fountain colour fields.",
        "palette": "Magenta and teal fight at the edges; black holds the figures.",
        "swatches": [{"name": "Void", "hex": "#0A0A0E", "role": "silhouettes"},
                     {"name": "Split Magenta", "hex": "#E8198B", "role": "danger telegraph"},
                     {"name": "Deep purple", "hex": "not a colour", "role": "dropped"},
                     {"name": "Poster Teal", "hex": "1AECDB", "role": "safe ground"}],
        "shape": "Coiled, organic enemies; an angular player.",
        "motion": "Attack arcs leave contour trails for four frames.",
        "camera": "Locked side-on plane, 20% lookahead.",
        "avoid": "Rainbow gradients; pixel-art nostalgia.",
    },
    "primes": [{"id": "PRIME_PLACEHOLDER", "why": "Without it the silhouettes have no grammar."}],
})


def looking(request: dict) -> str:
    """Two picks from the numbered grid, only when an image actually arrived."""
    if not has_image(request):
        return json.dumps({"blocked": False, "picks": []})
    query = user_of(request).split("results for: ", 1)[-1].split("\n", 1)[0]
    return json.dumps({"blocked": False, "picks": [
        {"index": 1, "title": f"Split fountain poster ({query})", "source_label": "Etsy", "visual": "magenta and teal bands",
         "contribution": "split-fountain colour", "grounding": "two colours bleeding across one print",
         "interpretation": "colour as pressure", "hypothesis": "danger reads as a colour collision", "role": "anchor"},
        {"index": 5, "title": f"Shadow puppet giant ({query})", "source_label": "StockCake", "visual": "oversized shadow",
         "contribution": "silhouette weight", "grounding": "a small figure casting a huge shadow",
         "interpretation": "threat before contact", "hypothesis": "telegraph attacks with shadow scale",
         "role": "wildcard"},
        {"index": 99, "title": "A number nobody drew", "contribution": "nothing"},
    ]})


def route(app, provider, *, role: str, label: str, model: str, env: str):
    os.environ[f"{env}_URL"] = provider.base_url
    os.environ[f"{env}_KEY"] = "sim-key"
    created = app.routes.create(label=label, provider="custom", model=model, base_url_env=f"{env}_URL",
                                credential_env=f"{env}_KEY")
    app.routes.set_policy(scope="global", scope_id="", role=role, account="custom", model=model, route_id=created.id)
    return created
