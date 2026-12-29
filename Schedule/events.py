"""Events: list, add, change, delete, place (Iris picks the time) and clear a day."""
from __future__ import annotations

import copy
import math
import re
from datetime import date, datetime, timedelta

from . import permission, tasks
from .rules import _task_overlaps, _applies, _bumpable, _busy, _conflict, _describe, _find, _free, _is_school, _new_id, _off, _shows, _span, _suggest
from .store import DEFAULT, _load, _lock, _save
from .timeparse import DAY_CODES, WEEKDAYS, _MONTHS, _WEEKDAY_NAMES, _fmt, _hhmm, _pretty_day, _to_date, _to_days, _to_min, _week_start  # noqa: F401


def list_schedule(start_date: str = "", end_date: str = "") -> str:
    """Events for a day (default today) or a range of up to 14 days."""
    try:
        data = _load()
        first = _to_date(start_date) if start_date else date.today()
        last = _to_date(end_date) if end_date else first
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"
    if last < first:
        first, last = last, first
    last = min(last, first + timedelta(days=13))

    lines = []
    for i in range((last - first).days + 1):
        day = first + timedelta(days=i)
        items = sorted(
            (ev for ev in data["events"] if _shows(data, ev, day)),
            key=lambda ev: _to_min(ev["start"]),
        )
        off = _off(data, day)
        note = f" [DAY OFF: {off}]" if off else ""
        if not items:
            lines.append(f"{_pretty_day(day)}{note}: nothing scheduled")
            continue
        parts = [
            f"{_fmt(_to_min(ev['start']))}-{_fmt(_to_min(ev['end']))} {ev['title']}"
            f"{' (fixed)' if ev.get('kind') == 'fixed' else ''} [{ev['id']}]"
            for ev in items
        ]
        lines.append(f"{_pretty_day(day)}{note}: " + "; ".join(parts))
    return "\n".join(lines)


def day_summary(when: str = "today", now: datetime | None = None) -> str:
    """A day's schedule to say out loud: 'Still today: Club until 6 PM, then ...'. For today, only what isn't over."""
    now = now or datetime.now()
    try:
        data = _load()
        day = _to_date(when or "today", now.date())
    except (ValueError, RuntimeError):
        return ""
    items = sorted((ev for ev in data["events"] if _shows(data, ev, day)), key=lambda ev: _to_min(ev["start"]))
    is_today = day == now.date()
    if is_today:
        items = [ev for ev in items if _to_min(ev["end"]) > now.hour * 60 + now.minute]
    label = ("today" if is_today else "tomorrow" if day == now.date() + timedelta(days=1)
             else f"on {day:%A}" if 0 < (day - now.date()).days < 7 else f"on {day:%A, %B} {day.day}")
    off = _off(data, day)
    lead = f"{label[0].upper()}{label[1:]} is a day off ({off}). " if off else ""
    if not items:
        if is_today and any(_shows(data, ev, day) for ev in data["events"]):
            return lead + "That's everything for today: nothing else is scheduled."
        return lead + f"Nothing is scheduled {label}."

    def said(ev) -> str:
        start, end = _to_min(ev["start"]), _to_min(ev["end"])
        if is_today and start <= now.hour * 60 + now.minute:
            return f"{ev['title']} until {_fmt(end)}"
        return f"{ev['title']} at {_fmt(start)}"

    parts = [said(ev) for ev in items]
    first = "Still today" if is_today else label[0].upper() + label[1:]
    text = ", then ".join(parts) if len(parts) <= 3 else ", ".join(parts[:-1]) + ", and " + parts[-1]
    return lead + f"{first}: {text}."


