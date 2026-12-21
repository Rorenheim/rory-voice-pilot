"""Spoken times to datetimes, locally: "in 20 minutes", "at 9", "tomorrow at 3 pm", "friday at 10:30",
"tonight", "noon". No model call; returns None when the words name no time."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
        "forty": 40, "forty five": 45, "fifty": 50, "half an": 0.5, "a half": 0.5, "couple of": 2, "a couple of": 2}
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_UNITS = {"second": 1 / 60, "sec": 1 / 60, "minute": 1, "min": 1, "hour": 60, "hr": 60, "day": 1440, "week": 10080}

_IN = re.compile(r"\bin\s+(?P<n>\d+(?:\.\d+)?|half an|a half|a couple of|couple of|an?|one|two|three|four|five|six|"
                 r"seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty five|forty|fifty)\s*"
                 r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b", re.I)
_AT = re.compile(r"\b(?:at\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?(?=\W|$)", re.I)
_AT_WORD = re.compile(r"\bat\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?", re.I)
_DUR = re.compile(r"\bfor\s+(?P<n>\d+|half an|an?|one|two|three|thirty|forty five|fifteen|twenty)\s*"
                  r"(?P<unit>minutes?|mins?|hours?|hrs?)\b", re.I)


def _number(word: str) -> float:
    word = word.lower().strip()
    try:
        return float(word)
    except ValueError:
        return float(_NUM.get(word, 1))


def _unit(word: str) -> float:
    word = word.lower().rstrip("s")
    return next((v for k, v in _UNITS.items() if word.startswith(k)), 1)


def parse(text: str, now: datetime | None = None) -> datetime | None:
    now = now or datetime.now()
    low = (text or "").lower()
    rel = _IN.search(low)
    if rel:
        return now + timedelta(minutes=_number(rel.group("n")) * _unit(rel.group("unit")))
    day = now.date()
    day_named = False
    if re.search(r"\btomorrow\b", low):
        day, day_named = day + timedelta(days=1), True
    elif re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", low):
        day_named = True
    else:
        for i, name in enumerate(_DAYS):
            if re.search(rf"\b(on |next |this )?{name}\b", low):
                ahead = (i - now.weekday()) % 7 or 7
                day, day_named = day + timedelta(days=ahead), True
                break
    hour = minute = None
    if re.search(r"\bnoon|midday\b", low):
        hour, minute = 12, 0
    elif re.search(r"\bmidnight\b", low):
        hour, minute = 0, 0
    else:
        at = _AT_WORD.search(low) or (_AT.search(low) if day_named else None)
        if at:
            hour, minute = int(at.group("h")), int(at.group("m") or 0)
            ap = (at.group("ap") or "").replace(".", "")
            if ap.startswith("p") and hour < 12:
                hour += 12
            elif ap.startswith("a") and hour == 12:
                hour = 0
            elif not ap:
                if re.search(r"\b(tonight|evening|afternoon|pm)\b", low) and hour < 12:
                    hour += 12
                elif hour < 8 and not re.search(r"\bmorning\b", low):
                    hour += 12  # "at 3" means 15:00, not 03:00
    if hour is None:
        if re.search(r"\btonight\b", low):
            hour, minute = 20, 0
        elif re.search(r"\bthis morning\b|\bmorning\b", low) and day_named:
            hour, minute = 9, 0
        elif re.search(r"\bafternoon\b", low) and day_named:
            hour, minute = 15, 0
        elif re.search(r"\bevening\b", low) and day_named:
            hour, minute = 19, 0
        elif day_named:
            hour, minute = 9, 0
        else:
            return None
    if hour > 23 or minute > 59:
        return None
    when = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
    if when <= now and not day_named:
        when += timedelta(days=1)  # "at 9" after 9 today means tomorrow
    return when


def duration_minutes(text: str, default: int = 30) -> int:
    found = _DUR.search((text or "").lower())
    if not found:
        return default
    return max(1, int(round(_number(found.group("n")) * _unit(found.group("unit")))))


def spoken(when: datetime, now: datetime | None = None) -> str:
    now = now or datetime.now()
    clock = when.strftime("%-I:%M %p").replace(":00 ", " ").lower()
    if when.date() == now.date():
        return f"today at {clock}"
    if when.date() == (now + timedelta(days=1)).date():
        return f"tomorrow at {clock}"
    return when.strftime("%A") + f" at {clock}"
