"""Sleep and dinner: the protected time Iris never plans over. Set in the setup and in SETTINGS > Sleep & dinner.

    daily_times()       {"sleep_from": "23:00", "sleep_to": "06:30", "dinner": True, "dinner_start": .., "dinner_end": ..}
    check_daily(value)  -> (cleaned value, error or "")
    set_daily(value)    -> (ok, message or "", notes)

They are kept in schedule.json under "protected". Sleep that goes past midnight is two entries there. Other protected
time someone added to the file by hand is left alone.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import tasks
from .rules import _shows
from .store import _load, _lock, _save
from .timeparse import DAY_CODES, _pretty_day, _to_min

_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
SLEEP, DINNER = "Sleep", "Dinner"


def _entries(data: dict, title: str) -> list[dict]:
    return [p for p in data.get("protected", []) if str(p.get("title", "")).strip().lower() == title.lower()]


def daily_times() -> dict:
    with _lock:
        data = _load()
    sleep, dinner = _entries(data, SLEEP), _entries(data, DINNER)
    evening = next((p for p in sleep if p["end"] == "24:00"), None)
    morning = next((p for p in sleep if p is not evening), None)
    out = {"sleep_from": evening["start"] if evening else morning["start"] if morning else "23:00",
           "sleep_to": morning["end"] if morning else "00:00" if evening else "06:30",
           "dinner": bool(dinner), "dinner_start": "18:00", "dinner_end": "18:45"}
    if dinner:
        out.update({"dinner_start": dinner[0]["start"], "dinner_end": dinner[0]["end"]})
    return out


def _hhmm(text) -> str:
    m = _TIME.match(str(text or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def check_daily(value) -> tuple[dict, str]:
    if not isinstance(value, dict):
        return {}, "Sleep and dinner times are not valid."
    out = {k: _hhmm(value.get(k)) for k in ("sleep_from", "sleep_to")}
    if not all(out.values()):
        return {}, "Sleep times look like 23:00 or 06:30."
    length = (_to_min(out["sleep_to"]) - _to_min(out["sleep_from"])) % (24 * 60)
    if not 3 * 60 <= length <= 14 * 60:
        return {}, "Sleep has to be between 3 and 14 hours. Check the two times."
    out["dinner"] = bool(value.get("dinner"))
    if out["dinner"]:
        out["dinner_start"], out["dinner_end"] = _hhmm(value.get("dinner_start")), _hhmm(value.get("dinner_end"))
        if not out["dinner_start"] or not out["dinner_end"]:
            return {}, "Dinner times look like 18:00 or 18:45."
        if out["dinner_end"] <= out["dinner_start"]:
            return {}, "Dinner has to end after it starts."
        if _to_min(out["dinner_end"]) - _to_min(out["dinner_start"]) > 4 * 60:
            return {}, "Dinner can be at most 4 hours."
    return out, ""


def _protected(value: dict) -> list[dict]:
    start, end = value["sleep_from"], value["sleep_to"]
    if start < end:                                    # after midnight: 01:00 to 09:00
        parts = [(start, end)]
    else:
        parts = [("00:00", end)] * (end != "00:00") + [(start, "24:00")]
    out = [{"title": SLEEP, "days": list(DAY_CODES), "start": a, "end": b} for a, b in parts]
    if value["dinner"]:
        out.append({"title": DINNER, "days": list(DAY_CODES), "start": value["dinner_start"], "end": value["dinner_end"]})
    return out


def _overlaps(data: dict, protected: list[dict]) -> list[str]:
    """Events of the next two weeks that now sit in sleep or dinner time. They stay; the user is told."""
    out = {}
    for i in range(14):
        day = date.today() + timedelta(days=i)
        for ev in data["events"]:
            if ev["id"] in out or (ev.get("task") and ev.get("auto")) or not _shows(data, ev, day):
                continue
            hit = next((p for p in protected if _to_min(ev["start"]) < _to_min(p["end"])
                        and _to_min(p["start"]) < _to_min(ev["end"])), None)
            if hit:
                out[ev["id"]] = f"{ev['title']} on {_pretty_day(day)} overlaps {hit['title'].lower()}"
    return list(out.values())


def set_daily(value) -> tuple[bool, str, list[str]]:
    clean, error = check_daily(value)
    if error:
        return False, error, []
    now = daily_times()
    if _entries(_load(), SLEEP) and all(now[k] == v for k, v in clean.items()):
        return True, "", []                             # unchanged: leave the file (and hand-made entries) alone
    new = _protected(clean)
    with _lock:
        data = _load()
        keep = [p for p in data["protected"] if p not in _entries(data, SLEEP) + _entries(data, DINNER)]
        data["protected"] = new + keep
        # Work sessions Iris planned by herself are planned again around the new times.
        clash = [e for e in data["events"] if e.get("task") and e.get("auto") and e["date"] >= date.today().isoformat()
                 and any(_to_min(e["start"]) < _to_min(p["end"]) and _to_min(p["start"]) < _to_min(e["end"]) for p in new)]
        data["events"] = [e for e in data["events"] if e not in clash]
        moved = tasks.replan_after_change(data)
        _save(data)
        left = _overlaps(data, new)
    notes = [moved] if moved else []
    if left:
        notes.append("; ".join(left[:3]) + (f"; and {len(left) - 3} more" if len(left) > 3 else "") +
                     ". I left your events where they are.")
    return True, "", notes
