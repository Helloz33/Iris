"""Direct paths: common requests (timers, reminders, adding / placing / clearing events, days off,
homework, renames) are understood by rules and run straight away, without the model. They are
fast and always reliable; anything they do not recognise goes to the model as usual."""
from __future__ import annotations

import re

import Config
import Llm
import Memory
import Strings
import Personality
from Schedule import (
    day_summary,
    find_repeats,
    find_rename_target,
    is_confirmation,
    parse_add_request,
    parse_clear_request,
    parse_day_off_request,
    parse_homework_request,
    parse_note_request,
    parse_place_request,
    parse_remove_event,
    parse_skip_request,
    parse_task_request,
    parse_timer_request,
    remove_described,
    sounds_like_add,
)
from ToolSchemas import FUNCTIONS
from Tools.opener import parse_open_request
from Tools.weather import parse_weather_request

PERSONA_ON_WRITES = True   # one extra short model call so write results sound in character


def _quick_schedule(user_text: str) -> str | None:
    """Plain 'add ... at 3 pm' requests are handled directly (see parse_add_request)."""
    try:
        previous = next((m["content"] for m in reversed(Memory.history.messages())
                         if m.get("role") == "user"), "")
    except Exception:
        previous = ""
    task = _quick_tasks(user_text, previous)
    if task:
        return task
    noted = _quick_notes(user_text)
    if noted:
        return noted
    off = _quick_dayoff(user_text, previous)
    if off:
        return off
    skipped = _quick_skip(user_text)
    if skipped:
        return skipped
    cleared = _quick_clear(user_text)
    if cleared:
        return cleared
    placed = _quick_place(user_text)
    if placed:
        return placed
    removed = _quick_remove(user_text)
    if removed:
        return removed
    try:
        args = parse_add_request(user_text, previous)
    except Exception:
        return None
    if not args:
        other = _quick_homework(user_text) or _quick_rename(user_text)
        if other:
            return other
        if sounds_like_add(user_text):
            return ("I could not make out the time. Say it in one go, for example: "
                    "add a study session from 6:10 to 6:40 PM.")
        return None
    result = FUNCTIONS["add_event"](**args)
    if not isinstance(result, str):
        return None
    if result.startswith("Added"):
        return phrase(result)
    if result.startswith("Error: that conflicts with " + args["title"]):
        return Strings.already_scheduled(args["title"])
    return "I could not add that. " + result.removeprefix("Error: ")


_TEST_WORDS = re.compile(r"\b(test|exam|quiz|midterm|final)s?\b", re.I)


def _no_ids(text: str) -> str:
    return re.sub(r"\s*\[[0-9a-f]{4}\]", "", text)


def _quick_tasks(user_text: str, previous: str = "") -> str | None:
    """'I have a history essay due Friday, it'll take about 4 hours', 'what's due this week?',
    'I did 45 minutes of the essay', 'the essay is done' -> tasks with deadlines, handled directly."""
    from Schedule import tasks as task_engine
    try:
        parsed = parse_task_request(user_text, previous)
    except Exception:
        return None
    if not parsed:
        return None
    action = parsed["action"]
    if action == "add":
        if not parsed["minutes"]:
            name = parsed["title"].lower()
            if _TEST_WORDS.search(name):
                return f"How many hours of studying do you want for the {name}?"
            return f"How long do you think the {name} will take?"
        result = str(FUNCTIONS["add_task"](title=parsed["title"], due=parsed["due"], minutes=parsed["minutes"],
                                           importance=parsed["importance"], due_time=parsed["due_time"]))
        if not result.startswith("Added task"):
            return "I could not add that task. " + result.removeprefix("Error: ")
        task_id = re.search(r"\[([0-9a-f]{4})\]", result).group(1)
        head = _no_ids(result.split(". ")[0]).replace("Added task: ", "Added ") + "."
        warnings = [s.strip() for s in re.split(r"(?<=\.)\s+", result)
                    if any(k in s for k in ("does not fit", "only fits", "Moved to make room"))
                    or ("treating it" in s and s.startswith(parsed["title"]))]
        return " ".join([head, task_engine.spoken_plan(task_id)] + warnings)
    if action in ("list", "left"):
        result = _no_ids(str(FUNCTIONS["list_tasks"]()))
        if action == "left":
            want = [w for w in re.findall(r"[a-z0-9]+", parsed["task"].lower()) if w not in ("the", "my")]
            parts = [p for p in result.split("; ") if all(w in p.split(":")[0].lower() for w in want)]
            result = parts[0] if parts else result
        return result
    if action == "done":
        result = str(FUNCTIONS["log_task_progress"](task=parsed["task"], done=True))
    elif action == "progress":
        result = str(FUNCTIONS["log_task_progress"](task=parsed["task"], minutes=parsed["minutes"]))
    elif action == "priority":
        result = str(FUNCTIONS["update_task"](task=parsed["task"], importance=parsed["importance"]))
    else:
        result = str(FUNCTIONS["delete_task"](task=parsed["task"]))
    if result.startswith("Error: "):
        return "I could not do that. " + _no_ids(result.removeprefix("Error: "))
    return _no_ids(result)