def add_event(
    title: str,
    start: str,
    end: str = "",
    date: str = "",          # noqa: A002 - this is the tool's argument name
    repeat_days: str = "",
    kind: str = "flexible",
    until: str = "",
    duration_minutes: int = 0,
) -> str:
    """Add an event. One-off: give date (default today). Repeating: give repeat_days like
    'mon,wed,fri'. Give end, or duration_minutes instead."""
    try:
        data = _load()
        title = " ".join(str(title).split())
        if not title:
            return "Error: the event needs a title."
        kind = str(kind or "flexible").strip().lower()
        if kind not in ("fixed", "flexible"):
            kind = "flexible"      # a small model may say "study", "personal"... that is not fixed
        s_min = _to_min(start)
        try:
            duration = int(duration_minutes or 0)
        except (TypeError, ValueError):
            duration = 0
        if not str(end or "").strip():
            if duration <= 0:
                return "Error: give an end time, or duration_minutes."
            e_min = s_min + duration
        else:
            m = re.fullmatch(r"\s*(?:(an?|one|\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m))\s*", str(end).lower())
            if m:       # "1 hour" / "90 minutes" instead of a clock time
                n = 1.0 if m.group(1) in ("a", "an", "one") else float(m.group(1))
                e_min = s_min + int(n * (60 if m.group(2).startswith("h") else 1))
            else:
                e_min = _to_min(end)
        if e_min <= s_min:
            return "Error: the end time must be after the start time (events cannot pass midnight)."
        days = _to_days(repeat_days)
        ev: dict = {"id": _new_id(data), "title": title, "kind": kind,
                    "start": _hhmm(s_min), "end": _hhmm(e_min)}
        if days:
            ev["days"] = days
            if date:
                ev["date"] = _to_date(date).isoformat()
        else:
            ev["date"] = _to_date(date or "today").isoformat()
        if until:
            ev["until"] = _to_date(until).isoformat()

        with _lock:
            data = _load()                # again, now that nothing else can save (the task planner runs in its own thread)
            return _insert(data, ev)
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def _insert(data: dict, ev: dict) -> str:
    """Put a new event in the schedule and save (call it inside the lock). Used by add_event and the calendar import."""
    title, kind = ev["title"], ev["kind"]
    problem = _conflict(data, ev, skip_tasks=True)
    if problem:
        return f"Error: that {problem}"
    covered = _task_overlaps(data, ev)          # planned task work this event sits on top of
    after = copy.deepcopy(data)
    after["events"] = [e for e in after["events"] if e["id"] not in {c["id"] for c in covered}] + [ev]
    if covered:
        refused = tasks.guard(data, after, "add an event over task time", title)
        if refused:
            return refused
    if kind == "fixed" and not permission.ask("add a fixed event", title, _describe(ev)):
        return f"Add cancelled: you declined the fixed event {title}."
    for c in covered:
        data["events"].remove(c)
    data["events"].append(ev)
    moved = tasks.replan_after_change(data) if covered else ""
    _save(data)
    return f"Added {kind} event: {_describe(ev)}" + (f" {moved}" if moved else "")


def _change(data: dict, found: dict, ev: dict, same_time: bool = False) -> str:
    """Put the changed copy `ev` in place of `found` and save (call it inside the lock)."""
    if _to_min(ev["end"]) <= _to_min(ev["start"]):
        return "Error: the end time must be after the start time."
    if not ev.get("days") and not ev.get("date"):
        return "Error: a one-off event needs a date."
    problem = "" if same_time else _conflict(data, ev, ignore=ev["id"], skip_tasks=True)
    if problem:
        return f"Error: that {problem}"
    covered = [c for c in _task_overlaps(data, ev) if c["id"] != ev["id"]]
    if found.get("task") or covered:
        after = copy.deepcopy(data)
        after["events"] = [e for e in after["events"] if e["id"] != ev["id"]
                           and e["id"] not in {c["id"] for c in covered}]
        moved_ev = dict(ev)
        moved_ev.pop("auto", None)
        after["events"].append(moved_ev)
        if found.get("task") and date.fromisoformat(ev.get("date") or "9999-12-31") > \
                date.fromisoformat(next((t["due"] for t in data.get("tasks", []) if t["id"] == found["task"]),
                                        "9999-12-31")):
            after["events"].remove(moved_ev)       # work after the due date does not count
        refused = tasks.guard(data, after, "move task time", found["title"])
        if refused:
            return refused
        for c in covered:
            data["events"].remove(c)
    if found.get("kind") == "fixed" and not permission.ask(
        "change a fixed event", found["title"], f"now: {_describe(found)}\nnew: {_describe(ev)}"
    ):
        return f"Change cancelled: you declined to change {found['title']}."
    found.clear()
    found.update(ev)
    found.pop("auto", None)      # a hand-edited event is no longer replanned
    moved = tasks.replan_after_change(data) if (found.get("task") or covered) else ""
    _save(data)
    return f"Updated: {_describe(ev)}" + (f" {moved}" if moved else "")


# --- one day of a repeating event ---------------------------------------------------
# The repeating event keeps a list of dates it skips ("skip"). A day that is changed, not cancelled, also gets a
# normal one-off event with "of" (the repeating event's id) and "of_date" (the day it replaces).
def _occurrence(data: dict, event_id: str, day) -> tuple[dict, date]:
    """The repeating event and the day, checked. ValueError with a message for the user when it doesn't fit."""
    when = _to_date(day)
    found = _find(data, event_id)
    if not isinstance(found, dict):
        raise ValueError(f"no single event matches '{event_id}'. Use list_schedule to see ids.")
    if not found.get("days"):
        raise ValueError(f"{found['title']} doesn't repeat.")
    if not _shows(data, found, when):
        raise ValueError(f"{found['title']} isn't on {_pretty_day(when)}.")
    return found, when


def _replacements(data: dict, event_id: str, day: str = "") -> list[dict]:
    return [e for e in data["events"] if e.get("of") == event_id and (not day or e.get("of_date") == day)]


