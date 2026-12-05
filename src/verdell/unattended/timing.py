"""When: Chris's words about time, read deterministically, and the next moment a trigger is due.

No model decides a time. A phrase either names a moment Verdell can compute (with the product's daypart defaults:
morning 8 AM, afternoon 2 PM, evening 7 PM, tonight 10 PM, overnight 2 AM, a weekday alone 9 AM), or it is ambiguous
in a way that matters ("at 8" — morning or evening?) and Chris is asked once. His own words are kept for display.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

DAYPART = {"morning": (8, 0), "afternoon": (14, 0), "evening": (19, 0), "tonight": (22, 0), "night": (22, 0),
           "overnight": (2, 0), "noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?"
#: The shortest a repeating check may cycle, whatever was asked ("every minute" is not unattended work).
MIN_INTERVAL = 3600.0
#: Paths, file names, identifiers and quoted code ("~/work/nightly-log/", "verdell-night1", "tonight.md").
#: A time word inside one of these is part of a name, never a time.
_NAMES = re.compile(r"`[^`]*`|\S*[/\\]\S*|\b\w+(?:[_-]\w+)+(?:\.\w+)?|\b[\w-]{2,}\.[a-z]{2,6}\b", re.I)
#: A part of the day is a time only when said as one: "tonight", "tomorrow morning", "in the evening". A bare
#: noun ("the morning report", "rules for the night") is not.
_PART = re.compile(r"\b(?:(tonight|overnight|noon|midday|midnight)|(?:this|tomorrow|in the|at|every|each|"
                   r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\s+(morning|afternoon|evening|night))\b")


@dataclass(frozen=True)
class When:
    """A parsed trigger time. ``at`` is the first moment (epoch seconds); ``every`` is ``day``, ``weekday`` (with
    ``weekday``), ``hours`` (with ``hours``) or empty for once."""

    at: float
    every: str = ""
    weekday: int = -1
    hour: int = 0
    minute: int = 0
    hours: float = 0.0
    #: The words that were read as time (removed from the rest of the request).
    matched: tuple[str, ...] = field(default_factory=tuple)
    label: str = ""

    def as_dict(self) -> dict:
        return {"every": self.every, "weekday": self.weekday, "hour": self.hour, "minute": self.minute,
                "hours": self.hours, "label": self.label}


class Ambiguous(ValueError):
    """The words name a time that matters but could mean two things. ``question`` is what to ask."""

    def __init__(self, question: str) -> None:
        super().__init__(question)
        self.question = question


def mask(text: str) -> str:
    """``text`` with names blanked, the same length, so positions still line up."""
    return _NAMES.sub(lambda m: "#" * len(m.group(0)), text)


def _clock(hour: str, minute: str | None, meridiem: str | None, *, daypart: str = "") -> tuple[int, int]:
    h, m = int(hour), int(minute or 0)
    mer = (meridiem or "").replace(".", "").lower()
    if mer == "pm" and h < 12:
        h += 12
    elif mer == "am" and h == 12:
        h = 0
    elif not mer:
        if daypart in ("evening", "tonight", "night", "afternoon") and h < 12:
            h += 12
        elif not daypart and 1 <= h <= 11 and minute is None:
            raise Ambiguous(f"At {h} in the morning or {h} in the evening?")
    if not (0 <= h < 24 and 0 <= m < 60):
        raise Ambiguous("That time doesn't read as a clock time — when should it run?")
    return h, m


def _next_daily(now: datetime, hour: int, minute: int, *, strictly_after: bool = True) -> datetime:
    moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if moment <= now if strictly_after else moment < now:
        moment += timedelta(days=1)
    return moment


def _next_weekday(now: datetime, weekday: int, hour: int, minute: int) -> datetime:
    days = (weekday - now.weekday()) % 7
    moment = (now + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if moment <= now:
        moment += timedelta(days=7)
    return moment


def read(text: str, now: float) -> When | None:
    """The time in the words, or None when there is none. Raises :class:`Ambiguous` when it must be asked."""
    raw = mask(" ".join((text or "").lower().split()))
    current = datetime.fromtimestamp(now)
    parts = {m.group(1) or m.group(2): m.group(0) for m in _PART.finditer(raw)}
    daypart = next((d for d in ("overnight", "tonight", "morning", "afternoon", "evening", "noon", "midday",
                                "midnight", "night") if d in parts), "")
    said = parts.get(daypart, "")
    explicit_clock = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\w:])|\b(\d{1,2})(?::(\d{2}))"
                               r"\s*(a\.?m\.?|p\.?m\.?)?\b|\b(\d{1,2})\s*(a\.?m\.?|p\.?m\.?)(?![\w])", raw)
    hm: tuple[int, int] | None = None
    matched: list[str] = []
    if explicit_clock:
        g = explicit_clock.groups()
        if g[0] is not None:
            hm = _clock(g[0], g[1], g[2], daypart=daypart)
        elif g[3] is not None:
            hm = _clock(g[3], g[4], g[5], daypart=daypart or "x")
        else:
            hm = _clock(g[6], None, g[7], daypart=daypart or "x")
        matched.append(explicit_clock.group(0))

    # Repeating.
    every_hours = re.search(r"\bevery\s+(\d+|an?|one|two|three|four|six|twelve)\s+hours?\b|\bhourly\b", raw)
    if every_hours:
        words = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "twelve": 12}
        token = every_hours.group(1) if every_hours.group(1) else "1"
        hours = float(words.get(token, token) if not token.isdigit() else int(token))
        hours = max(hours, MIN_INTERVAL / 3600)
        return When(at=now + hours * 3600, every="hours", hours=hours, matched=(every_hours.group(0), *matched),
                    label=f"Every {int(hours)} hour{'s' if hours != 1 else ''}")
    every_day = re.search(rf"\b(?:every|each|on)\s+{_DAY}\b|\bweekly on\s+{_DAY}\b", raw)
    if every_day and re.search(r"\b(every|each|weekly)\b", every_day.group(0)):
        day = WEEKDAYS.index(every_day.group(1))
        h, m = hm or DAYPART.get(daypart, (9, 0))
        first = _next_weekday(current, day, h, m)
        return When(at=first.timestamp(), every="weekday", weekday=day, hour=h, minute=m,
                    matched=(every_day.group(0), *matched, said), label=f"Every {day_name(day)} at {clock_word(h, m)}")
    daily = re.search(r"\b(?:every|each)\s+(?:day|morning|evening|night|afternoon)\b|\bdaily\b|\bonce a day\b|"
                      r"\bevery day\b|\bnightly\b|\beach day\b", raw)
    if daily:
        part = next((p for p in ("morning", "evening", "night", "afternoon") if p in daily.group(0)), daypart)
        if daily.group(0) == "nightly":
            part = "tonight"
        h, m = hm or DAYPART.get(part, (9, 0))
        first = _next_daily(current, h, m)
        return When(at=first.timestamp(), every="day", hour=h, minute=m, matched=(daily.group(0), *matched),
                    label=f"Every day at {clock_word(h, m)}")

    # Once.
    delay = re.search(r"\bin\s+(\d+|an?|one|two|three|half an?)\s+(minutes?|hours?|days?)\b", raw)
    if delay:
        words = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "half a": 0.5, "half an": 0.5}
        amount = float(words.get(delay.group(1), 0) or (delay.group(1) if delay.group(1).isdigit() else 1))
        unit = delay.group(2)
        seconds = amount * (60 if unit.startswith("minute") else 3600 if unit.startswith("hour") else 86400)
        return When(at=now + seconds, matched=(delay.group(0),), label=f"In {delay.group(1)} {unit}")
    day_word = re.search(rf"\b(tomorrow|today|this|on|next)?\s*{_DAY}\b|\btomorrow\b|\btoday\b", raw)
    base = current
    day_label = ""
    if day_word:
        word = day_word.group(0).strip()
        weekday = next((i for i, d in enumerate(WEEKDAYS) if d in word), -1)
        if weekday >= 0:
            h, m = hm or DAYPART.get(daypart, (9, 0))
            moment = _next_weekday(current, weekday, h, m)
            return When(at=moment.timestamp(), hour=h, minute=m, matched=(day_word.group(0), *matched, said),
                        label=f"{day_name(weekday)} at {clock_word(h, m)}")
        if "tomorrow" in word:
            base = current + timedelta(days=1)
            day_label = "Tomorrow"
        else:
            day_label = "Today"
    if daypart == "overnight" and hm is None and not day_label:
        return None  # "overnight" says how long the work may run, from now; it names no later moment
    if daypart or hm or day_label:
        if hm is None and not daypart:
            h, m = 9, 0
        else:
            h, m = hm or DAYPART[daypart]
        if day_label == "Tomorrow" or (daypart == "overnight" and not day_label):
            target = base.replace(hour=h, minute=m, second=0, microsecond=0)
            if daypart == "overnight" and not day_label:
                target = _next_daily(current, h, m)
        else:
            target = base.replace(hour=h, minute=m, second=0, microsecond=0)
            if target <= current:
                if daypart == "tonight" and current.hour >= 22:
                    target = current + timedelta(minutes=5)  # already tonight: shortly
                elif not day_label:
                    target += timedelta(days=1)
        words = " ".join(w for w in (day_label, daypart if daypart and not hm else "",
                                     f"at {clock_word(h, m)}" if hm else "") if w) or f"at {clock_word(h, m)}"
        return When(at=target.timestamp(), hour=h, minute=m,
                    matched=tuple(x for x in ((day_word.group(0) if day_word else ""), said, *matched) if x),
                    label=words[:1].upper() + words[1:])
    return None


def next_after(when: dict, previous: float, now: float) -> float | None:
    """The next due moment for a repeating trigger, from now (missed occurrences are not replayed)."""
    every = when.get("every") or ""
    current = datetime.fromtimestamp(now)
    if every == "hours":
        step = max(float(when.get("hours") or 1) * 3600, MIN_INTERVAL)
        nxt = previous + step
        while nxt <= now:
            nxt += step
        return nxt
    if every == "day":
        return _next_daily(current, int(when.get("hour", 9)), int(when.get("minute", 0))).timestamp()
    if every == "weekday":
        return _next_weekday(current, int(when.get("weekday", 4)), int(when.get("hour", 9)),
                             int(when.get("minute", 0))).timestamp()
    return None


def day_name(index: int) -> str:
    return WEEKDAYS[index].title()


def clock_word(hour: int, minute: int) -> str:
    return datetime(2000, 1, 1, hour, minute).strftime("%-I:%M %p").replace(":00 ", " ")


def human(at: float, now: float) -> str:
    """ "tonight at 10 PM", "tomorrow at 8 AM", "Fri at 9 AM"."""
    if not at:
        return ""
    moment, current = datetime.fromtimestamp(at), datetime.fromtimestamp(now)
    days = (moment.date() - current.date()).days
    clock = clock_word(moment.hour, moment.minute)
    if days == 0:
        return f"{'tonight' if moment.hour >= 18 else 'today'} at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"{moment.strftime('%a')} at {clock}"
    return f"{moment.strftime('%a %b %-d')} at {clock}"