def _quick_timer(user_text: str) -> str | None:
    """'set a 25 minute timer', 'cancel the pasta timer', 'how long is left?' -> handled directly."""
    try:
        parsed = parse_timer_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    if parsed["action"] == "set":
        result = FUNCTIONS["set_timer"](minutes=parsed["seconds"] / 60, label=parsed["label"])
    elif parsed["action"] == "cancel":
        result = FUNCTIONS["cancel_timer"](timer=parsed["timer"], all_timers=parsed["all"])
    else:
        return str(FUNCTIONS["list_timers"]())
    result = str(result)
    if result.startswith("Error: "):
        return result.removeprefix("Error: ")
    return Strings.with_address(result)


def _quick_notes(user_text: str) -> str | None:
    """'remind me to bring my charger tomorrow', 'cross off the charger', 'what do I need to
    remember?' -> the Reminders tab, handled directly."""
    try:
        parsed = parse_note_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    action = parsed["action"]
    if action == "add":
        result = FUNCTIONS["add_note"](text=parsed["text"], date=parsed["date"], time=parsed["time"])
    elif action == "done":
        result = FUNCTIONS["complete_note"](note=parsed["note"])
    elif action == "delete":
        result = FUNCTIONS["complete_note"](note=parsed["note"], remove=True)
    elif action == "clear":
        result = FUNCTIONS["clear_notes"](done_only=parsed["done_only"])
    else:
        result = FUNCTIONS["list_notes"]()
    result = str(result)
    if result.startswith("Error:"):
        return "I could not do that. " + result.removeprefix("Error: ")
    if action == "list":
        return _speak_list(result)
    return result


def _speak_list(result: str) -> str:
    """Drop the [ids] from a list_notes line so it reads well aloud."""
    return re.sub(r"\s*\[[0-9a-f]{4}\]", "", result)


def _quick_skip(user_text: str) -> str | None:
    """'skip robotics tomorrow', 'robotics is cancelled on Wednesday', 'robotics is back on for Wednesday' ->
    just that day of the repeating event. Anything that isn't a repeating event is left to the other paths."""
    try:
        parsed = parse_skip_request(user_text)
        hits = find_repeats(**parsed) if parsed else []
    except Exception:
        return None
    if not hits:
        return None
    titles = list(dict.fromkeys(title for _, title, _ in hits))
    if len({event_id for event_id, _, _ in hits}) > 1:
        return ("Which one do you mean: " + " or ".join(titles) + "?" if len(titles) > 1 else
                f"{titles[0]} is on your schedule more than once. Click the right one in the SCHEDULE tab.")
    if parsed["back"]:
        results = [str(FUNCTIONS["restore_day"](event_id=i, day=day)) for i, _, day in hits]
    else:
        results = [str(FUNCTIONS["delete_event"](event_id=i, only_on=day)) for i, _, day in hits]
    if any("declined" in r for r in results):
        return "Okay, I left it as it was."
    return " ".join(dict.fromkeys(r.removeprefix("Error: ") for r in results))


def _quick_clear(user_text: str) -> str | None:
    """'remove all items on the Monday schedule' -> clear_day, handled directly."""
    try:
        parsed = parse_clear_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    done, declined, failed = [], False, []
    for start, end in parsed["ranges"]:
        result = str(FUNCTIONS["clear_day"](start_date=start, end_date=end, what=parsed["what"]))
        if result.startswith("Cleared"):
            done.append(result)
        elif result.startswith("There is nothing"):
            done.append(result)
        elif "declined" in result:
            declined = True
        else:
            failed.append(result.removeprefix("Error: "))
    if done:
        return " ".join(done)
    if declined:
        return "Okay, I left your schedule as it was. Say \"do it\" if you want me to ask again."
    return "I could not clear that. " + " ".join(failed)


