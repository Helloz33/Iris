"""A calendar from outside (Google Calendar, or any calendar with a private .ics link): READ-ONLY, one way.

Set up in SETTINGS > Calendar: the calendar's private link (Google Calendar > Settings > the calendar > "Secret
address in iCal format"). The link works like a password, so it is kept in Keychain / Credential Manager and is
never shown, logged or put in an error message.

Each morning, and when asked ("check my Google Calendar"), Iris reads the calendar and compares it with what she
copied before. What is new, changed or cancelled goes into ONE list in the app; only what the user ticks is copied
into Iris's schedule, as normal events. Nothing is ever changed in the outside calendar.

    check_link(text)         -> (clean link, error)
    configured() / status() / site(link)
    check()                  read and compare -> {"new", "changed", "gone", "left_out"}
    waiting()                the list for the app
    apply(keys, skip, sure)  copy / change / remove the ticked ones -> {"ok", "text", "ask"}
    show_skipped_again()     forget which ones were left out on purpose
    check_calendar()         what the voice path calls -> a spoken line

What Iris's schedule can hold: events within one day, once or on fixed weekdays. So:
  * weekly and daily events become one repeating event (with its skipped and changed days);
  * other repeats (every second week, monthly) are offered day by day, LOOKAHEAD_DAYS ahead;
  * an event past midnight is copied up to midnight; all-day and multi-day events are left out and counted.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
import time as clock
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import paths

TIMEOUT = 25
MAX_BYTES = 15_000_000
LOOKAHEAD_DAYS = 60
MAX_LIST = 200                 # rows shown at once; the rest comes after these were handled
MAX_TITLE = 80
DAY_CODES = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]

_lock = threading.RLock()
_on_list = None                # the app: open the list on the screen


class CalendarError(Exception):
    """A plain-words problem (never contains the link)."""


# --- the link ---------------------------------------------------------------------------------------
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.[a-z]{2,}$")
HOW = ('In Google Calendar on a computer: Settings > your calendar (on the left) > Integrate calendar > '
       '"Secret address in iCal format".')


def check_link(text: str) -> tuple[str, str]:
    link = str(text or "").strip()
    if link.lower().startswith("webcal://"):
        link = "https://" + link[9:]
    try:
        parts = urllib.parse.urlsplit(link)
        host = (parts.hostname or "").lower()
    except ValueError:
        return "", "That doesn't look like a calendar link."
    if parts.scheme != "https" or not _HOST.match(host) or parts.username or parts.password or len(link) > 2000 \
            or re.search(r"\s", link):
        return "", "That doesn't look like a calendar link. It starts with https:// and usually ends in .ics."
    if host.endswith("google.com") and not parts.path.lower().endswith(".ics"):
        return "", "That is the calendar's web page, not its private link. " + HOW
    return link, ""


def site(link: str) -> str:
    """'Google Calendar', or the site's name. Safe to show."""
    host = (urllib.parse.urlsplit(link or "").hostname or "").lower()
    if host.endswith("google.com"):
        return "Google Calendar"
    if "outlook" in host or "office365" in host:
        return "Outlook"
    return "iCloud" if host.endswith("icloud.com") else host


def _link() -> str:
    import Settings
    return str(Settings.current().get("calendar_link") or "")


def configured() -> bool:
    return bool(_link())


# --- downloading ------------------------------------------------------------------------------------
def _fetch(link: str) -> str:
    from Tools.canvas import _opener                 # follows no redirect by itself; trusts what the computer trusts
    url = link
    for _ in range(5):
        if not url.lower().startswith("https://"):
            raise CalendarError("The calendar link leads to an address that isn't https, so I stopped.")
        request = urllib.request.Request(url, headers={"User-Agent": "Iris", "Accept": "text/calendar"}, method="GET")
        try:
            with _opener.open(request, timeout=TIMEOUT) as response:
                body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise CalendarError("That calendar is too big for me to read.")
            text = body.decode("utf-8", errors="replace").lstrip("\ufeff \r\n")
            if not text.upper().startswith("BEGIN:VCALENDAR"):
                raise CalendarError("That link doesn't give a calendar. " + HOW)
            if "END:VCALENDAR" not in text[-200:].upper():
                raise CalendarError("The calendar didn't arrive completely. Try again in a moment.")
            return text
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                url = urllib.parse.urljoin(url, exc.headers["Location"])
                continue
            if exc.code in (401, 403, 404, 410):
                raise CalendarError("The calendar link doesn't work any more (or your school turned it off). "
                                    "Paste a new one in SETTINGS > Calendar.") from None
            raise CalendarError(f"The calendar site answered with an error ({exc.code}).") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise CalendarError("I couldn't reach your calendar. Is the internet working?") from None
    raise CalendarError("The calendar link kept redirecting, so I stopped.")