def skip_day(event_id: str, day: str) -> str:
    """Cancel a repeating event on one day only."""
    try:
        with _lock:
            data = _load()
            found, when = _occurrence(data, event_id, day)
            if found.get("kind") == "fixed" and not permission.ask(
                "skip one day of a fixed event", found["title"], f"only {_pretty_day(when)}; it still repeats after that"
            ):
                return f"Change cancelled: you declined to skip {found['title']}."
            found["skip"] = sorted({*found.get("skip", []), when.isoformat()})
            _save(data)
        return f"Skipped {found['title']} on {_pretty_day(when)} only. It still repeats on the other days."
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def change_day(event_id: str, day: str, title: str = "", date: str = "",          # noqa: A002
               start: str = "", end: str = "") -> str:
    """Change a repeating event on one day only (another time, or moved to another day)."""
    try:
        with _lock:
            data = _load()
            found, when = _occurrence(data, event_id, day)
            one = {k: copy.deepcopy(v) for k, v in found.items() if k not in ("days", "until", "skip", "auto")}
            one.update({"id": _new_id(data), "date": when.isoformat(), "of": found["id"], "of_date": when.isoformat()})
            ev = dict(one)
            if title:
                ev["title"] = " ".join(str(title).split())
            if date:
                ev["date"] = _to_date(date).isoformat()
            if start:
                ev["start"] = _hhmm(_to_min(start))
            if end:
                ev["end"] = _hhmm(_to_min(end))
            if ev == one:
                return "Error: nothing to change on that day."
            found["skip"] = sorted({*found.get("skip", []), when.isoformat()})
            data["events"].append(one)              # first as it was, then changed: the usual checks apply
            return _change(data, one, ev)
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def restore_day(event_id: str, day: str) -> str:
    """Undo skip_day / change_day: that day is like every other week again."""
    try:
        with _lock:
            data = _load()
            when = _to_date(day)
            found = _find(data, event_id)
            if not isinstance(found, dict) or when.isoformat() not in found.get("skip", []):
                return f"Error: nothing was skipped on {_pretty_day(when)}."
            for e in _replacements(data, found["id"], when.isoformat()):
                data["events"].remove(e)
            found["skip"] = [d for d in found["skip"] if d != when.isoformat()]
            if not found["skip"]:
                del found["skip"]
            if not _applies(found, when):           # its days were changed since then
                _save(data)
                return f"{found['title']} no longer repeats on that day, so there is nothing to put back."
            one = {"id": found["id"], "title": found["title"], "date": when.isoformat(),
                   "start": found["start"], "end": found["end"]}
            problem = _conflict(data, one, ignore=found["id"], skip_tasks=True)
            if problem:
                return f"Error: that {problem}"
            covered = _task_overlaps(data, one)
            if covered:
                after = copy.deepcopy(data)
                after["events"] = [e for e in after["events"] if e["id"] not in {c["id"] for c in covered}]
                refused = tasks.guard(data, after, "put an event back over task time", found["title"])
                if refused:
                    return refused
            if found.get("kind") == "fixed" and not permission.ask(
                "put back one day of a fixed event", found["title"], f"{_pretty_day(when)}, at its usual time"
            ):
                return f"Change cancelled: {found['title']} stays off on {_pretty_day(when)}."
            for c in covered:
                data["events"].remove(c)
            moved = tasks.replan_after_change(data) if covered else ""
            _save(data)
        return f"{found['title']} is back on {_pretty_day(when)}." + (f" {moved}" if moved else "")
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def find_repeats(name: str, ranges: list, start: int | None = None, back: bool = False) -> list[tuple[str, str, str]]:
    """Which days of which repeating events does 'robotics (at 4) on Wednesday' mean? -> [(id, title, YYYY-MM-DD)].
    No day said: the next time it happens (back=True: the next day it was skipped)."""
    data = _load()
    today, now_min = tasks._now()
    if ranges:
        days = [date.fromisoformat(a) + timedelta(days=i) for a, b in ranges
                for i in range(min(31, (date.fromisoformat(b) - date.fromisoformat(a)).days + 1))]
    else:
        days = [today + timedelta(days=i) for i in range(60 if back else 14)]
    out = []
    for ev in data["events"]:
        if not ev.get("days") or (name and not _name_matches(name, ev["title"])) or not (name or start is not None):
            continue
        if start is not None and _to_min(ev["start"]) != start:
            continue
        for day in days:
            fits = day.isoformat() in ev.get("skip", []) if back else _shows(data, ev, day)
            if not fits or (not ranges and day == today and _to_min(ev["end"]) <= now_min):
                continue
            out.append((ev["id"], ev["title"], day.isoformat()))
            if not ranges:
                break
    return out


