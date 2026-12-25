"""Changing the schedule by clicking in the SCHEDULE tab: events, repeats, school, tasks, and the server messages.
Temporary data folder, frozen clock. Run:  python tests/test_edit.py"""
import sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from freezegun import freeze_time

import Schedule as Sch
from Schedule import edit, permission, school, store
from Tools import filesystem


def no_popup(*a):
    raise AssertionError(f"a click must never open the popup: {a}")


real_ask, filesystem.ask_permission = filesystem.ask_permission, no_popup


def do(what, act, sure=False, **fields):
    return edit.apply({"what": what, "do": act, **fields}, sure)


def events(title):
    return [e for e in store._load()["events"] if e["title"] == title]


def task(title):
    return next(t for t in store._load()["tasks"] if t["title"] == title)


def good(r):
    assert r["ok"] and not r["ask"] and "[" not in r["text"], r
    return r["text"]


def bad(r, words):
    assert not r["ok"] and not r["ask"] and words in r["text"] and "Error" not in r["text"], r


with freeze_time("2026-12-07 15:30:00"):                      # a Monday
    # --- events: add, change, repeat, back to one-off, delete
    dentist = dict(title="Dentist", date="2026-12-09", start="15:00", end="16:00", days=[], until="", kind="flexible")
    assert good(do("event", "save", **dentist)) == "Added Dentist."
    ev = events("Dentist")[0]
    assert (ev["date"], ev["start"], ev["end"], ev["kind"]) == ("2026-12-09", "15:00", "16:00", "flexible")
    view = next(e for d in Sch.week_view("2026-12-09")["days"] for e in d["events"] if e["title"] == "Dentist")
    assert view["id"] == ev["id"] and view["date"] == "2026-12-09" and view["days"] == [] and view["until"] == ""

    good(do("event", "save", id=ev["id"], **{**dentist, "title": "Orthodontist", "start": "15:30", "end": "16:30"}))
    assert not events("Dentist") and events("Orthodontist")[0]["start"] == "15:30"
    assert do("event", "save", id=ev["id"], **{**dentist, "title": "Orthodontist", "start": "15:30", "end": "16:30"})["text"] == "Nothing changed."
    good(do("event", "save", id=ev["id"], **{**dentist, "title": "Orthodontist", "days": ["WE", "MO"], "until": "2026-12-30"}))
    ev = events("Orthodontist")[0]
    assert ev["days"] == ["MO", "WE"] and ev["until"] == "2026-12-30" and ev["date"] == "2026-12-09"
    good(do("event", "save", id=ev["id"], **{**dentist, "title": "Orthodontist", "date": "2026-12-10"}))
    ev = events("Orthodontist")[0]
    assert "days" not in ev and "until" not in ev and ev["date"] == "2026-12-10"      # happens once again

    bad(do("event", "save", **{**dentist, "title": "  "}), "title")
    bad(do("event", "save", **{**dentist, "start": ""}), "start and an end")
    bad(do("event", "save", **{**dentist, "end": "14:00"}), "end after it starts")
    bad(do("event", "save", **{**dentist, "date": ""}), "Pick a day")
    bad(do("event", "save", **{**dentist, "date": "soon"}), "ould not read the date")
    bad(do("event", "save", **{**dentist, "days": ["WE"], "until": "2026-12-01"}), "last day")
    bad(do("event", "save", **{**dentist, "start": "18:00", "end": "19:00"}), "conflicts with Dinner")
    bad(do("event", "save", id="nope", **dentist), "isn't there any more")
    bad(do("event", "delete", id="nope"), "isn't there any more")
    bad(do("event", "delete", id="Orthodontist"), "isn't there any more")          # ids only, never a title
    bad(do("event", "explode"), "don't know")
    late = do("event", "save", **{**dentist, "title": "Movie", "start": "22:00", "end": "00:00"})
    bad(late, "conflicts with Sleep")                                              # midnight = the end of the day
    good(do("event", "delete", id=ev["id"]))
    assert not events("Orthodontist")

    # An old overlap (edited by hand in the file) must not block renaming.
    data = store._load()
    data["events"] += [{"id": "aaaa", "title": "One", "kind": "flexible", "date": "2026-12-12", "start": "10:00", "end": "11:00"},
                       {"id": "bbbb", "title": "Two", "kind": "flexible", "date": "2026-12-12", "start": "10:30", "end": "11:30"}]
    store._save(data)
    two = dict(title="Second", date="2026-12-12", start="10:30", end="11:30", days=[], until="", kind="flexible")
    good(do("event", "save", id="bbbb", **two))
    bad(do("event", "save", id="bbbb", **{**two, "start": "10:15"}), "conflicts with One")

    # --- fixed events and school: the click is the yes, no popup
    good(do("event", "save", **{**dentist, "title": "Robotics", "days": ["MO"], "date": "", "kind": "fixed"}))
    rob = events("Robotics")[0]
    assert rob["kind"] == "fixed" and rob["days"] == ["MO"] and "date" not in rob
    good(do("event", "save", id=rob["id"], **{**dentist, "title": "Robotics", "days": ["TU"], "date": "", "kind": "flexible"}))
    assert events("Robotics")[0]["kind"] == "flexible"
    assert school.set_school(["MO", "TU"], "07:30", "14:15")[0]
    sc = dict(title="School", date="", start="08:00", end="14:30", days=["MO", "TU", "FR"], until="", kind="fixed")
    good(do("event", "save", id="school", **sc))
    assert school.school_times() == {"days": ["MO", "TU", "FR"], "start": "08:00", "end": "14:30"}
    assert events("School")[0]["school"] is True and events("School")[0]["remind"] is False      # the rest is kept
    bad(do("event", "save", id="school", **{**sc, "days": [], "date": "2026-12-08"}), "school day")
    good(do("event", "delete", id="school"))
    assert school.school_times() is None

    # --- tasks
    essay = dict(title="History essay", due="2026-12-11", due_time="", minutes=180, importance="high")
    said = good(do("task", "save", **essay))
    assert said.startswith("Added History essay. History essay: planned ") and ". ." not in said and ".." not in said, said
    t = task("History essay")
    assert t["estimate"] == 180 and t["importance"] == "high" and events("History essay")
    shown = Sch.week_view()["tasks"][0]
    assert shown["due_date"] == "2026-12-11" and shown["importance"] == "high" and shown["due_time"] == ""
    bad(do("task", "save", **{**essay, "title": ""}), "title")
    bad(do("task", "save", **{**essay, "due": ""}), "due")
    bad(do("task", "save", **{**essay, "minutes": 0}), "How long")
    bad(do("task", "save", **{**essay, "minutes": "x"}), "How long")
    bad(do("task", "save", **{**essay, "due": "2026-12-01"}), "already passed")
    bad(do("task", "save", **essay), "already an open task")
    good(do("task", "save", id=t["id"], **{**essay, "title": "Great essay", "minutes": 120, "due_time": "08:00"}))
    t = task("Great essay")
    assert t["estimate"] == 120 and t["due_time"] == "08:00" and not events("History essay") and events("Great essay")
    good(do("task", "save", id=t["id"], **{**essay, "title": "Great essay", "minutes": 120}))
    assert task("Great essay")["due_time"] == ""                                       # an empty box clears it
    bad(do("task", "save", id=t["id"], **{**essay, "due": "2026-12-01"}), "already passed")

    # Taking time from a high-priority task: says why, changes nothing, and works on the second press.
    before = store.schedule_file().read_text()
    session = events("Great essay")[0]
    r = do("event", "delete", id=session["id"])
    assert not r["ok"] and r["ask"] and "Great essay" in r["text"] and "Still go ahead" not in r["text"], r
    assert store.schedule_file().read_text() == before
    good(do("event", "delete", id=session["id"], sure=True))
    assert session["id"] not in {e["id"] for e in events("Great essay")}
    over = dict(dentist, title="Concert", date=events("Great essay")[0]["date"],
                start=events("Great essay")[0]["start"], end=events("Great essay")[0]["end"])
    r = do("event", "save", **over)
    assert r["ask"] and not events("Concert"), r
    good(do("event", "save", sure=True, **over))
    assert len(events("Concert")) == 1
    # Moving a planned session keeps it part of the task; its title can't be changed from there.
    session = events("Great essay")[0]
    good(do("event", "save", sure=True, id=session["id"], title="x", date="2026-12-10", start="20:00", end="21:00"))
    moved = next(e for e in events("Great essay") if e["id"] == session["id"])
    assert (moved["date"], moved["start"], moved["task"]) == ("2026-12-10", "20:00", t["id"]) and "auto" not in moved

    # Done, a wrong click undone (the progress comes back), delete.
    Sch.log_task_progress(t["id"], minutes=30)
    good(do("task", "done", id=t["id"]))
    assert task("Great essay")["status"] == "done" and next(x for x in Sch.week_view()["tasks"])["done"]
    good(do("task", "done", id=t["id"]))                                               # twice changes nothing
    good(do("task", "reopen", id=t["id"]))
    assert task("Great essay")["status"] == "open" and task("Great essay")["done"] == 30
    good(do("task", "delete", id=t["id"]))
    assert not store._load()["tasks"] and not [e for e in store._load()["events"] if e.get("task")]
    bad(do("task", "done", id=t["id"]), "isn't there any more")

    # --- one day of a repeating event: change it, skip it, put it back
    band = dict(title="Band", date="", start="16:30", end="17:30", days=["MO", "WE"], until="", kind="fixed")
    good(do("event", "save", **band))
    bid = events("Band")[0]["id"]

    def on(day):
        d = next(x for x in Sch.week_view(day)["days"] if x["date"] == day)
        return [e["start"] for e in d["events"] if e["title"] == "Band"], [x["title"] for x in d["skipped"]]

    assert "Wed Dec 9 only" in good(do("event", "delete", id=bid, only="2026-12-09"))
    assert on("2026-12-09") == ([], ["Band"]) and on("2026-12-07")[0] == on("2026-12-16")[0] == ["16:30"]
    bad(do("event", "delete", id=bid, only="2026-12-09"), "isn't on Wed Dec 9")              # already skipped
    bad(do("event", "delete", id=bid, only="2026-12-10"), "isn't on Thu Dec 10")
    good(do("event", "save", title="Movie", date="2026-12-09", start="16:30", end="17:00"))   # the time is really free
    bad(do("event", "restore", id=bid, only="2026-12-09"), "conflicts with Movie")
    good(do("event", "delete", id=events("Movie")[0]["id"]))
    assert good(do("event", "restore", id=bid, only="2026-12-09")) == "Band is back on Wed Dec 9."
    assert on("2026-12-09") == (["16:30"], []) and "skip" not in events("Band")[0]
    bad(do("event", "restore", id=bid, only="2026-12-09"), "othing was skipped")

    one = {**band, "id": bid, "only": "2026-12-09", "date": "2026-12-09"}
    assert good(do("event", "save", **one)) == "Nothing changed." and len(events("Band")) == 1
    good(do("event", "save", **{**one, "start": "17:00", "end": "18:00"}))                    # later, that day only
    assert on("2026-12-09") == (["17:00"], []) and on("2026-12-16")[0] == ["16:30"]
    stand_in = next(e for e in events("Band") if e.get("of") == bid)
    assert stand_in["of_date"] == "2026-12-09" and stand_in["kind"] == "fixed" and "days" not in stand_in
    before = store.schedule_file().read_text()
    bad(do("event", "save", **{**one, "only": "2026-12-14", "date": "2026-12-14", "start": "18:00", "end": "19:00"}), "conflicts with Dinner")
    assert store.schedule_file().read_text() == before                                       # refused = nothing skipped
    good(do("event", "restore", id=bid, only="2026-12-09"))
    assert on("2026-12-09")[0] == ["16:30"] and len(events("Band")) == 1                      # the stand-in is gone
    good(do("event", "save", **{**one, "date": "2026-12-10"}))                                # moved to Thursday
    assert on("2026-12-09") == ([], []) and on("2026-12-10")[0] == ["16:30"]
    good(do("event", "delete", id=bid))                                                       # every week: all of it
    assert not events("Band")
    # School: a half day keeps the timetable as it is.
    school.set_school(["MO", "TU", "WE"], "07:30", "14:15")
    good(do("event", "save", id="school", only="2026-12-08", title="School", date="2026-12-08", start="07:30", end="11:00", kind="fixed"))
    assert school.school_times() == {"days": ["MO", "TU", "WE"], "start": "07:30", "end": "14:15"}
    half = next(e for d in Sch.week_view("2026-12-08")["days"] if d["date"] == "2026-12-08" for e in d["events"] if e["title"] == "School")
    assert half["end"] == "11:00"
    good(do("event", "delete", id="school"))

    # The same by talking.
    import QuickPaths
    QuickPaths.PERSONA_ON_WRITES = False
    Q, popups = QuickPaths.quick_reply, []
    filesystem.ask_permission = lambda *a: popups.append(a) or True
    Sch.add_event(title="Robotics club", start="16:30", end="17:30", repeat_days="mon,wed", kind="fixed")
    Sch.add_event(title="Piano", start="19:00", end="19:30", repeat_days="tue")
    popups.clear()
    assert 'say "skip Robotics club on"' in Q("remove robotics from my schedule")           # no day: explains both ways
    skips = lambda t: events(t)[0].get("skip", [])
    for ask, title, day in [("Skip robotics on Wednesday", "Robotics club", "2026-12-09"),
                            ("robotics is cancelled on December 14", "Robotics club", "2026-12-14"),
                            ("cancel robotics next Wednesday", "Robotics club", "2026-12-09"),
                            ("Hey Iris, can you skip piano tomorrow?", "Piano", "2026-12-08"),
                            ("piano got cancelled", "Piano", "2026-12-08"),                   # no day: the next one
                            ("there's no piano tomorrow", "Piano", "2026-12-08"),
                            ("robotics is canceled today.", "Robotics club", "2026-12-07"),
                            ("I'm skipping robotics today", "Robotics club", "2026-12-07")]:
        reply = Q(ask)
        assert reply and reply.startswith(f"Skipped {title} on ") and skips(title) == [day], (ask, reply, skips(title))
        again = Q({"Piano": "piano is back on", "Robotics club": "put robotics back"}[title])
        assert again and " is back on " in again and not skips(title), (ask, again)
    assert popups and all("one day of a fixed event" in p[0] for p in popups)                 # fixed: still asks
    filesystem.ask_permission = lambda *a: False
    assert Q("skip robotics on Wednesday") == "Okay, I left it as it was." and not skips("Robotics club")
    filesystem.ask_permission = lambda *a: True
    assert Q("robotics is cancelled Monday and Wednesday").count("Skipped") == 2
    for other in ["is robotics cancelled tomorrow?", "skip the small talk", "skip this song", "no problem", "no thanks",
                  "I have no idea", "I missed you", "delete piano every week for good", "robotics is on Wednesday",
                  "remove piano from my schedule", "I don't have time", "skip chess on Friday"]:
        parsed = Sch.parse_skip_request(other)
        assert not parsed or not Sch.find_repeats(**parsed), (other, parsed)
    # The tools the model uses, on one day.
    pid = events("Piano")[0]["id"]
    assert Sch.update_event(pid, start="20:00", end="20:30", only_on="2026-12-08").startswith("Updated")
    assert events("Piano")[0]["start"] == "19:00" and events("Piano")[1]["start"] == "20:00"
    assert Sch.delete_event(pid, only_on="2026-12-15").startswith("Skipped") and skips("Piano") == ["2026-12-08", "2026-12-15"]
    # The real model leaves only_on out: a date means that day, and deleting every week must be said.
    from ToolSchemas import FUNCTIONS
    assert FUNCTIONS["update_event"](event_id="Robotics club", date="2026-12-21", start="16:00", end="17:00").startswith("Updated")
    assert events("Robotics club")[0]["start"] == "16:30" and "2026-12-21" in skips("Robotics club")
    r = FUNCTIONS["update_event"](event_id=events("Robotics club")[0]["id"], date="2026-12-24")
    assert r.startswith("Error") and "only_on" in r and "date" not in events("Robotics club")[0]
    n = len(events("Piano"))
    r = FUNCTIONS["delete_event"](event_id=pid)
    assert r.startswith("Error") and '"all"' in r and len(events("Piano")) == n
    assert FUNCTIONS["delete_event"](event_id=pid, only_on="2026-12-22").startswith("Skipped")
    assert FUNCTIONS["delete_event"](event_id=pid, only_on="all").startswith("Deleted") and not events("Piano")
    assert Sch.add_event(title="Nap", start="15:00", end="15:30", date="2026-12-12").startswith("Added")
    assert Sch.delete_event("Nap", only_on="2026-12-12").startswith("Deleted")                # doesn't repeat: just deleted
    Sch.delete_event("Robotics club")

    # By voice nothing changed: a fixed event still asks, and the click mode never leaks into it.
    asked = []
    filesystem.ask_permission = lambda *a: asked.append(a) or False
    assert "declined" in Sch.add_event(title="Band", start="16:00", end="17:00", date="2026-12-18", kind="fixed")
    assert len(asked) == 1 and not events("Band")
    # Moving a planned session by voice used to crash (a name clash in update_event).
    filesystem.ask_permission = lambda *a: True
    Sch.add_task("Lab report", "2026-12-14", hours=1)
    lab = events("Lab report")[0]
    assert Sch.update_event(lab["id"], date="2026-12-12", start="14:00", end="15:00").startswith("Updated")