# --- reading the file -------------------------------------------------------------------------------
_PARAM = re.compile(r';([A-Za-z0-9-]+)=("[^"]*"|[^;:]*)')


def _blocks(text: str) -> tuple[list[dict], str]:
    """Every VEVENT as {"NAME": [(params, value), ...]}, and the calendar's own time zone."""
    lines = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n")).split("\n")
    events, event, depth, zone = [], None, 0, ""
    for line in lines:
        up = line.strip().upper()
        if up == "BEGIN:VEVENT":
            event, depth = {}, 0
        elif event is None:
            if up.startswith("X-WR-TIMEZONE"):
                zone = line.split(":", 1)[-1].strip()
        elif up == "END:VEVENT":
            events.append(event)
            event = None
        elif up.startswith("BEGIN:"):               # an alarm inside the event has its own fields
            depth += 1
        elif up.startswith("END:"):
            depth -= 1
        elif depth == 0:
            m = re.match(r"([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:\"[^\"]*\"|[^;:]*))*):(.*)$", line)
            if m:
                params = {k.upper(): v.strip('"') for k, v in _PARAM.findall(m.group(2))}
                event.setdefault(m.group(1).upper(), []).append((params, m.group(3)))
    return events, zone


def _zone(name: str):
    try:
        return ZoneInfo(name) if name else None
    except Exception:                               # an unknown name, or no zone list on this computer: local time
        return None


def _when(params: dict, value: str, default_zone) -> date | datetime:
    """A date for all-day values, else a datetime (with its zone; None = this computer's time)."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d").date()
    if value.endswith("Z"):
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(
        tzinfo=_zone(params.get("TZID", "")) if params.get("TZID") else default_zone)


def _local(moment: datetime) -> datetime:
    """The same moment on this computer's clock, without a zone."""
    return datetime(*clock.localtime(moment.timestamp())[:6]) if moment.tzinfo else moment


def _title(ev: dict) -> str:
    raw = ev.get("SUMMARY", [({}, "")])[0][1]
    raw = re.sub(r"\\([,;\\])", r"\1", re.sub(r"\\[nN]", " ", raw))
    clean = " ".join("".join(c if c.isprintable() else " " for c in raw).split())
    return clean[:MAX_TITLE].rstrip() or "Busy"


def _length(ev: dict, start: datetime, zone) -> timedelta:
    if "DTEND" in ev:
        end = _when(*ev["DTEND"][0], zone)
        if isinstance(end, datetime):
            return (end - start) if bool(end.tzinfo) == bool(start.tzinfo) else _local(end) - _local(start)
    m = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?)?",
                     ev.get("DURATION", [({}, "")])[0][1].strip().lstrip("+"))
    if m and any(m.groups()):
        w, d, h, n = (int(x or 0) for x in m.groups())
        return timedelta(days=7 * w + d, hours=h, minutes=n)
    return timedelta(0)


def _rule(text: str) -> dict:
    return {k.upper(): v.upper() for k, _, v in (p.partition("=") for p in text.strip().split(";")) if v}


