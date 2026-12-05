"""Reading time in Chris's words: "yesterday", "last Tuesday", "since this morning", "3 days ago", "on 2026-09-20".

Deterministic and local-time. A phrase becomes a window (``since``/``until``) and, for "what was true then", a point:
the end of the window, so "what was true last Tuesday" means the project as it stood when Tuesday ended. Nothing here
guesses: a phrase it does not recognise gives no window, and the caller answers over all of history.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")


@dataclass(frozen=True)
class Window:
    since: float | None
    until: float | None
    #: How Chris said it, for the answer ("yesterday", "Tuesday 22 September").
    label: str
    #: The instant "what was true then" means (the end of the window, or now for an open window).
    point: float | None = None
    #: The words that were read as time, so the rest of the question can be read as its subject.
    matched: str = ""


def _start(d: date) -> float:
    return datetime.combine(d, dtime.min).timestamp()


def _end(d: date) -> float:
    return datetime.combine(d, dtime.max).timestamp()


def _day_label(d: date, today: date) -> str:
    if d == today:
        return "today"
    if d == today - timedelta(days=1):
        return "yesterday"
    return f"{_DAYS[d.weekday()].capitalize()} {d.day} {_MONTHS[d.month - 1].capitalize()}"


def read(text: str, now: float) -> Window | None:
    """The time window a question names, or ``None``."""
    t = (text or "").lower()
    today = datetime.fromtimestamp(now).date()
    since_mode = bool(re.search(r"\b(?:since|after)\s+(?:yesterday|today|this morning|last|the last|\d)", t))

    def day_window(d: date, matched: str) -> Window:
        label = _day_label(d, today)
        if since_mode:
            return Window(_start(d), now, f"since {label}", now, matched)
        return Window(_start(d), min(_end(d), now), label, min(_end(d), now), matched)

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return day_window(date(int(m[1]), int(m[2]), int(m[3])), m[0])
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")\b|\b(" + "|".join(_MONTHS) +
                  r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)
    if m:
        day, month = (m[1], m[2]) if m[1] else (m[4], m[3])
        try:
            d = date(today.year, _MONTHS.index(month) + 1, int(day))
        except ValueError:
            return None
        if d > today:
            d = d.replace(year=d.year - 1)
        return day_window(d, m[0])
    if re.search(r"\byesterday\b", t):
        return day_window(today - timedelta(days=1), "yesterday")
    if re.search(r"\bthis morning\b", t):
        start = _start(today)
        return Window(start, now, "this morning", now, "this morning")
    if re.search(r"\blast night\b", t):
        d = today - timedelta(days=1)
        start = datetime.combine(d, dtime(18)).timestamp()
        until = min(datetime.combine(today, dtime(6)).timestamp(), now)
        return Window(start, until, "last night", until, "last night")
    if re.search(r"\btoday\b", t):
        return day_window(today, "today")
    m = re.search(r"\b(?:(last|on|this)\s+)?(" + "|".join(_DAYS) + r")\b", t)
    if m:
        back = (today.weekday() - _DAYS.index(m[2])) % 7
        if back == 0 and m[1] == "last":
            back = 7
        return day_window(today - timedelta(days=back), m[0])
    m = re.search(r"\b(\d+|an?|one|two|three|four|five|six|seven)\s+(hour|day|week)s?\s+ago\b", t)
    if m:
        words = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
        n = int(m[1]) if m[1].isdigit() else words[m[1]]
        span = {"hour": 3600, "day": 86400, "week": 7 * 86400}[m[2]] * n
        if m[2] == "hour":
            point = now - span
            return Window(None if not since_mode else point, point if not since_mode else now,
                          f"{n} hour{'s' if n != 1 else ''} ago", point, m[0])
        d = datetime.fromtimestamp(now - span).date()
        return day_window(d, m[0]) if m[2] == "day" else Window(
            _start(d), now if since_mode else _end(d + timedelta(days=6)), f"since {_day_label(d, today)}"
            if since_mode else f"the week of {_day_label(d, today)}", now if since_mode else _end(d + timedelta(days=6)),
            m[0])
    m = re.search(r"\b(?:in the |over the )?(?:last|past)\s+(\d+|few|couple of)?\s*(hour|day|week)s?\b", t)
    if m:
        n = int(m[1]) if (m[1] or "").isdigit() else 3 if m[1] == "few" else 2 if m[1] else 1
        span = {"hour": 3600, "day": 86400, "week": 7 * 86400}[m[2]] * n
        return Window(now - span, now, m[0].strip(), now, m[0])
    if re.search(r"\blast week\b", t):
        return Window(now - 7 * 86400, now, "the last week", now, "last week")
    return None


def when(at: float, now: float, *, approximate: bool = False) -> str:
    """A time as a person says it: "today 14:05", "yesterday 09:12", "Tue 22 Sep 16:40"."""
    moment = datetime.fromtimestamp(at)
    today = datetime.fromtimestamp(now).date()
    if moment.date() == today:
        text = f"today {moment:%H:%M}"
    elif moment.date() == today - timedelta(days=1):
        text = f"yesterday {moment:%H:%M}"
    elif (today - moment.date()).days < 7:
        text = f"{moment:%a %d %b %H:%M}"
    else:
        text = f"{moment:%d %b %Y}"
    return f"about {text}" if approximate else text