def update_event(
    event_id: str,
    title: str = "",
    date: str = "",          # noqa: A002
    start: str = "",
    end: str = "",
    repeat_days: str = "",
    until: str = "",
    only_on: str = "",
) -> str:
    """Change an event (id from list_schedule, or its exact title). Only pass what changes. only_on = just that day
    of a repeating event."""
    try:
        if (only_on or date) and not repeat_days and not until and _repeats(event_id):
            if not only_on:                     # "robotics is 6 to 7 this Wednesday": a day means just that day
                with _lock:
                    data = _load()
                    found, when = _find(data, event_id), _to_date(date)
                    if not _shows(data, found, when):
                        return (f"Error: {found['title']} repeats every {','.join(found['days'])} and isn't on "
                                f"{_pretty_day(when)}. To move one day there, give only_on = the day that moves. "
                                "To change every week, give repeat_days.")
                only_on = when.isoformat()
            return change_day(event_id, only_on, title=title, date=date, start=start, end=end)
        with _lock:
            data = _load()
            found = _find(data, event_id)
            if found is None:
                return f"Error: no event with id or title '{event_id}'. Use list_schedule to see ids."
            if isinstance(found, list):
                ids = ", ".join(f"{e['title']} [{e['id']}]" for e in found)
                return f"Error: several events match; use one of these ids: {ids}"
            ev = copy.deepcopy(found)
            if title:
                ev["title"] = " ".join(str(title).split())
            if start:
                ev["start"] = _hhmm(_to_min(start))
            if end:
                ev["end"] = _hhmm(_to_min(end))
            if repeat_days:
                ev["days"] = _to_days(repeat_days)
            if date:
                ev["date"] = _to_date(date).isoformat()
            if until:
                ev["until"] = _to_date(until).isoformat()
            return _change(data, found, ev)
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def _repeats(event_id: str) -> bool:
    found = _find(_load(), event_id)
    return isinstance(found, dict) and bool(found.get("days"))


EVERY_WEEK = ("all", "every week", "always")


def settle_day(tool: str, arguments: dict, user_text: str) -> tuple[dict, str]:
    """The model often leaves out which day of a repeating event is meant, so take it from the user's own words.
    -> (arguments, "") or (arguments, a question for the user) when deleting and the words don't say."""
    from .parsers import one_day_or_all
    event_id = str(arguments.get("event_id", ""))
    if tool not in ("update_event", "delete_event") or not _repeats(event_id):
        return arguments, ""
    data = _load()
    found, said, given = _find(data, event_id), one_day_or_all(user_text), str(arguments.get("only_on") or "").strip()
    one_day = said if said not in ("", "all") and _shows(data, found, date.fromisoformat(said)) else ""
    if tool == "update_event":
        if one_day and not given and not any(arguments.get(k) for k in ("date", "repeat_days", "until")):
            return {**arguments, "only_on": one_day}, ""
        return arguments, ""
    if one_day and (not given or given.lower() in EVERY_WEEK):
        return {**arguments, "only_on": one_day}, ""
    if said == "all" and not given:
        return {**arguments, "only_on": "all"}, ""
    if not given or given.lower() in EVERY_WEEK and said != "all":
        names = {"MO": "Monday", "TU": "Tuesday", "WE": "Wednesday", "TH": "Thursday", "FR": "Friday", "SA": "Saturday", "SU": "Sunday"}
        days = " and ".join(names[d] for d in found["days"]) if len(found["days"]) < 3 else "week, on several days"
        return arguments, (f"{found['title']} repeats every {days}. Say \"skip {found['title']} on\" and the day for "
                           f"just one day, or \"delete {found['title']} every week\" to remove it for good.")
    return arguments, ""


_MOVE = re.compile(r"\b(?:move|shift|resched\w*|push|bump|postpone|delay|change|switch)\b", re.I)
_ADDS = re.compile(r"\b(?:add|put|create|new(?!\s+(?:time|date|day|slot))|another|also|extra|book|set\s+up)\b", re.I)
_SAYS_END = re.compile(r"\b(?:until|till|ending|ends?)\b|\d\s*(?:[ap]\.?m\.?)?\s*(?:-|–|to)\s*\d", re.I)


def _same_thing(name: str, title: str) -> bool:
    """Like _name_matches, but 'dentist appointment' is also 'Dentist visit'."""
    plain = {"appointment", "visit", "meeting", "session", "event", "block", "time", "my", "the", "a"}
    a, b = (set(re.findall(r"[a-z0-9]+", t.lower())) - plain for t in (name, title))
    return (a <= b or b <= a) if a and b else _name_matches(name, title)