def _nth_days(start: date, rule: dict, until: date):
    """The days a repeating event falls on, from its start on (in its own time zone). None if the rule is one Iris
    doesn't know: then it is counted as one I couldn't read."""
    freq, step = rule.get("FREQ"), max(1, int(rule.get("INTERVAL", 1) or 1))
    by = [(int(m.group(1) or 0), DAY_CODES.index(m.group(2))) for x in rule.get("BYDAY", "").split(",")
          if (m := re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", x))]
    if {"BYSETPOS", "BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE"} & rule.keys() \
            or freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return None
    if freq in ("DAILY", "WEEKLY") and {"BYMONTH", "BYMONTHDAY"} & rule.keys():
        return None
    if freq == "DAILY":
        days = {d for _, d in by}
        out, d = [], start
        while d <= until:
            if not days or d.weekday() in days:
                out.append(d)
            d += timedelta(days=step)
        return out
    if freq == "WEEKLY":
        days = {d for _, d in by} or {start.weekday()}
        first = DAY_CODES.index(rule.get("WKST", "MO")) if rule.get("WKST", "MO") in DAY_CODES else 0
        week = start - timedelta(days=(start.weekday() - first) % 7)
        out = []
        while week <= until:
            out += [d for i in range(7) if (d := week + timedelta(days=i)).weekday() in days and start <= d <= until]
            week += timedelta(weeks=step)
        return out
    if freq == "YEARLY" and (by or "BYMONTH" in rule and rule["BYMONTH"] != str(start.month)):
        return None
    if "BYMONTH" in rule and freq == "MONTHLY":
        return None
    month_days = [int(x) for x in rule.get("BYMONTHDAY", "").split(",") if re.fullmatch(r"-?\d+", x)]
    out, y, m = [], start.year, start.month
    while date(y, m, 1) <= until:
        last = (date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)).day
        picked = set()
        for n, wd in by:
            hits = [k for k in range(1, last + 1) if date(y, m, k).weekday() == wd]
            picked |= set(hits if n == 0 else hits[n - 1:n] if n > 0 else hits[n:][:1] if -n <= len(hits) else [])
        if not by:
            picked = {k if k > 0 else last + 1 + k for k in (month_days or [start.day])}
        out += [d for k in sorted(picked) if 1 <= k <= last and start <= (d := date(y, m, k)) <= until]
        months = step * (12 if freq == "YEARLY" else 1)
        y, m = y + (m - 1 + months) // 12, (m - 1 + months) % 12 + 1
    return out


def _clock(begin: datetime, length: timedelta) -> tuple[str, str, str]:
    """(start, end, note) for one day; an event past midnight ends at midnight."""
    note = ""
    if length < timedelta(minutes=5):
        length, note = timedelta(minutes=30), "has no length, so I'd plan 30 minutes"
    end = begin + length
    if end.date() > begin.date():
        if end != datetime.combine(begin.date() + timedelta(days=1), time()):
            note = f"goes on until {end:%-I:%M %p}, copied up to midnight" if os.name != "nt" else "copied up to midnight"
        return f"{begin:%H:%M}", "24:00", note
    return f"{begin:%H:%M}", f"{end:%H:%M}", note


def read(text: str, today: date | None = None) -> tuple[list[dict], set[str], dict]:
    """The calendar file -> (items, every key that is still in the calendar, counts of what was left out).

    item = {"key", "title", "start", "end", "note", and "date" (once) or "days" + "from" + "until" + "skip" + "other"
    (days that are different that week: [{"of_date", "date", "start", "end", "title"}])}"""
    today = today or date.today()
    last = today + timedelta(days=LOOKAHEAD_DAYS)
    blocks, zone_name = _blocks(text)
    zone = _zone(zone_name)
    left = {"all_day": 0, "long": 0, "unreadable": 0}
    masters, changed = [], {}
    for ev in blocks:
        uid = ev.get("UID", [({}, "")])[0][1].strip()
        try:
            if not uid or "DTSTART" not in ev:
                raise ValueError
            if "RECURRENCE-ID" in ev:
                changed.setdefault(uid, []).append((_when(*ev["RECURRENCE-ID"][0], zone), ev))
            else:
                masters.append((uid, ev))
        except ValueError:
            left["unreadable"] += 1
    items, alive = [], set()
    cancelled = lambda ev: ev.get("STATUS", [({}, "")])[0][1].strip().upper() == "CANCELLED"

    def once(key: str, title: str, begin: datetime, length: timedelta) -> None:
        alive.add(key)
        if today <= begin.date() <= last:
            a, b, note = _clock(begin, length)
            items.append({"key": key, "title": title, "date": begin.date().isoformat(), "start": a, "end": b, "note": note})

    known = {uid for uid, _ in masters}
    for uid, group in changed.items():              # a single changed day whose repeating event isn't in the file
        if uid not in known:
            for rid, ev in group:
                try:
                    begin = _when(*ev["DTSTART"][0], zone)
                    if isinstance(begin, datetime) and not cancelled(ev):
                        once(f"{uid}#{rid:%Y%m%d}", _title(ev), _local(begin), _length(ev, begin, zone))
                except (ValueError, KeyError):
                    left["unreadable"] += 1
    for uid, ev in masters:
        try:
            if cancelled(ev):
                continue
            begin = _when(*ev["DTSTART"][0], zone)
            rule = _rule(ev["RRULE"][0][1]) if "RRULE" in ev else {}
            if not isinstance(begin, datetime):
                day = begin
                if day >= today or rule:            # an old birthday still counts; an old one-off doesn't
                    left["all_day"] += 1
                alive.add(uid)
                continue
            length = _length(ev, begin, zone)
            if length > timedelta(hours=24):
                left["long"] += _local(begin + length).date() >= today
                alive.add(uid)
                continue
            title = _title(ev)
            if not rule:
                once(uid, title, _local(begin), length)
                for params, value in ev.get("RDATE", []):
                    for one in value.split(","):
                        extra = _when(params, one, zone)
                        if isinstance(extra, datetime):
                            once(f"{uid}#{_local(extra):%Y%m%d}", title, _local(extra), length)
                continue
            _repeating(uid, ev, begin, length, title, rule, changed.get(uid, []), zone, today, last, items, alive, once,
                       cancelled)
        except (ValueError, KeyError, OverflowError, IndexError):
            left["unreadable"] += 1
    items.sort(key=lambda i: (i.get("date") or i.get("from") or "", i["start"], i["title"]))
    return items, alive, left


def _repeating(uid, ev, begin, length, title, rule, changes, zone, today, last, items, alive, once, cancelled) -> None:
    first = begin.date()
    until = date.max
    if "UNTIL" in rule:
        end = _when({}, rule["UNTIL"], begin.tzinfo)
        until = end if not isinstance(end, datetime) else \
            (end.astimezone(begin.tzinfo) if end.tzinfo and begin.tzinfo else _local(end)).date()
    step = int(rule.get("INTERVAL", 1) or 1)
    by = rule.get("BYDAY", "")
    weekly = step == 1 and rule.get("FREQ") in ("WEEKLY", "DAILY") and not re.search(r"\d", by) \
        and not ({"BYMONTH", "BYMONTHDAY", "BYSETPOS", "BYHOUR", "BYMINUTE"} & rule.keys())
    if "COUNT" in rule:                             # "10 times": work out the last day
        count = min(int(rule["COUNT"]), 3000)
        span = first + timedelta(days=min(count * 7 * step * (1 if rule["FREQ"] in ("WEEKLY", "DAILY") else 54), 40000))
        days = _nth_days(first, rule, min(span, until))
        if days:
            until = days[:count][-1]
    at = lambda d: datetime.combine(d, begin.time(), begin.tzinfo)            # that day, at the event's own time
    gone = set()
    for params, value in ev.get("EXDATE", []):
        for one in value.split(","):
            x = _when(params, one, zone)
            gone.add(x if not isinstance(x, datetime) else
                     (x.astimezone(begin.tzinfo) if x.tzinfo and begin.tzinfo else x).date())
    moved = {}
    for rid, other in changes:
        day = rid if not isinstance(rid, datetime) else \
            (rid.astimezone(begin.tzinfo) if rid.tzinfo and begin.tzinfo else rid).date()
        moved[day] = other
    if not weekly:
        days = _nth_days(first, rule, min(until, last + timedelta(days=1)))
        if days is None:
            alive.add(uid)
            raise ValueError("a repeat rule I don't know")
        for d in days:
            key = f"{uid}#{d:%Y%m%d}"
            if d in gone:
                continue
            if d in moved:
                begin2 = _when(*moved[d]["DTSTART"][0], zone)
                if not cancelled(moved[d]) and isinstance(begin2, datetime):
                    once(key, _title(moved[d]), _local(begin2), _length(moved[d], begin2, zone))
                continue
            once(key, title, _local(at(d)), length)
        return
    alive.add(uid)
    if until < today - timedelta(days=1):
        return
    codes = [c for c in by.split(",") if c in DAY_CODES] or \
        (DAY_CODES[:] if rule["FREQ"] == "DAILY" else [DAY_CODES[first.weekday()]])
    # The clock time and weekday here, at the next time it happens (another time zone can shift both).
    near = max(first, today)
    near = next((near + timedelta(days=i) for i in range(7) if DAY_CODES[(near + timedelta(days=i)).weekday()] in codes), near)
    here = _local(at(near))
    shift = (here.date() - near).days
    a, b, note = _clock(here, length)
    move = lambda d: d + timedelta(days=shift)
    item = {"key": uid, "title": title, "start": a, "end": b, "note": note,
            "days": [c for i, c in enumerate(DAY_CODES) if DAY_CODES[(i - shift) % 7] in codes],
            "from": move(first).isoformat(), "until": "" if until == date.max else move(until).isoformat(),
            "skip": sorted(move(d).isoformat() for d in gone | moved.keys() if move(d) >= today), "other": []}
    if item["until"] and item["until"] < today.isoformat():
        return
    for d, other in sorted(moved.items()):
        begin2 = _when(*other["DTSTART"][0], zone)
        if cancelled(other) or not isinstance(begin2, datetime):
            continue
        there, long2 = _local(begin2), _length(other, begin2, zone)
        if there.date() >= today and long2 <= timedelta(hours=24):
            c, e, _ = _clock(there, long2)
            item["other"].append({"of_date": move(d).isoformat(), "date": there.date().isoformat(), "start": c, "end": e,
                                  "title": _title(other)})
    items.append(item)


# --- what was copied before -------------------------------------------------------------------------
def _file():
    return paths.SCHEDULE_DIR / "calendar.json"


def _load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"seen": {}, "list": [], "last_check": "", "left_out": {}, **data}


