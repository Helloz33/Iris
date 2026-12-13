"""School times: the fixed "School" event (id "school") that repeats on school days.

Set in the setup wizard and in SETTINGS > School, and still changeable by talking to Iris (it's a normal fixed
event). Clubs and sports after school stay separate events.

    school_times()                 {"days": ["MO", ...], "start": "07:30", "end": "14:15"} or None
    set_school(days, start, end)   create / change it; days=[] removes it -> (ok, message)
"""
from __future__ import annotations

import re

from .store import _load, _lock, _save
from .timeparse import DAY_CODES

SCHOOL_ID = "school"
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def school_times() -> dict | None:
    with _lock:
        data = _load()
    ev = next((e for e in data.get("events", []) if e.get("id") == SCHOOL_ID), None)
    if not ev or not ev.get("days"):
        return None
    return {"days": list(ev["days"]), "start": ev["start"], "end": ev["end"]}


def check_school(days, start: str, end: str) -> tuple[list[str], str, str, str]:
    """-> (days, start, end, error or "")."""
    if not isinstance(days, list):
        return [], "", "", "School days must be a list."
    picked = [d for d in DAY_CODES if d in {str(x).upper() for x in days}]
    if not picked:
        return [], "", "", ""                                       # no school days: remove it
    start, end = str(start or "").strip(), str(end or "").strip()
    if not _TIME.match(start) or not _TIME.match(end):
        return [], "", "", "School times look like 07:30 or 14:15."
    start, end = (f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in (start, end))
    if end <= start:
        return [], "", "", "School has to end after it starts."
    return picked, start, end, ""


def set_school(days, start: str = "", end: str = "") -> tuple[bool, str]:
    picked, start, end, error = check_school(days, start, end)
    if error:
        return False, error
    with _lock:
        data = _load()
        events = data.setdefault("events", [])
        ev = next((e for e in events if e.get("id") == SCHOOL_ID), None)
        if not picked:
            if ev:
                events.remove(ev)
                _save(data)
            return True, "School times removed."
        if ev is None:
            ev = {"id": SCHOOL_ID, "title": "School", "kind": "fixed", "remind": False, "school": True}
            events.insert(0, ev)
        ev.update({"days": picked, "start": start, "end": end, "kind": "fixed", "school": True})
        _save(data)
    return True, f"School: {', '.join(picked)} {start}-{end}."
