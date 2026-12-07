"""'How is my schedule looking today?' is answered from the real schedule (the model once said "nothing scheduled"
on a full day). Temporary data folder, frozen clock. Run:  python tests/test_day.py"""
import sys, tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from freezegun import freeze_time
from Schedule import events
import QuickPaths

with freeze_time("2026-12-07 15:30:00"):          # Monday afternoon
    assert events.add_event(title="Lunch", date="2026-12-07", start="12:00", end="12:30").startswith("Added")
    assert events.add_event(title="Club", date="2026-12-07", start="14:15", end="18:00").startswith("Added")
    assert events.add_event(title="Calculus test", date="2026-12-07", start="20:00", end="21:00").startswith("Added")
    assert events.add_event(title="Gym", date="2026-12-08", start="14:15", end="16:00").startswith("Added")

    today = QuickPaths.quick_reply("How is my schedule looking today?")
    assert today == "Still today: Club until 6:00 PM, then Calculus test at 8:00 PM.", today   # Lunch is over
    for ask in ["what do I have today", "how's my day looking", "what's on my schedule", "what am I doing tonight"]:
        assert QuickPaths.quick_reply(ask) == today, ask
    assert QuickPaths.quick_reply("what's my schedule for tomorrow?") == "Tomorrow: Gym at 2:15 PM."
    assert QuickPaths.quick_reply("what does my day look like on Thursday") == "Nothing is scheduled on Thursday."

    # Not schedule questions: left to the other paths / the model.
    for other in ["what's on my screen", "what's my week look like", "what do I have due this week"]:
        assert not QuickPaths._DAY_ASK.match(other), other

with freeze_time("2026-12-07 21:30:00"):          # after the last event
    assert events.day_summary("today") == "That's everything for today: nothing else is scheduled."

print("PASS day")