def _save(data: dict) -> None:
    paths.SCHEDULE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, _file())


def _mark(link: str) -> str:
    """Which calendar an entry came from, without keeping the link itself."""
    return hashlib.sha256(link.encode()).hexdigest()[:12]


def _same(a: dict, b: dict, today: date) -> bool:
    """Did the calendar's event stay the same? Days that are over don't count."""
    def view(i):
        now = today.isoformat()
        return ({k: i.get(k) or "" for k in ("title", "date", "start", "end", "days", "until")},
                [d for d in i.get("skip", []) if d >= now], [o for o in i.get("other", []) if o["date"] >= now])
    return view(a) == view(b)


def _mine(data: dict, ids: list[str]) -> list[dict]:
    return [e for e in data["events"] if e["id"] in ids]


def _already_there(schedule: dict, item: dict) -> bool:
    """The user already has this one: same title and start, on the same day or weekdays."""
    name = item["title"].lower()
    for ev in schedule["events"]:
        if ev["title"].lower() == name and ev["start"] == item["start"] and \
                (ev.get("date") == item.get("date") if item.get("date") else sorted(ev.get("days") or []) == sorted(item["days"])):
            return True
    return False


def check(today: date | None = None) -> dict:
    """Read the calendar and put what is new, changed or cancelled in the list. -> counts."""
    from Schedule import store
    today = today or date.today()
    link = _link()
    if not link:
        raise CalendarError(NOT_SET_UP)
    items, alive, left = read(_fetch(link), today)
    mark = _mark(link)
    with store._lock, _lock:
        data, schedule = _load(), store._load()
        rows, seen = [], data["seen"]
        for item in items:
            old = seen.get(item["key"])
            if old is None:
                if _already_there(schedule, item):
                    seen[item["key"]] = {"status": "there", "from": mark, "item": item, "ids": []}
                else:
                    rows.append({"what": "new", **item})
            elif old["status"] == "added" and not _same(old["item"], item, today):
                if _mine(schedule, old["ids"]):     # deleted here on purpose: don't bring it back
                    rows.append({"what": "changed", "before": old["item"], **item})
        for key, old in seen.items():
            if old["status"] == "added" and old["from"] == mark and key not in alive:
                end = old["item"].get("date") or old["item"].get("until") or "9999"
                if end >= today.isoformat() and _mine(schedule, old["ids"]):
                    rows.append({"what": "gone", **old["item"], "note": ""})
        old_day = (today - timedelta(days=30)).isoformat()      # single events that are long over needn't be remembered
        data["seen"] = {k: v for k, v in seen.items() if (v["item"].get("date") or "9999") >= old_day}
        data.update({"list": rows, "last_check": datetime.now().isoformat(timespec="seconds"), "left_out": left})
        _save(data)
    return {"left_out": left, **{w: sum(r["what"] == w for r in rows) for w in ("new", "changed", "gone")}}


