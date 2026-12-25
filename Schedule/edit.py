"""Changes made by clicking in the SCHEDULE tab: events, tasks and school times.

    apply(change, sure=False) -> {"ok": bool, "text": what to show, "ask": True if it needs a second yes}

change = {"what": "event" | "task", "do": "save" | "delete" | "restore" | "done" | "reopen", "id": "" for a new one, ...fields}
"only": "2026-12-30" on a repeating event = just that day (save changes it, delete skips it, restore undoes both).

It uses the same functions as talking to Iris (events.py, tasks.py), so the same rules hold: nothing overlaps fixed
events or sleep, and taking time away from a task asks first (see permission.clicked). Unlike the voice tools, a form
sends every field, so an empty one means "none": that is how a repeating event becomes a one-off again.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime

from . import events, permission, tasks
from .school import SCHOOL_ID
from .store import _load, _lock, _save
from .timeparse import DAY_CODES, _hhmm, _pretty_day, _to_date, _to_min

MAX_TITLE = 80


def _text(change: dict, key: str) -> str:
    return " ".join(str(change.get(key) or "").split())


def _friendly(result: str) -> str:
    """'Error: that conflicts with Gym ... [a1b2]' -> 'That conflicts with Gym ...'"""
    t = re.sub(r"\s*\[\w+\]", "", result.removeprefix("Error: ")).strip()
    return t[:1].upper() + t[1:]


def _after_id(result: str) -> str:
    """What the schedule functions say after the event itself: where task time moved to."""
    return result.split("]", 1)[1].strip(" .") + "." if result.split("]", 1)[-1].strip(" .") and "]" in result else ""


def _event_fields(change: dict) -> dict:
    title = _text(change, "title")
    if not title:
        raise ValueError("Give it a title.")
    if len(title) > MAX_TITLE:
        raise ValueError(f"Keep the title under {MAX_TITLE} characters.")
    if not _text(change, "start") or not _text(change, "end"):
        raise ValueError("Give it a start and an end time.")
    start, end = _to_min(_text(change, "start")), _to_min(_text(change, "end"))
    if end == 0:
        end = 24 * 60                         # a time box can't say 24:00: midnight as an end is the end of the day
    if end <= start:
        raise ValueError("It has to end after it starts. Events can't go past midnight.")
    picked = change.get("days") or []
    if not isinstance(picked, list):
        raise ValueError("The days must be a list.")
    days = [d for d in DAY_CODES if d in {str(x).upper() for x in picked}]
    day = _to_date(_text(change, "date")).isoformat() if _text(change, "date") else ""
    until = _to_date(_text(change, "until")).isoformat() if days and _text(change, "until") else ""
    if not days and not day:
        raise ValueError("Pick a day, or the weekdays it repeats on.")
    if until and until < (day or date.today().isoformat()):
        raise ValueError("The last day is before it starts.")
    return {"title": title, "kind": "fixed" if change.get("kind") == "fixed" else "flexible",
            "start": _hhmm(start), "end": _hhmm(end), "days": days, "date": day, "until": until}


def _save_event(change: dict) -> tuple[bool, str]:
    new = _event_fields(change)
    if not change.get("id"):
        result = events.add_event(title=new["title"], start=new["start"], end=new["end"], date=new["date"],
                                  repeat_days=",".join(new["days"]), kind=new["kind"], until=new["until"])
        ok = result.startswith("Added")
        return ok, f"Added {new['title']}. {_after_id(result)}".strip() if ok else _friendly(result)
    if _text(change, "only"):
        result = events.change_day(str(change["id"]), _text(change, "only"), title=new["title"], date=new["date"],
                                   start=new["start"], end=new["end"])
        ok = result.startswith("Updated")
        if ok:
            return True, f"Changed {new['title']} for that day only. {_after_id(result)}".strip()
        return ("nothing to change" in result, "Nothing changed.") if "nothing to change" in result else (False, _friendly(result))
    with _lock:
        data = _load()
        found = next((e for e in data["events"] if e.get("id") == str(change["id"])), None)
        if found is None:
            return False, "That event isn't there any more."
        ev = copy.deepcopy(found)
        if found.get("task"):                 # a planned work session: only its place can change
            if not new["date"]:
                return False, "Pick a day."
            ev.update({"date": new["date"], "start": new["start"], "end": new["end"]})
        else:
            if found["id"] == SCHOOL_ID and not new["days"]:
                return False, "School needs at least one school day. To take it off your schedule, press DELETE."
            ev.update({"title": new["title"], "kind": new["kind"], "start": new["start"], "end": new["end"]})
            if new["days"]:                   # it repeats by itself now: no longer a stand-in for one day
                ev.pop("of", None), ev.pop("of_date", None)
            for key in ("days", "date", "until"):
                if new[key]:
                    ev[key] = new[key]
                else:
                    ev.pop(key, None)
        if ev == found:
            return True, "Nothing changed."
        same = all((ev.get(k) or "") == (found.get(k) or "") for k in ("days", "date", "until", "start", "end"))
        result = events._change(data, found, ev, same_time=same)
    ok = result.startswith("Updated")
    return ok, f"Saved {ev['title']}. {_after_id(result)}".strip() if ok else _friendly(result)


def _delete_event(change: dict) -> tuple[bool, str]:
    key = str(change.get("id") or "")
    if _text(change, "only"):
        result = events.skip_day(key, _text(change, "only"))
        return result.startswith("Skipped"), _friendly(result)
    with _lock:
        found = next((e for e in _load()["events"] if e.get("id") == key), None)
        if found is None:
            return False, "That event isn't there any more."
        result = events.delete_event(key)
    ok = result.startswith("Deleted")
    return ok, f"Deleted {found['title']}. {_after_id(result)}".strip() if ok else _friendly(result)


def _restore_event(change: dict) -> tuple[bool, str]:
    result = events.restore_day(str(change.get("id") or ""), _text(change, "only") or "today")
    return not result.startswith(("Error", "Change cancelled")), _friendly(result)


def _task(data: dict, key: str) -> dict | None:
    return next((t for t in data.get("tasks", []) if t.get("id") == key), None)


def _save_task(change: dict) -> tuple[bool, str]:
    title, due, clock = _text(change, "title"), _text(change, "due"), _text(change, "due_time")
    if not title:
        raise ValueError("Give it a title.")
    if len(title) > MAX_TITLE:
        raise ValueError(f"Keep the title under {MAX_TITLE} characters.")
    if not due:
        raise ValueError("When is it due?")
    due_day = _to_date(due)
    try:
        minutes = int(change.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if minutes <= 0:
        raise ValueError("How long will it take? Give it some time.")
    if minutes > 100 * 60:
        raise ValueError("That is over 100 hours. Split it into smaller tasks.")
    clock = _hhmm(_to_min(clock)) if clock else ""
    level = tasks._level(change.get("importance"))
    if not change.get("id"):
        result = tasks.add_task(title=title, due=due, minutes=minutes, importance=level, due_time=clock)
        ok = result.startswith("Added")
        return ok, f"Added {title}. {_after_id(result)}".strip() if ok else _friendly(result)
    with _lock:
        data = _load()
        t = _task(data, str(change["id"]))
        if t is None:
            return False, "That task isn't there any more."
        if due_day < date.today() and due_day.isoformat() != t["due"]:
            return False, f"{_pretty_day(due_day)} has already passed."
        if any(o is not t and o["title"].lower() == title.lower() for o in tasks._open(data)):
            return False, f"There is already an open task called {title}."
        if level != t.get("importance", "normal"):
            t.pop("raised", None)
        t.update({"title": title, "due": due_day.isoformat(), "due_time": clock, "estimate": minutes,
                  "importance": level})
        for ev in tasks._sessions(data, t["id"]):
            ev["title"] = title
        _save(data)
    return True, f"Saved {title}. {tasks.plan_tasks()}".strip()


def _finish_task(change: dict) -> tuple[bool, str]:
    key = str(change.get("id") or "")
    with _lock:
        data = _load()
        t = _task(data, key)
        if t is None:
            return False, "That task isn't there any more."
        if t.get("status") != "done":
            t["done_before"] = int(t.get("done", 0))        # so a wrong click can be undone
            t.update({"status": "done", "done": max(int(t.get("done", 0)), int(t["estimate"])),
                      "finished": datetime.now().isoformat(timespec="seconds")})
            _save(data)
    tasks.plan_tasks()                                       # its future sessions go
    return True, f"{t['title']} is done."


def _reopen_task(change: dict) -> tuple[bool, str]:
    with _lock:
        data = _load()
        t = _task(data, str(change.get("id") or ""))
        if t is None:
            return False, "That task isn't there any more."
        if t["due"] < date.today().isoformat():
            return False, f"{t['title']} was due {_pretty_day(date.fromisoformat(t['due']))}, so it can't be reopened."
        t["done"] = min(int(t.pop("done_before", 0)), int(t["estimate"]) - 1)
        t["status"] = "open"
        t.pop("finished", None)
        _save(data)
    return True, f"{t['title']} is open again. {tasks.plan_tasks()}".strip()


def _delete_task(change: dict) -> tuple[bool, str]:
    key = str(change.get("id") or "")
    with _lock:
        if _task(_load(), key) is None:
            return False, "That task isn't there any more."
        result = tasks.delete_task(key)
    return result.startswith("Removed"), _friendly(result)


_DO = {("event", "save"): _save_event, ("event", "delete"): _delete_event,
       ("event", "restore"): _restore_event,
       ("task", "save"): _save_task, ("task", "delete"): _delete_task,
       ("task", "done"): _finish_task, ("task", "reopen"): _reopen_task}


def apply(change: dict, sure: bool = False) -> dict:
    action = _DO.get((str(change.get("what")), str(change.get("do"))))
    if action is None:
        return {"ok": False, "text": "I don't know that change.", "ask": False}
    try:
        with permission.clicked(sure):
            ok, text = action(change)
    except permission.NeedsYes as exc:
        return {"ok": False, "text": str(exc), "ask": True}
    except (ValueError, RuntimeError) as exc:
        return {"ok": False, "text": _friendly(str(exc)), "ask": False}
    return {"ok": ok, "text": text, "ask": False}