def _quick_remove(user_text: str) -> str | None:
    """'remove the time block from 6pm - 7pm', 'delete Time from my schedule', 'cancel the 6 pm thing'
    -> the one matching event is deleted directly (several matches: ask which; a weekly event: ask
    before removing every week)."""
    try:
        parsed = parse_remove_event(user_text)
        if not parsed:
            return None
        result = remove_described(**parsed, delete=FUNCTIONS["delete_event"])
    except Exception:
        return None
    if not result:
        return None
    if result.startswith("Deleted event: "):
        return phrase(result)
    return result.removeprefix("Error: ")


def _quick_dayoff(user_text: str, previous: str = "") -> str | None:
    """'mark today and tomorrow as days off from school' (or a bare 'do it' after a declined
    one) -> set_day_off, handled directly. A declined prompt is never permanent."""
    try:
        parsed = parse_day_off_request(previous if is_confirmation(user_text) else user_text)
    except Exception:
        return None
    if not parsed:
        return None
    done, declined, failed = [], False, []
    for start, end in parsed["ranges"]:
        result = FUNCTIONS["set_day_off"](start_date=start, end_date=end, title=parsed["title"],
                                          remove=parsed["remove"])
        result = str(result)
        if result.startswith(("Marked", "Removed")):
            done.append(result.split(" Run plan_week")[0].rstrip("."))
        elif "declined" in result:
            declined = True
        else:
            failed.append(result.removeprefix("Error: "))
    if done:
        FUNCTIONS["plan_week"]()
        return "; ".join(done) + ". I re-planned the week."
    if declined:
        return "Okay, I left your schedule as it was. Say \"do it\" if you want me to ask again."
    return "I could not change the days off. " + " ".join(failed)


def _quick_place(user_text: str) -> str | None:
    """'add 2 hours of test prep ... place it how you see fit' -> place_event, handled directly."""
    try:
        args = parse_place_request(user_text)
    except Exception:
        return None
    if not args:
        return None
    result = FUNCTIONS["place_event"](**args)
    if not isinstance(result, str):
        return None
    if result.startswith("Placed"):
        return phrase(result)
    return "I could not place that. " + result.removeprefix("Error: ")


def _quick_homework(user_text: str) -> str | None:
    """'I have 3 hours of homework on Thursday' / 'set homework to 90 minutes'."""
    try:
        parsed = parse_homework_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    kind, minutes, dayword = parsed
    if kind == "day":
        result = FUNCTIONS["adjust_homework"](minutes=minutes, date=dayword)
    else:
        FUNCTIONS["set_goal"](title="Homework", minutes=minutes, per="day", buffer_minutes=0)
        result = f"Homework is now {minutes} minutes a day.\n" + str(FUNCTIONS["plan_week"]())
    if not isinstance(result, str) or result.startswith("Error"):
        return "I could not change the homework. " + str(result).removeprefix("Error: ")
    first = result.splitlines()[0]
    moved = next((l for l in result.splitlines() if l.startswith("Moved to make room")), "")
    return first + (" " + moved.replace("Moved to make room for homework: ", "I moved ") + "." if moved else "")


def _quick_rename(user_text: str) -> str | None:
    """'name that session calculus' -> update_event, handled directly."""
    try:
        found = find_rename_target(user_text)
    except Exception:
        return None
    if found is None:
        return None
    if isinstance(found, str):
        return found
    event_id, new_title = found
    result = FUNCTIONS["update_event"](event_id=event_id, title=new_title)
    if isinstance(result, str) and result.startswith("Updated"):
        return phrase(result)
    return "I could not rename it. " + str(result).removeprefix("Error: ")



def phrase(result: str) -> str:
    """Say a write result in the assistant's voice. Falls back to the plain result."""

    plain = result + "."

    if not PERSONA_ON_WRITES:
        return plain

    try:
        response = Llm.chat(
            Config.MODEL,
            [
                {"role": "system", "content": Personality.persona()},
                {"role": "user", "content": Personality.phrase_prompt() + result},
            ],
        )
        text = " ".join((response.message.content or "").split())
    except Exception:
        return plain

    # Safety net: keep the plain result if the model rambled or dropped a
    # file name that was in the result.
    names = re.findall(r"[\w./-]+\.\w+", result)
    if not text or len(text) > 300 or any(n not in text for n in names):
        return plain

    return text