print("PASS edit rules")

# --- the server: one answer per change, the week that was open, and no freeze while a Yes/No is waiting
import Server as S
from fastapi.testclient import TestClient
filesystem.ask_permission = real_ask
S.session.greeted = True
S.warm_model = lambda *a: None


def until(ws, kind):
    for _ in range(60):
        m = ws.receive_json()
        if m["type"] == kind:
            return m
    raise AssertionError(f"no {kind} message")


with TestClient(S.app) as c, c.websocket_connect("/ws", headers={"origin": f"http://127.0.0.1:{S.PORT}"}) as ws:
    new = {"what": "event", "do": "save", "title": "Far away", "date": "2030-05-15", "start": "15:00", "end": "16:00", "days": []}
    ws.send_json({"type": "schedule_edit", "req": "r1", "start": "2030-05-12", "change": new})
    m = until(ws, "schedule_edited")
    assert m["req"] == "r1" and m["ok"], m
    week = until(ws, "schedule")
    assert week["start"] == "2030-05-12" and "Far away" in [e["title"] for d in week["days"] for e in d["events"]]
    for junk in ({"change": None}, {"change": {"what": "event", "do": "save", "days": "MO", "title": "x", "start": "1", "end": "2"}}, {}):
        ws.send_json({"type": "schedule_edit", "req": "r2", **junk})
        assert until(ws, "schedule_edited")["ok"] is False
    # Iris asks a Yes/No while holding the schedule; opening the tab meanwhile must not block the answer.
    out = {}
    worker = threading.Thread(target=lambda: out.update(r=Sch.add_event(title="Band", start="16:00", end="17:00", date="2030-05-16", kind="fixed")))
    worker.start()
    ask = until(ws, "confirm")
    ws.send_json({"type": "list_schedule"})
    ws.send_json({"type": "confirm_answer", "id": ask["id"], "ok": True})
    worker.join(10)
    assert out.get("r", "").startswith("Added"), out
print("PASS edit server")