# --- the list, and copying --------------------------------------------------------------------------
def _event(item: dict, new_id: str) -> dict:
    ev = {"id": new_id, "title": item["title"], "kind": "fixed", "start": item["start"], "end": item["end"]}
    if item.get("date"):
        return {**ev, "date": item["date"]}
    ev.update({"days": item["days"], "date": item["from"]})
    if item.get("until"):
        ev["until"] = item["until"]
    if item.get("skip"):
        ev["skip"] = list(item["skip"])
    return ev


def _pretty(item: dict) -> str:
    from Schedule.timeparse import _fmt, _pretty_day, _to_min
    clock = f"{_fmt(_to_min(item['start']))} to {'midnight' if item['end'] == '24:00' else _fmt(_to_min(item['end']))}"
    if item.get("date"):
        return f"{_pretty_day(date.fromisoformat(item['date']))}, {clock}"
    names = {"MO": "Mon", "TU": "Tue", "WE": "Wed", "TH": "Thu", "FR": "Fri", "SA": "Sat", "SU": "Sun"}
    days = "Every day" if len(item["days"]) == 7 else "Every " + ", ".join(names[d] for d in item["days"])
    until = f", until {_pretty_day(date.fromisoformat(item['until']))}" if item.get("until") else ""
    start = f", from {_pretty_day(date.fromisoformat(item['from']))}" if item["from"] > date.today().isoformat() else ""
    return f"{days}, {clock}{start}{until}"