def quick_reply(user_text: str) -> str | None:
    """The direct-path reply for this request, or None if the model should handle it."""
    return (_quick_quiet(user_text) or _quick_canvas(user_text) or _quick_calendar(user_text) or _quick_project(user_text)
            or _quick_briefing(user_text)
            or _quick_timer(user_text) or _quick_day(user_text) or _quick_schedule(user_text)
            or _quick_when(user_text)
            or _quick_open(user_text) or _quick_weather(user_text) or _quick_screen(user_text))


_LEAD = r"^(?:(?:hey|ok|okay|so|um|uh|please|iris|jarvis|can\s+you|could\s+you)[\s,]+)*"
_CANVAS = re.compile(_LEAD + r"(?:check|look\s+at|go\s+through|review|read|open)\s+(?:my\s+)?canvas\b"
                     r"|\b(?:anything|what's|whats|what\s+is)\s+new\s+(?:on|in|from)\s+canvas\b", re.I)
_CANVAS_LINK = re.compile(r"https://\S+/courses/\d+/pages/\S+", re.I)
_BRIEFING = re.compile(_LEAD + r"(?:(?:give\s+me\s+)?(?:my|the|a)\s+)?weekly\s+briefing\b"
                       r"|\b(?:what's|whats|what\s+does|how's|hows|how\s+does|how\s+is)\s+my\s+week\b"
                       r"(?:\s+(?:look|looking|going\s+to\s+look))?(?:\s+like)?\s*\??$", re.I)


def _quick_canvas(user_text: str) -> str | None:
    """'check Canvas', 'anything new on Canvas?', or a pasted Canvas page link -> read Canvas, ask about each item."""
    link = _CANVAS_LINK.search(user_text or "")
    if not link and not _CANVAS.search(user_text or ""):
        return None
    from Tools import mark_untrusted
    mark_untrusted()                                    # Canvas is outside content
    result = str(FUNCTIONS["check_canvas"](link=link.group(0).rstrip(".,)") if link else ""))
    return result.removeprefix("Error: ")


# Only the outside calendar: "what's on my calendar" and "check my calendar" are about Iris's own schedule.
_OUTSIDE = r"(?:(?:google|outlook|icloud|apple)(?:'s)?\s+calendar|calendar\s+link)"
_CALENDAR = re.compile(
    _LEAD + r"(?:check|sync|import|copy|update|refresh|read|go\s+through|look\s+at)\s+(?:(?:everything|events?|stuff|it\s+all)\s+)?"
    r"(?:from\s+|with\s+)?(?:my\s+|the\s+)?" + _OUTSIDE + r"\s*(?:please|now|again|for\s+(?:new\s+)?(?:events?|stuff|changes))?\s*[.?!]*$"
    r"|\b(?:anything|what's|whats|what\s+is)\s+new\s+(?:on|in|from)\s+(?:my\s+)?" + _OUTSIDE + r"\b", re.I)


def _quick_calendar(user_text: str) -> str | None:
    """'check my Google Calendar' -> read it and open the list to pick from. Nothing is copied by itself."""
    if not _CALENDAR.search(" ".join((user_text or "").split())):
        return None
    from Tools import calendar_link
    return calendar_link.check_calendar().removeprefix("Error: ")


_DAY_WORD = (r"(?P<day>today|tonight|tomorrow|(?:on\s+)?(?:this\s+|next\s+)?"
             r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))")
_PLAN = r"(?:schedule|day|calendar|agenda|plan|plans)"
_DAY_ASK = re.compile(
    _LEAD + r"(?:"
    # how's my schedule looking today / how does my day look tomorrow / what's my day like
    r"(?:how's|hows|how\s+is|how\s+does|how\s+do|what's|whats|what\s+is|what\s+does)\s+(?:my|the)\s+" + _PLAN
    + r"(?:\s+(?:for|on))?(?:\s+" + _DAY_WORD + r")?(?:\s+(?:look|looking|looks|like|look\s+like|seem))*"
    r"(?:\s+(?:for|on))?(?:\s+" + _DAY_WORD.replace("?P<day>", "?P<day2>") + r")?"
    # what's on my schedule (today) / what's on today
    r"|(?:what's|whats|what\s+is|anything)\s+on\s+(?:my\s+" + _PLAN + r"\s*)?(?:for\s+)?"
    + _DAY_WORD.replace("?P<day>", "?P<day3>") + r"?"
    # what do I have (going on / planned) today
    r"|what\s+(?:do\s+i\s+have|have\s+i\s+got|i\s+got|am\s+i\s+doing)(?:\s+(?:going\s+on|planned|scheduled|on))?\s+"
    + _DAY_WORD.replace("?P<day>", "?P<day4>")
    + r")\s*[.?!]*$", re.I)


