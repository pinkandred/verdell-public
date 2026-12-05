"""Provider resilience: keep work moving when a provider or model is temporarily unavailable.

See :mod:`.failures` (what went wrong), :mod:`.health` (what is known to be down, and until when), :mod:`.preferences`
(what Chris wants), :mod:`.planner` (the least disruptive response) and :mod:`.service` (candidates and the record).
"""

from .service import Resilience  # noqa: F401