def _moved_by(words: str) -> int:
    """"Push it back an hour" -> 60, "30 minutes earlier" -> -30, 0 when the words don't say."""
    m = re.search(r"\b(half\s+an|an?|one|two|three|\d+)\s+(hours?|minutes?|mins?)\b", words, re.I)
    later = re.search(r"\b(?:back|later|delay|postpone)\b", words, re.I)
    earlier = re.search(r"\bearlier\b", words, re.I)
    if not m or bool(later) == bool(earlier) or re.search(r"\b(?:to|at)\s+\d", words, re.I):
        return 0
    n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}.get(m.group(1).lower())
    if m.group(1).lower().startswith("half"):
        minutes = 30
    else:
        minutes = (n or int(m.group(1))) * (60 if m.group(2).lower().startswith("h") else 1)
    return minutes if later else -minutes


def settle_move(tool: str, arguments: dict, user_text: str) -> tuple[str, dict, str]:
    """"Move my dentist visit to 5" is about an event that is already there. Smaller models call add_event and leave
    two of them, or make up its name, day or length (seen with Qwen2.5 7B, 2026-12-25). -> (tool, arguments, a
    question for the user or "")."""
    from .parsers import _date_ranges
    same = (tool, arguments, "")
    words = str(user_text or "")
    moving = bool(_MOVE.search(words)) and not _ADDS.search(words)
    if tool not in ("add_event", "update_event") or (tool == "add_event" and not moving):
        return same
    data, today, dates = _load(), date.today().isoformat(), _date_ranges(words)
    ev = _find(data, str(arguments.get("event_id") or "")) if tool == "update_event" else None
    if not isinstance(ev, dict):
        name = str(arguments.get("event_id" if tool == "update_event" else "title") or "")
        found = [e for e in data["events"] if _same_thing(name, e["title"])
                 and (e.get("until", "9999") if e.get("days") else e.get("date", "")) >= today]
        if len(found) > 1:              # the day they named may say which one
            found = [e for e in found if e.get("date") in {d[0] for d in dates}] or found
        if not found:
            return same
        if len(found) > 1:
            names = " or ".join(f"{e['title']} ({_describe_when(e)})" for e in found[:4])
            return tool, arguments, f"Which one do you mean: {names}?"
        ev = found[0]
    keep = ("date", "start", "end") if tool == "add_event" else tuple(arguments)
    change = {**{k: arguments[k] for k in keep if arguments.get(k)}, "event_id": ev["id"]}
    if not moving:
        return "update_event", change, ""
    if not ev.get("days") and not dates and not re.search(r"\b(?:days?|weeks?|months?|date)\b", words, re.I):
        change.pop("date", None)        # no day in the words: the model made it up
    named = {d for pair in dates for d in pair} - {ev.get("date")}
    if not ev.get("days") and len(named) == 1:  # "to Saturday": count the days here, the model may get Wednesday
        day = named.pop()
        try:
            given = _to_date(change["date"]) if change.get("date") else None
        except ValueError:
            given = None
        later = given and given > date.fromisoformat(day) and given.weekday() == date.fromisoformat(day).weekday()
        if not (later and re.search(r"\b(?:next|after|following)\b", words, re.I)):
            change["date"] = day
    old_start, length = _to_min(ev["start"]), _to_min(ev["end"]) - _to_min(ev["start"])
    by = _moved_by(words)
    try:
        start = old_start + by if by else _to_min(change["start"]) if change.get("start") else None
    except ValueError:
        return "update_event", change, ""       # update_event explains what is wrong with the time
    says_length = _SAYS_END.search(words) or (not by and re.search(r"\b(?:hours?|minutes?|mins?)\b", words, re.I))
    if start is not None and 0 <= start < 24 * 60:
        change["start"] = _hhmm(start)
        if not (says_length and change.get("end")) and start + length < 24 * 60:
            change["end"] = _hhmm(start + length)       # it stays as long as it was
    elif not says_length:
        change.pop("end", None)
    return "update_event", change, ""


def moved_reply(arguments: dict, result: str, user_text: str) -> str:
    """What to say after a simple move, with the day and time from the schedule (the model said "today" for next
    Friday). "" when the model should answer: more was asked, nothing changed, or there is more to tell."""
    words = str(user_text or "")
    if not result.startswith("Updated: ") or not result.endswith("]") or not _MOVE.search(words) \
            or re.search(r"\b(?:and|then|also)\b|\?\s*\S", words, re.I):
        return ""
    ev = _find(_load(), str(arguments.get("event_id") or ""))
    if not isinstance(ev, dict) or ev.get("days"):
        return ""
    return (f"Done. {ev['title']} is now {_pretty_day(date.fromisoformat(ev['date']))}, "
            f"{_fmt(_to_min(ev['start']))} to {_fmt(_to_min(ev['end']))}.")


def _describe_when(ev: dict) -> str:
    day = "every " + ", ".join(ev["days"]) if ev.get("days") else _pretty_day(date.fromisoformat(ev["date"]))
    return f"{day}, {_fmt(_to_min(ev['start']))}"