def _quick_day(user_text: str) -> str | None:
    """'How is my schedule looking today?', 'what do I have tomorrow?' -> read from the real schedule."""
    found = _DAY_ASK.match(" ".join((user_text or "").split()))
    if not found:
        return None
    day = next((found.group(g) for g in ("day", "day2", "day3", "day4") if found.group(g)), "today")
    day = re.sub(r"^(?:on\s+)?(?:this\s+|next\s+)?", "", day.lower())
    day = "today" if day == "tonight" else day
    try:
        return day_summary(day) or None
    except Exception:
        return None


def _quick_briefing(user_text: str) -> str | None:
    """'what's my week look like?', 'weekly briefing' -> the briefing, built from real data."""
    if not _BRIEFING.search(" ".join((user_text or "").split())):
        return None
    return str(FUNCTIONS["weekly_briefing"]()).removeprefix("Error: ")


_WHEN = re.compile(
    r"^(?:(?:hey|ok|okay|so|um|uh|iris|jarvis)[\s,]+)*when(?:'s|\s+is|\s+was|\s+are|\s+were|s)?\s+"
    r"(?:(?:do|did)\s+i\s+have\s+)?(?:my|the|that|our)\s+(?P<name>[a-z0-9][a-z0-9 '&-]{0,40}?)"
    r"(?:\s+(?:due|again|happening|scheduled|on))*\s*\??$", re.I)
_SCHOOL_WORDS = re.compile(r"\b(?:test|exam|quiz|midterm|final|homework|assignment|essay|project|lab|report|"
                           r"presentation|appointment|practice|game|meeting|class)s?\b", re.I)


def _quick_when(user_text: str) -> str | None:
    """'when's my quiz?', 'when is the bio test due?' -> from the tasks and the schedule (never the web)."""
    found = _WHEN.match(" ".join(user_text.split()))
    if not found:
        return None
    name = found.group("name").strip()
    try:
        answer = FUNCTIONS["when_is"](name)
    except Exception:
        return None
    if answer:
        return answer
    if _SCHOOL_WORDS.search(name):
        return (f"I don't see a {name} in your tasks or your schedule. "
                f"Tell me when it is and I'll add it, for example: I have a {name} on Friday.")
    return None


_QUIET = re.compile(r"^(?:(?:please|ok|okay|hey|can you|could you)\s+)*(?:(turn|switch|put|go)\s+(?:on|into|to)\s+|start\s+|enter\s+|"
                    r"(turn|switch)\s+off\s+|(?:stop|end|exit|leave|cancel)\s+)?(?:the\s+)?quiet\s+mode"
                    r"(?:\s+(on|off))?(?:\s+(?:please|now))?\s*[.!?]*$", re.I)


def _quick_quiet(user_text: str) -> str | None:
    """'quiet mode on' / 'turn off quiet mode' -> the QUIET switch (also in the SETTINGS tab)."""
    m = _QUIET.match(" ".join(str(user_text).split()))
    if not m:
        return None
    lead = (user_text.lower().split("quiet")[0])
    off = m.group(3) == "off" or bool(re.search(r"\b(off|stop|end|exit|leave|cancel)\b", lead))
    on = m.group(3) == "on" or bool(re.search(r"\b(on|into|to|start|enter)\b", lead))
    if off == on:
        return None                      # "quiet mode" alone: not clear which way
    import Settings
    ok, error, _ = Settings.save({"quiet_on": on})
    if not ok:
        return error
    if on:
        return "Quiet mode on. I'll answer in text only, and reminders will be silent notifications."
    still, why, until = Settings.quiet_now()
    if still and why == "hours":
        return f"The quiet switch is off, but your quiet hours run until {until}, so I'm staying quiet until then."
    return Strings.with_address("Quiet mode off. I'm talking again")


def _quick_weather(user_text: str) -> str | None:
    """'what's the temperature in Baden PA right now?' -> the weather service, not a web search."""
    try:
        parsed = parse_weather_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    if not parsed["place"] and not Config.HOME_PLACE:
        return 'Which town? Say it with the state, like "the weather in Baden, Pennsylvania".'
    result = str(FUNCTIONS["get_weather"](place=parsed["place"], when=parsed["when"]))
    if result.startswith("Error: "):
        return result.removeprefix("Error: ").split(" Tell the user")[0].split(" Ask for")[0]
    return result


