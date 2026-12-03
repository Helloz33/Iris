"""The weekly briefing: "what's my week look like?", and once on Sunday evening by itself.

Built by Python from the tasks, the schedule, your weekly goals and the Canvas inbox, so every date and number
in it is real (the model is not asked to write it). Short enough to say out loud.

On Sunday evening Iris first plans the week (your goals, like Physics self-study and Test prep, go into free time,
the same as "plan my week"), then gives the briefing with what got planned.

    text(today, unmet)     the briefing (unmet: what "plan my week" couldn't fit)
    plan_and_text(today)   plan the week, then the briefing (the Sunday one)
    due_now(now)           is it time for the Sunday one (and it wasn't given yet this week)?
    mark_given(now)        remember that this week's was given
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

import Config
import paths

DAYS = 7
MAX_ITEMS = 5


def _weekday(d: date, today: date) -> str:
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    return f"{d:%A}"


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _goals_line(data: dict, today: date, end: date, _shows, _to_min) -> str:
    """'Planned for your goals: Physics self-study 2 hours (Monday and Thursday), Test prep 2 hours (...).'
    Weekly goals only (a daily goal like Homework is the same every day)."""
    parts = []
    for goal in [g for g in data.get("goals", []) if g.get("per") == "week"]:
        minutes, days = 0, []
        for i in range((end - today).days + 1):
            day = today + timedelta(days=i)
            here = sum(max(0, _to_min(ev["end"]) - _to_min(ev["start"])) for ev in data.get("events", [])
                       if ev.get("auto") and not ev.get("task") and ev.get("title") == goal["title"]
                       and _shows(data, ev, day))
            if here:
                minutes += here
                days.append(_weekday(day, today))
        if minutes:
            hours = round(minutes / 60 * 2) / 2
            amount = f"{'%g' % hours} hour{'s' if hours != 1 else ''}" if minutes >= 60 else f"{minutes} minutes"
            parts.append(f"{goal['title']} {amount} ({_join(days)})")
        else:
            parts.append(f"{goal['title']} isn't planned yet")
    if not parts:
        return ""
    return "Your goals: " + "; ".join(parts) + "."


def plan_and_text(today: date | None = None) -> str:
    """The Sunday one: plan the week's goals into free time (from Monday on), then the briefing."""
    from Schedule import plan_week
    today = today or date.today()
    unmet = []
    try:
        # From tomorrow on: the briefing comes on Sunday evening, so tonight isn't filled with study time.
        result = str(plan_week(today.isoformat(), from_date=(today + timedelta(days=1)).isoformat()))
        for line in result.splitlines():
            if line.startswith("Could not fit: "):
                unmet = [part.strip() for part in line.removeprefix("Could not fit: ").split(";") if part.strip()]
    except Exception:
        pass
    return text(today, unmet)


def text(today: date | None = None, unmet: list[str] | None = None) -> str:
    from Schedule import store, tasks as task_engine
    from Schedule.rules import _shows
    from Schedule.timeparse import _to_min
    today = today or date.today()
    end = today + timedelta(days=DAYS - 1)
    data = store._load()
    _, now_min = task_engine._now()

    open_tasks = [t for t in data.get("tasks", []) if t.get("status", "open") == "open"]
    due = sorted((t for t in open_tasks if today <= date.fromisoformat(t["due"]) <= end), key=lambda t: t["due"])
    tests = [t for t in due if re.search(r"\b(test|exam|quiz|midterm|final|assessment)s?\b", t["title"], re.I)]
    behind = [t for t in open_tasks if task_engine._remaining(t) > 0
              and task_engine.effective_priority(data, t, today, now_min) == "high"
              and t.get("importance", "normal") != "high"]

    busiest, busiest_min = None, 0
    for i in range(DAYS):
        day = today + timedelta(days=i)
        minutes = sum(max(0, _to_min(ev["end"]) - _to_min(ev["start"]))
                      for ev in data.get("events", []) if _shows(data, ev, day))
        if minutes > busiest_min:
            busiest, busiest_min = day, minutes

    lines = []
    if due:
        shown = [f"{t['title']} {_weekday(date.fromisoformat(t['due']), today)}" for t in due[:MAX_ITEMS]]
        more = f", plus {len(due) - MAX_ITEMS} more" if len(due) > MAX_ITEMS else ""
        lines.append(f"{len(due)} thing{'s are' if len(due) != 1 else ' is'} due this week: {_join(shown)}{more}.")
    if tests:
        lines.append(f"{'Tests and quizzes' if len(tests) != 1 else 'Test or quiz'}: "
                     + _join([t['title'] for t in tests[:3]]) + ".")
    if busiest and busiest_min >= 60:
        hours = round(busiest_min / 60 * 2) / 2
        lines.append(f"Your busiest day is {_weekday(busiest, today)}, with about "
                     f"{('%g' % hours)} hour{'s' if hours != 1 else ''} scheduled.")
    goal_line = _goals_line(data, today, end, _shows, _to_min)
    if goal_line:
        lines.append(goal_line)
    if unmet:
        lines.append("I couldn't fit everything: " + _join(unmet[:3]) + ".")
    if behind:
        lines.append(_join([t["title"] for t in behind[:2]]) + (" is" if len(behind) == 1 else " are")
                     + " getting urgent, so start early.")
    try:
        from Tools import canvas
        waiting = len(canvas.inbox()) if canvas.configured() else 0
    except Exception:
        waiting = 0
    if waiting:
        lines.append(f"{waiting} thing{'s' if waiting != 1 else ''} from Canvas {'are' if waiting != 1 else 'is'} "
                     "waiting for a yes or no. Say \"check Canvas\".")
    if not lines:
        return "Your week looks clear: nothing due and nothing big scheduled."
    return "Here's your week. " + " ".join(lines)


# --- the Sunday-evening one ---------------------------------------------------------------------------
def _file():
    return paths.SCHEDULE_DIR / "briefing.json"


def _last() -> str:
    try:
        return str(json.loads(_file().read_text(encoding="utf-8")).get("last", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def weekly_briefing() -> str:
    """The model's tool: the weekly briefing."""
    try:
        return text()
    except Exception:
        return "Error: The briefing couldn't be put together just now."


def due_now(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    if now.weekday() != Config.BRIEFING_WEEKDAY or now.hour < Config.BRIEFING_HOUR:
        return False
    return _last() != now.date().isoformat()


def mark_given(now: datetime | None = None) -> None:
    now = now or datetime.now()
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last": now.date().isoformat()}), encoding="utf-8")