def delete_event_tool(event_id: str, only_on: str = "") -> str:
    """delete_event for the model: it must say which day of a repeating event, or "all". Without this check
    "take robotics off this Wednesday" deleted it for every week (seen with the real model, 2026-12-25)."""
    try:
        if not str(only_on or "").strip() and _repeats(event_id):
            found = _find(_load(), event_id)
            return (f"Error: {found['title']} repeats every {','.join(found['days'])}; nothing was deleted yet. Call "
                    "delete_event again with only_on = the one day the user means (YYYY-MM-DD), or only_on = \"all\" "
                    "only if the user wants it gone for every week. If that isn't clear, ask the user.")
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"
    return delete_event(event_id, only_on)


def delete_event(event_id: str, only_on: str = "") -> str:
    """Delete an event by id (from list_schedule) or exact title. only_on = just that day of a repeating event."""
    try:
        if only_on and str(only_on).strip().lower() not in EVERY_WEEK and _repeats(event_id):
            return skip_day(event_id, only_on)
        with _lock:
            data = _load()
            found = _find(data, event_id)
            if found is None:
                return f"Error: no event with id or title '{event_id}'. Use list_schedule to see ids."
            if isinstance(found, list):
                ids = ", ".join(f"{e['title']} [{e['id']}]" for e in found)
                return f"Error: several events match; use one of these ids: {ids}"
            if found.get("kind") == "fixed" and not permission.ask(
                "delete a fixed event", found["title"], _describe(found)
            ):
                return f"Deletion cancelled: you declined to delete {found['title']}."
            if found.get("task"):
                after = copy.deepcopy(data)
                after["events"] = [e for e in after["events"] if e["id"] != found["id"]]
                refused = tasks.guard(data, after, "remove task time", found["title"])
                if refused:
                    return refused
                tasks.block_slot(data, found)         # never plan it back into the same slot
            data["events"].remove(found)
            for e in _replacements(data, found["id"]):         # its changed days go with it, past ones stay
                if e["date"] >= date.today().isoformat():
                    data["events"].remove(e)
            moved = tasks.replan_after_change(data) if found.get("task") else ""
            _save(data)
        return f"Deleted event: {_describe(found)}" + (f" {moved}" if moved else "")
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def _name_matches(name: str, title: str) -> bool:
    """'time block' matches 'Time'; 'physics' matches 'Physics review'; 'the dentist' matches 'Dentist'."""
    want = set(re.findall(r"[a-z0-9]+", name.lower())) - {"block", "session", "time"} or set(re.findall(r"[a-z0-9]+", name.lower()))
    have = set(re.findall(r"[a-z0-9]+", title.lower()))
    return bool(want) and (want <= have or have <= set(re.findall(r"[a-z0-9]+", name.lower())))


def remove_described(name: str = "", start: int | None = None, end: int | None = None, day: str = "today",
                     every_week: bool = False, delete=None) -> str | None:
    """Remove the one event the user described by name and/or time on a day ('remove the time block from
    6pm - 7pm'). A reply for the user, or None when nothing on that day fits (the model can try then)."""
    try:
        when = _to_date(day)
    except Exception:
        return None
    data = _load()
    on_day = [ev for ev in data["events"] if _shows(data, ev, when)]
    protected = [ev for ev in data["protected"] if _shows(data, ev, when)]

    def by_time(evs):
        if start is None:
            return evs
        if end is None:
            return [ev for ev in evs if _to_min(ev["start"]) == start or _to_min(ev["start"]) <= start < _to_min(ev["end"])]
        exact = [ev for ev in evs if _to_min(ev["start"]) == start and _to_min(ev["end"]) == end]
        return exact or [ev for ev in evs if _to_min(ev["start"]) < end and start < _to_min(ev["end"])]

    found = by_time(on_day)
    if name:
        named = [ev for ev in found if _name_matches(name, ev["title"])]
        if named or start is None:
            found = named
    if not found:
        blocked = [ev for ev in by_time(protected) if not name or _name_matches(name, ev["title"])]
        if blocked and start is not None:
            return (f"{blocked[0]['title']} is protected time, not an event, so I can't remove it.")
        if start is not None:
            return f"There is nothing on your schedule at {_fmt(start)} on {_pretty_day(when)}."
        return None
    if len(found) > 1:
        names = " or ".join(f"{ev['title']} ({_fmt(_to_min(ev['start']))}-{_fmt(_to_min(ev['end']))})" for ev in found[:4])
        return f"Which one should I remove: {names}?"
    ev = found[0]
    if ev.get("days") and not every_week:
        days = ", ".join(ev["days"])
        return (f"{ev['title']} repeats every week ({days}). To remove it for good, say "
                f"\"delete {ev['title']} every week\". For just one day, say \"skip {ev['title']} on\" and the day.")
    result = (delete or delete_event)(event_id=ev["id"], only_on="all" if ev.get("days") else "")
    return result


