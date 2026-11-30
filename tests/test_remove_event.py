"""Removing one event by what you say: by time ('remove the time block from 6pm - 7pm'), by name
('remove Time from my schedule'), or both. Removal sentences are never read as 'add' requests.
Run:  python tests/test_remove_event.py"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from freezegun import freeze_time

with freeze_time("2026-11-30 10:19:00"):                          # a Monday
    import QuickPaths
    from Schedule import events, parsers
    QuickPaths.PERSONA_ON_WRITES = False
    Q = QuickPaths.quick_reply

    # The bug: 'block' made this an add request, and nothing could remove by time.
    assert not parsers.sounds_like_add("Remove the time block from 6pm - 7pm")
    assert parsers.parse_add_request("remove the time block from 6pm to 7pm") is None
    assert parsers.parse_remove_event("Remove the time block from 6pm - 7pm") == \
        {"name": "time block", "start": 18 * 60, "end": 19 * 60, "day": "today", "every_week": False}

    events.add_event(title="Time", start="19:00", end="20:00", date="today")
    assert Q("Remove the time block from 7pm - 8pm").startswith("Deleted event: Time 7:00 PM-8:00 PM")

    # By name only, and by time only.
    events.add_event(title="Time", start="20:00", end="21:00", date="today")
    assert Q("remove Time from my schedule").startswith("Deleted event: Time 8:00 PM")
    events.add_event(title="Physics review", start="15:00", end="16:00", date="today")
    assert Q("delete the thing at 3:30 pm").startswith("Deleted event: Physics review")

    # Tomorrow, not today.
    events.add_event(title="Gym", start="16:00", end="17:00", date="tomorrow")
    assert Q("cancel the 4 pm gym today").startswith("There is nothing")
    assert Q("cancel the 4 pm gym tomorrow").startswith(("Deleted event: Gym", "Cleared Tue Dec 1: 1 session (Gym)"))

    # Two at once: ask which. A weekly event: only with "every week".
    events.add_event(title="Reading", start="15:00", end="15:30", date="today")
    events.add_event(title="Reading notes", start="16:00", end="16:30", date="today")
    assert Q("remove reading from my schedule").startswith("Which one should I remove")
    events.add_event(title="Piano", start="17:00", end="17:30", repeat_days="mon,wed")
    reply = Q("remove piano from my schedule")
    assert "repeats every week" in reply and 'delete Piano every week' in reply
    assert Q("delete Piano every week").startswith("Deleted event: Piano")

    # Protected time and empty slots get a plain answer; anything unclear goes to the model.
    assert "protected time" in Q("delete the dinner at 6")
    assert Q("remove the thing at 4:30 pm") == "There is nothing on your schedule at 4:30 PM on Mon Nov 30."
    assert Q("remove the unicorn meeting from my schedule") is None
    assert parsers.parse_remove_event("what can I remove from my schedule") is None

    # Adding still works, including 'time block' as a name.
    assert Q("add a time block from 8pm to 9pm").startswith("Added flexible event: Time block 8:00 PM")
    assert Q("block off time from 9:30pm to 10pm").startswith("Added flexible event: Blocked time")
print("PASS remove event")