def _quick_screen(user_text: str) -> str | None:
    """'what's on my screen?' / 'what does the error on my screen say?' -> the vision model, directly.
    Screen text is outside content, so the turn is marked untrusted (no memory writes or links without a yes)."""
    from Tools import mark_untrusted, screen
    if not screen.is_screen_question(user_text):
        return None
    mark_untrusted()
    result = str(FUNCTIONS["look_at_screen"](question=user_text))
    if result.startswith("Error: "):
        return result.removeprefix("Error: ").split(" Tell the user")[0]
    return result


def _quick_open(user_text: str) -> str | None:
    """'open Spotify', 'pull up my school portal', 'save https://... as school portal' -> handled
    directly. Only when the thing really is an installed app, a saved link or a web address."""
    try:
        parsed = parse_open_request(user_text)
    except Exception:
        return None
    if not parsed:
        return None
    if parsed["action"] == "open":
        result = str(FUNCTIONS["open_item"](what=parsed["what"]))
    elif parsed["action"] == "save":
        result = str(FUNCTIONS["save_link"](name=parsed["name"], url=parsed["url"]))
    elif parsed["action"] == "remove":
        result = str(FUNCTIONS["save_link"](name=parsed["name"], url=""))
    else:
        return str(FUNCTIONS["list_links"]())
    if result.startswith("Error: "):
        return result.removeprefix("Error: ")
    return Strings.with_address(result.rstrip("."))


_GUIDE = re.compile(_LEAD + r"(?:i\s+(?:need|want)|(?:make|create|write|build|prepare|start|do)(?:\s+(?:me|us))?|(?:help\s+me\s+)?(?:make|with))\s+"
                    r"(?:an?\s+|the\s+|my\s+)?(?:new\s+)?study\s+guide(?:\s+(?:on|about|for|covering|of)\s+(?P<topic>.+?))?"
                    r"(?:[\s,]+(?:please|for\s+me))*\s*[.!?]*$", re.I)
_MY_PROJECT = r"(?:the|my|that|this)\s+(?:study\s+guide\s+)?(?:project|projects|study\s+guide)(?:\s+project)?"
_PROJECT_ASK = re.compile(_LEAD + r"(?:how(?:'s|\s+is|s|\s+are)\s+" + _MY_PROJECT + r"(?:\s+(?:going|coming(?:\s+along)?|doing|looking))?"
                          r"|(?:what(?:'s|\s+is|s)\s+the\s+)?(?:status|progress)\s+(?:of|on)\s+" + _MY_PROJECT +
                          r"|is\s+" + _MY_PROJECT + r"\s+(?:done|ready|finished)(?:\s+yet)?)\s*[.!?]*$", re.I)
_PROJECT_ACT = re.compile(_LEAD + r"(?P<verb>start|begin|pause|stop|cancel|continue|resume|open|show(?:\s+me)?)\s+(?:working\s+on\s+)?"
                          + _MY_PROJECT + r"(?:\s+please)?\s*[.!?]*$", re.I)


def _quick_project(user_text: str) -> str | None:
    """Study guides made in the background (Projects.py). Without a project, "the project" is not about these."""
    import Projects
    text = " ".join((user_text or "").split())
    if m := _GUIDE.match(text):
        return Projects.plan(m.group("topic") or "")[1]
    if _PROJECT_ASK.match(text):
        return Projects.status_line() if Projects.newest(*Projects.OPEN, "done") else None
    m = _PROJECT_ACT.match(text)
    if not m:
        return None
    verb = m.group("verb").lower().split()[0]
    if verb in ("open", "show"):
        p = Projects.newest("done")
        if not p:
            return None
        from Tools import system
        path = Projects.file_of(p)
        return (f"Here is your study guide on {p['topic']}." if path and system.open_file(path) else
                "I couldn't open that study guide. Its file isn't there any more.")
    what, statuses = {"start": ("start", ("planned", "paused")), "begin": ("start", ("planned", "paused")),
                      "continue": ("start", ("paused", "planned")), "resume": ("start", ("paused", "planned")),
                      "pause": ("pause", ("working",))}.get(verb, ("stop", ("working", "waiting", "paused", "planning", "planned")))
    p = next((found for s in statuses if (found := Projects.newest(s))), None)
    return Projects.act(p["id"], what)[1] if p else None