def _anchor_event(data: dict, day: date, name: str) -> tuple[int, int] | None:
    """(start, end) in minutes of the event on this day whose title matches name."""
    name = name.strip().lower()
    for ev in data["protected"] + data["events"]:
        title = str(ev.get("title", "")).strip().lower()
        if title and (name in title or title in name) and _shows(data, ev, day):
            return _to_min(ev["start"]), _to_min(ev["end"])
    return None


def place_event(
    title: str = "",
    minutes: int = 60,
    count: int = 1,
    titles: str = "",
    day: str = "",
    after: str = "",
    before: str = "",
    within: str = "this week",
) -> str:
    """Add flexible event(s) and choose the time yourself. Use this when the user does not
    give a clock time ("add 2 hours of test prep, one for math and one for chem, place it
    how you see fit"). title + minutes + count makes count sessions of that length; titles
    ("Math test prep;Chem test prep") makes one session per title. day = a weekday, date, today
    or tomorrow (default: spread over the rest of this week, falling back to next week).
    after / before = the name of an event to sit right after or before (e.g. 'club', 'dinner')."""
    try:
        data = _load()
        names = [" ".join(p.split()) for p in re.split(r"[;|,]", str(titles or "")) if p.strip()]
        if not names:
            base = " ".join(str(title).split())
            if not base:
                return "Error: the event needs a title."
            try:
                n = max(1, min(int(count or 1), 14))
            except (TypeError, ValueError):
                n = 1
            names = [base] * n
        try:
            length = int(float(minutes or 60))
        except (TypeError, ValueError):
            length = 60
        if not 15 <= length <= 12 * 60:
            return "Error: a session must be between 15 minutes and 12 hours."

        today = date.today()
        now = datetime.now()
        now_min = math.ceil((now.hour * 60 + now.minute) / 15) * 15
        windows = data["settings"]["study_window"]
        after, before = str(after or "").strip(), str(before or "").strip()

        if str(day or "").strip():
            first = _to_date(day)
            if first < today:
                return f"Error: {_pretty_day(first)} has already passed."
            phases = [[first]]
        else:
            start = _week_start(today)
            this_week = [d for d in (start + timedelta(days=i) for i in range(7)) if d >= today]
            next_start = start + timedelta(days=7)
            if "next" in str(within).lower():
                phases = [[next_start + timedelta(days=i) for i in range(7)]]
            else:
                phases = [this_week, [next_start + timedelta(days=i) for i in range(7)]]

        used: dict[date, int] = {}
        placed: list[str] = []
        seen_anchor = not (after or before)

        def try_day(d: date, name: str) -> tuple[int, int] | None:
            nonlocal seen_anchor
            key = "weekend" if (d.weekday() >= 5 or _off(data, d)) else "weekday"
            lo, hi = (_to_min(x) for x in windows[key])
            if d == today:
                lo = max(lo, now_min)
            if after or before:
                spot = _anchor_event(data, d, after or before)
                if not spot:
                    return None
                seen_anchor = True
                if after:
                    lo = max(spot[1], now_min if d == today else 0)
                    hi = max(hi, lo + length)
                else:
                    hi = min(hi, spot[0]) if spot[0] > lo else spot[0]
            gaps = [(a, b) for a, b in _free(data, d, lo, hi) if b - a >= length]
            if not gaps:
                return None
            if before and not after:
                b = gaps[-1][1]
                return b - length, b                  # right before the anchor
            a = gaps[0][0]
            return a, a + length

        with _lock:
            for name in names:
                done = None
                for days in phases:
                    for d in sorted(days, key=lambda x: (used.get(x, 0), x)):
                        slot = try_day(d, name)
                        if slot:
                            done = (d, slot)
                            break
                    if done:
                        break
                if not done:
                    if not seen_anchor:
                        return f"Error: I could not find '{after or before}' on those days."
                    hint = _suggest(data, phases[0][0], length) if len(phases) == 1 else ""
                    return ("Error: " + (f"placed {'; '.join(placed)}, but " if placed else "")
                            + f"there is no free {length}-minute gap for {name}. {hint}").strip()
                d, (a, b) = done
                data["events"].append({"id": _new_id(data), "title": name, "kind": "flexible",
                                       "date": d.isoformat(), "start": _hhmm(a), "end": _hhmm(b)})
                used[d] = used.get(d, 0) + 1
                placed.append(f"{name} on {_pretty_day(d)}, {_fmt(a)}-{_fmt(b)}")
            _save(data)
        return "Placed " + "; ".join(placed)
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"