def _trouble(schedule: dict, item: dict, mine: list[str]) -> str:
    """Why this can't be copied as it is: it overlaps something. "" if it fits."""
    from Schedule.rules import _conflict
    rest = {**schedule, "events": [e for e in schedule["events"] if e["id"] not in mine]}
    ev = _event(item, "calendar")
    if ev.get("days"):                              # don't look at weeks that are over
        ev["date"] = max(ev["date"], date.today().isoformat())
    problem = _conflict(rest, ev, skip_tasks=True)
    return re.sub(r"^conflicts with", "Overlaps", problem.split(". ")[0].rstrip(".")) if problem else ""


def waiting() -> dict:
    """The list for the app. Titles are outside text: the page escapes them."""
    from Schedule import store
    with store._lock, _lock:
        data, schedule = _load(), store._load()
    rows = []
    for item in data["list"][:MAX_LIST]:
        ids = data["seen"].get(item["key"], {}).get("ids", [])
        rows.append({"key": item["key"], "what": item["what"], "title": item["title"], "when": _pretty(item),
                     "note": item.get("note", ""),
                     "before": _pretty(item["before"]) if item.get("before") else "",
                     "trouble": "" if item["what"] == "gone" else _trouble(schedule, item, ids)})
    left = data["left_out"]
    out = [f"{left[k]} {name}" for k, name in (("all_day", "all-day"), ("long", "longer than a day"),
                                               ("unreadable", "I couldn't read")) if left.get(k)]
    return {"rows": rows, "more": max(0, len(data["list"]) - MAX_LIST), "site": site(_link()),
            "left_out": f"Not in this list: {', '.join(out)}." if out else ""}


def status() -> dict:
    data = _load()
    return {"waiting": len(data["list"]), "last_check": data["last_check"][:16].replace("T", " "),
            "copied": sum(v["status"] == "added" for v in data["seen"].values()),
            "skipped": sum(v["status"] == "skipped" for v in data["seen"].values())}


def _copy(item: dict, old_ids: list[str]) -> tuple[list[str], str]:
    """Put one item in the schedule (in place of its old events) -> (new event ids, problem). All or nothing."""
    from Schedule import events, rules, store
    before = copy.deepcopy(store._load())
    try:
        data = copy.deepcopy(before)
        if old_ids:
            data["events"] = [e for e in data["events"] if e["id"] not in old_ids]
            store._save(data)
        ev = _event(item, old_ids[0] if old_ids else rules._new_id(data))
        past = ev.get("days") and ev["date"] < date.today().isoformat()
        if past:                                    # weeks that are over can't get in the way
            ev["date"] = date.today().isoformat()
        result = events._insert(data, ev)
        if not result.startswith("Added"):
            store._save(before)
            return [], result.removeprefix("Error: ")
        ids, problems = [ev["id"]], []
        for other in item.get("other", []):
            data = store._load()
            one = {"id": rules._new_id(data), "title": other["title"], "kind": "fixed", "date": other["date"],
                   "start": other["start"], "end": other["end"], "of": ev["id"], "of_date": other["of_date"]}
            result = events._insert(data, one)
            if result.startswith("Added"):
                ids.append(one["id"])
            else:
                problems.append(f"its changed day on {other['date']} {result.removeprefix('Error: that ')}")
        return ids, "; ".join(problems)
    except BaseException:                           # also when it needs a yes first: put everything back
        store._save(before)
        raise


