"""What a line of work must keep validating, across the contracts written for it.

A Playability Contract is written once and then rewritten as the work continues. A continuation that simply forgets a
mechanic would quietly stop checking it — in the ravine proof a later contract omitted the temporary surface and the
looking checklist shrank from ten questions to six. So the requirements of a line of work are kept separately from the
contract that last described it:

    effective = inherited active + newly introduced - explicitly retired

Nothing is dropped by omission. A retirement names what, why, and who by, and when it would materially weaken work
that has already been handed back, it waits for Chris under an autonomy policy that asks.
"""

from __future__ import annotations

import time

from .library import MECHANICS

ACTIVE, RETIRED, PROPOSED = "active", "retired", "retirement_proposed"


def from_mechanics(mechanics, *, by: str = "", source: str = "the first contract", at: float | None = None) -> dict:
    """The requirement record a first contract establishes."""
    now = at or time.time()
    return {name: {"status": ACTIVE, "added_at": now, "added_by": by, "source": source} for name in mechanics}


def active(requirements: dict) -> list[str]:
    """Requirements still in force: retired ones are gone, proposed retirements still count until they are approved."""
    return sorted(name for name, entry in (requirements or {}).items() if entry.get("status") in (ACTIVE, PROPOSED))


def effective(inherited: dict, asked: list[str], *, retire: list[str] | None = None, reason: str = "", by: str = "",
              needs_approval: bool = False, source: str = "a continuation") -> tuple[dict, dict]:
    """Merge a continuation into the requirements of an existing line of work.

    Returns the new requirement record and a summary of what changed: what was inherited, what this contract added,
    what it retired, and what retirement is waiting for Chris.
    """
    now = time.time()
    requirements = {name: dict(entry) for name, entry in (inherited or {}).items()}
    wanted = [name for name in (retire or []) if name]
    unknown = [name for name in wanted if name not in requirements]
    if unknown:
        raise ValueError("cannot retire what this work does not require: " + ", ".join(unknown))
    if wanted and len(" ".join(reason.split())) < 10:
        raise ValueError("say why the requirement no longer applies (`retire_reason`): it is how the record explains "
                         "the work no longer being checked for it")
    added = []
    for name in asked:
        entry = requirements.get(name)
        if entry is None:
            requirements[name] = {"status": ACTIVE, "added_at": now, "added_by": by, "source": source}
            added.append(name)
        elif entry.get("status") in (RETIRED, PROPOSED):
            # Asking for it again brings it back, whatever was said when it was retired.
            requirements[name] = {**entry, "status": ACTIVE, "restored_at": now, "restored_by": by}
            added.append(name)
    retired, waiting = [], []
    for name in wanted:
        entry = requirements[name]
        if entry.get("status") == RETIRED:
            continue
        record = {**entry, "retired_by": by, "retire_reason": " ".join(reason.split()), "retired_from": source,
                  "retired_at": now}
        if needs_approval:
            requirements[name] = {**record, "status": PROPOSED, "approval": "needs_chris"}
            waiting.append(name)
        else:
            requirements[name] = {**record, "status": RETIRED, "approval": "recorded"}
            retired.append(name)
    inherited_names = sorted(n for n in (inherited or {}) if (inherited[n].get("status") in (ACTIVE, PROPOSED))
                             and n not in added)
    return requirements, {"inherited": inherited_names, "added": added, "retired": retired,
                          "retirement_needs_chris": waiting,
                          "kept_despite_omission": sorted(n for n in inherited_names if n not in asked
                                                          and requirements[n]["status"] == ACTIVE)}


def approve_retirement(requirements: dict, name: str, *, approved: bool, by: str) -> dict:
    """Chris's answer to a proposed retirement: it goes, or it stays required."""
    entry = dict((requirements or {}).get(name) or {})
    if not entry:
        raise LookupError(name)
    if approved:
        entry.update({"status": RETIRED, "approval": "approved", "approved_by": by, "approved_at": time.time()})
    else:
        entry.update({"status": ACTIVE, "approval": "refused", "approved_by": by, "approved_at": time.time(),
                      "refused_reason": entry.get("retire_reason", "")})
    return {**requirements, name: entry}


def describe(requirements: dict) -> list[dict]:
    """For a report or the record: every requirement, its state and how it got there."""
    out = []
    for name in sorted(requirements or {}):
        entry = requirements[name]
        out.append({"mechanic": name, "label": MECHANICS.get(name, {}).get("label", name),
                    "status": entry.get("status", ACTIVE), "since": entry.get("source", ""),
                    **({"retire_reason": entry["retire_reason"]} if entry.get("retire_reason") else {}),
                    **({"approval": entry["approval"]} if entry.get("approval") else {})})
    return out