def clear_day(start_date: str, end_date: str = "", what: str = "") -> str:
    """Remove the flexible events (homework, study sessions, test prep...) from a day or a range,
    and stop plan_week from putting those goals back on those days. what = names to clear, separated
    by ';' (e.g. 'homework;physics;test prep'); empty = everything flexible. Fixed commitments
    (school, club, gym) are never touched."""
    try:
        data = _load()
        first = _to_date(start_date)
        last = _to_date(end_date) if end_date else first
    except (ValueError, RuntimeError) as exc:
        return f"Error: {exc}"
    if last < first:
        first, last = last, first
    if (last - first).days > 31:
        return "Error: I can clear at most 31 days at once."
    names = [" ".join(n.lower().split()) for n in re.split(r"[;|,]", str(what or "")) if n.strip()]
    span = _pretty_day(first) + (f" to {_pretty_day(last)}" if last != first else "")
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    iso = {d.isoformat() for d in days}

    def wanted(title: str) -> bool:
        t = title.lower()
        return not names or any(n in t or t in n for n in names)

    with _lock:
        hit = [ev for ev in data["events"]
               if ev.get("kind") != "fixed" and ev.get("date") in iso and not ev.get("days") and wanted(ev["title"])]
        goals = [g for g in data["goals"] if wanted(g["title"])]
        task_hits = [t for t in data.get("tasks", []) if t.get("status", "open") == "open" and wanted(t["title"])]
        if not hit and not goals and not task_hits:
            return f"There is nothing to clear on {span}."
        today = date.today()

        def skip(items: list[dict]) -> None:
            for g in items:
                keep = [d for d in g.get("skip_dates", []) if date.fromisoformat(d) >= today - timedelta(days=7)]
                g["skip_dates"] = sorted(set(keep) | {d for d in iso if date.fromisoformat(d) >= today})

        impact_ask, impact = False, ""
        if any(ev.get("task") for ev in hit) or task_hits:
            after = copy.deepcopy(data)
            gone = {ev["id"] for ev in hit}
            after["events"] = [e for e in after["events"] if e["id"] not in gone]
            skip([t for t in after.get("tasks", []) if t["id"] in {x["id"] for x in task_hits}])
            impact_ask, impact = tasks.check_change(data, after, "clear a day")
        if not names and not permission.ask("clear everything flexible", span,
                                            f"{len(hit)} events will be removed and goals will skip these days."
                                            + (f" {impact}" if impact else "")):
            return "The user declined this time, so nothing changed. If they ask again, call clear_day again."
        if names and impact_ask and not permission.ask("clear task time", span, impact + " Still go ahead?"):
            return "The user declined this time, so nothing changed. If they ask again, call clear_day again."
        for ev in hit:
            data["events"].remove(ev)
        skip(goals)
        skip(task_hits)
        moved = tasks.replan_after_change(data) if (task_hits or any(ev.get("task") for ev in hit)) else ""
        _save(data)
    titles = []
    for ev in sorted(hit, key=lambda e: (e["date"], e["start"])):
        if ev["title"] not in titles:
            titles.append(ev["title"])
    removed = f"{len(hit)} session{'s' if len(hit) != 1 else ''} ({', '.join(titles)})" if hit else ""
    kept = sorted({ev["title"] for d in days for ev in data["events"]
                   if ev.get("kind") == "fixed" and _shows(data, ev, d)})
    out = f"Cleared {span}: " + (removed or "no events were placed") + "."
    if goals:
        out += " Goals skip these days: " + ", ".join(g["title"] for g in goals) + "."
    if kept:
        out += " Left alone: " + ", ".join(kept) + "."
    if moved:
        out += " " + moved
    return out


def when_is(name: str, days_ahead: int = 60) -> str | None:
    """'bio quiz' -> when it is: a task's deadline and/or the next matching events (not study sessions).
    None if nothing in the tasks or the next days_ahead days matches."""
    name = " ".join(str(name or "").split())
    if not name:
        return None
    data = _load()
    today, now_min = tasks._now()
    found = []
    for t in tasks._find(data, name):
        found.append(f"{t['title']} is due {tasks._due_label(t, today)}")
    for i in range(days_ahead + 1):
        day = today + timedelta(days=i)
        for ev in sorted((ev for ev in data["events"] if not ev.get("task") and _shows(data, ev, day)),
                         key=lambda ev: _to_min(ev["start"])):
            if i == 0 and _to_min(ev["end"]) <= now_min:
                continue
            if _name_matches(name, ev["title"]):
                word = "today" if i == 0 else "tomorrow" if i == 1 else _pretty_day(day)
                found.append(f"{ev['title']} is {word} at {_fmt(_to_min(ev['start']))}")
                break
        if len(found) >= 3:
            break
    if not found:
        return None
    return "; ".join(found[:3]) + "."