def apply(keys: list, skip: bool = False, sure: bool = False) -> dict:
    """Do what was ticked. skip=True: the ones left unticked are not offered again. Items that would take time from a
    task wait for a second press (sure=True)."""
    from Schedule import permission, store
    keys = {str(k) for k in keys or []}
    done, failed, ask, mark = {"new": 0, "changed": 0, "gone": 0}, [], [], _mark(_link())
    with store._lock, _lock:
        data = _load()
        stay = []
        shown = {r["key"] for r in data["list"][:MAX_LIST]}
        for item in data["list"]:
            row = {k: v for k, v in item.items() if k not in ("what", "before")}
            old = data["seen"].get(item["key"], {})
            ids = [e["id"] for e in _mine(store._load(), old.get("ids", []))]
            ids.sort(key=old.get("ids", []).index)
            if item["key"] not in keys:
                trouble = item["what"] != "gone" and _trouble(store._load(), item, ids)
                if not skip or item["key"] not in shown or trouble:
                    stay.append(item)               # something in the way isn't a "no": offer it again
                elif item["what"] == "new":
                    data["seen"][item["key"]] = {"status": "skipped", "from": mark, "item": row, "ids": []}
                elif item["what"] == "changed":     # keep mine as it is, and don't ask about this change again
                    data["seen"][item["key"]]["item"] = row
                else:
                    data["seen"][item["key"]]["status"] = "kept"
                continue
            try:
                with permission.clicked(sure):
                    if item["what"] == "gone":
                        now = store._load()
                        now["events"] = [e for e in now["events"] if e["id"] not in ids and e.get("of") not in ids]
                        store._save(now)
                        data["seen"][item["key"]].update({"status": "removed", "ids": []})
                        done["gone"] += 1
                        continue
                    new_ids, problem = _copy(item, ids)
            except permission.NeedsYes as exc:
                ask.append(f"{item['title']}: {exc}")
                stay.append(item)
                continue
            if new_ids:
                data["seen"][item["key"]] = {"status": "added", "from": mark, "item": row, "ids": new_ids}
                done[item["what"]] += 1
            else:
                stay.append(item)
            if problem:
                failed.append(f"{item['title']}: {problem}")
        data["list"] = stay
        _save(data)
    if done["gone"] or done["changed"] or done["new"]:
        from Schedule import tasks
        tasks.plan_tasks()
    said = [f"{verb} {done[k]} event{'s' if done[k] != 1 else ''}." for k, verb in
            (("new", "Added"), ("changed", "Changed"), ("gone", "Removed")) if done[k]]
    if failed:
        said.append("Not copied: " + " ".join(f"{f.rstrip('.')}." for f in failed[:4]) +
                    (f" And {len(failed) - 4} more." if len(failed) > 4 else ""))
    if ask:
        said.append(" ".join(ask[:3]) + " Press again to do it anyway.")
    return {"ok": not failed and not ask, "ask": bool(ask), "text": " ".join(said) or "Nothing was copied."}


def show_skipped_again() -> int:
    with _lock:
        data = _load()
        again = [k for k, v in data["seen"].items() if v["status"] in ("skipped", "there")]
        for k in again:
            del data["seen"][k]
        _save(data)
    return len(again)


# --- voice ------------------------------------------------------------------------------------------
NOT_SET_UP = ("No calendar is connected yet. Paste your calendar's private link in SETTINGS, under Calendar.")


def set_list_handler(handler) -> None:
    """The app registers this: open the list on the screen."""
    global _on_list
    _on_list = handler


def summary(result: dict) -> str:
    parts = [f"{result[k]} {name}" for k, name in (("new", "new"), ("changed", "changed"), ("gone", "cancelled")) if result.get(k)]
    if not parts:
        return ""
    total = sum(result[k] for k in ("new", "changed", "gone"))
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{site(_link())} has {listed} event{'s' if total != 1 else ''}."


def check_calendar() -> str:
    from .memory_tools import mark_untrusted
    mark_untrusted()                                # titles in a calendar can come from anyone who sent an invitation
    try:
        line = summary(check())
    except CalendarError as exc:
        return f"Error: {exc}"
    except Exception:
        return "Error: Something went wrong while reading your calendar."
    if not line:
        return f"Nothing new in {site(_link())}."
    if _on_list is None:
        return line + " Open the app to pick which ones I should copy."
    _on_list()
    return line + " Pick the ones you want on the screen."
