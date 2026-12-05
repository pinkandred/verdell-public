"""Where a piece of work comes from (the workstation, or the phone), and where Chris last worked from.

The mobile gateway is the only way a phone reaches Verdell, and it stamps every request it forwards with
``X-Verdell-Client: mobile`` (a client cannot set it: the gateway replaces whatever the phone sent). The HTTP layer
puts that into :data:`CLIENT` for the request. When Chris does something to a project — says something, answers
Needs You, decides a proposal or an experiment, attaches a file — :func:`mark` records where from.

Safety follows the lineage, not the project. Each launch of work carries the origin of what caused it: the request
that started it (:data:`CLIENT`), or — for work Verdell continues on its own (a repair round, a design check, a room's
next agent) — the turn it belongs to, or — for work a tool starts from inside running work — the origin of that
running work (:data:`ORIGIN`, set around every Verdell tool call). The runtime binding keeps it for the whole segment,
and :mod:`verdell.screen` reads nothing else: work the phone started never opens anything on Chris's monitors, while
unrelated work started at the desk on the same project behaves as desk work.

Where Chris last acted on a project (:func:`mark`) is kept only to tell a client what is going on; it never changes
permissions or screen behaviour.
"""

from __future__ import annotations

import contextvars
import time

#: The client of the request being handled: "desktop" (the desktop UI, local tools), "mobile" (the phone gateway).
CLIENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("verdell_client", default=None)
#: The origin of the work being launched or run, when it is not a request (see the module docstring).
ORIGIN: contextvars.ContextVar[str | None] = contextvars.ContextVar("verdell_origin", default=None)
AWAY = ("mobile", "remote", "unattended")
#: How long being away lasts without another word (a phone left idle overnight does not pin the desk as empty).
AWAY_FOR_SECONDS = 12 * 3600


def client_of(header: str | None) -> str:
    value = (header or "").strip().lower()
    return value if value in ("desktop", *AWAY) else "desktop"


def current() -> str:
    """The client of the request being handled ("desktop" outside any request)."""
    return CLIENT.get() or "desktop"


def request_client() -> str | None:
    """The client of the request being handled, or None when this is not a request (a background step)."""
    return CLIENT.get()


def launch_origin(*fallbacks: str | None) -> str:
    """The origin of work being launched now: running work that launched it, else the request, else what the caller
    knows (the turn it belongs to), else the workstation."""
    for value in (ORIGIN.get(), CLIENT.get(), *fallbacks):
        if value:
            return value
    return "desktop"


def is_away(origin: str | None) -> bool:
    return (origin or "") in AWAY


def mark(app, project_id: str, client: str | None = None) -> str:
    """Chris acted on this project from ``client`` (default: this request's client)."""
    client = client or current()
    if (project_id or "").startswith("prj_"):
        app.settings.put(f"presence:{project_id}", {"client": client, "at": time.time()})
    return client


def where(app, project_id: str) -> dict:
    value = app.settings.get(f"presence:{project_id}") or {}
    return value if isinstance(value, dict) else {}


def away(app, project_id: str) -> bool:
    """Whether Chris last acted on this project from away (for display only; never for permissions)."""
    last = where(app, project_id)
    return last.get("client") in AWAY and time.time() - float(last.get("at") or 0) < AWAY_FOR_SECONDS
