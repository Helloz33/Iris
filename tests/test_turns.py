"""'When's my quiz?' is answered from the tasks and the schedule (never the web), and a turn that is stopped
while it is still thinking is cancelled: no more tools, not remembered, and the next turn waits for it.
Clock frozen, temporary data folder, the model replaced.
Run:  python tests/test_turns.py"""
import sys, tempfile, threading, time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from freezegun import freeze_time

clock = freeze_time("2026-11-30 12:00:00")       # Monday noon
clock.start()
import Agent, Memory, QuickPaths
from ToolSchemas import FUNCTIONS


# --- "when's my quiz?" -----------------------------------------------------------------------------
assert FUNCTIONS["add_task"](title="Bio quiz", due="friday", minutes=60).startswith("Added task")
assert FUNCTIONS["add_event"](title="Dentist", date="2026-12-02", start="15:00", end="16:00").startswith("Added")
when = QuickPaths._quick_when
assert when("Iris when's my quiz") == "Bio quiz is due Fri Dec 4.", when("Iris when's my quiz")
assert when("when is the bio quiz due?") == "Bio quiz is due Fri Dec 4."
assert when("when is my dentist appointment?") == "Dentist is Wed Dec 2 at 3:00 PM.", when("when is my dentist appointment?")
assert when("when's my history test").startswith("I don't see a history test")
for other in ["when is the next solar eclipse", "when is my birthday", "what's due this week", "add a quiz on friday"]:
    assert when(other) is None, other
# Through the whole turn: no model, no web search.
Agent.Llm.chat = lambda *a, **k: (_ for _ in ()).throw(AssertionError("the model was asked"))
assert Agent.run_turn("when's my quiz?") == "Bio quiz is due Fri Dec 4."

# --- a repeating event: the model leaves out which day (the real one does), so the user's words decide ---------
from Schedule import store
def model_calls(name, **args):
    """The model calls this tool once, then says it's done."""
    steps = [SimpleNamespace(content="", role="assistant", tool_calls=[SimpleNamespace(function=SimpleNamespace(name=name, arguments=args))]),
             SimpleNamespace(content="Okay.", tool_calls=[], role="assistant")]
    Agent.Llm.chat = lambda *a, **k: SimpleNamespace(message=steps.pop(0))
def robotics(): return [e for e in store._load()["events"] if e["title"] == "Robotics"]
def again():
    for e in robotics():
        FUNCTIONS["delete_event"](event_id=e["id"], only_on="all") if e.get("days") else None
    assert FUNCTIONS["add_event"](title="Robotics", start="17:00", end="18:00", repeat_days="mon,wed").startswith("Added")
Agent._phrase = QuickPaths.phrase = lambda text, *a, **k: text
for words, gone in [("coach said robotics isn't happening this Wednesday, take that one off", False),
                    ("I quit robotics, take it off my schedule", True)]:
    for extra in ({}, {"only_on": "all"}):                     # "all" from the model doesn't beat a day you named
        again(); model_calls("delete_event", event_id="Robotics", **extra); Agent.run_turn(words)
        assert (not robotics()) if gone else robotics()[0].get("skip") == ["2026-12-02"], (words, extra, robotics())
again(); model_calls("delete_event", event_id="Robotics")
said = Agent.run_turn("take robotics off my schedule please buddy")
assert "repeats every Monday and Wednesday" in said and "every week" in said and "skip" not in robotics()[0], said
model_calls("update_event", event_id="Robotics", start="18:45", end="19:45")
Agent.run_turn("this Wednesday robotics runs from 6:45 to 7:45 pm instead, just this once")
assert [(e.get("days"), e["start"]) for e in robotics()] == [(["MO", "WE"], "17:00"), (None, "18:45")], robotics()
model_calls("update_event", event_id=robotics()[0]["id"], start="17:15", end="18:00")
Agent.run_turn("from now on robotics starts at 5:15")
assert robotics()[0]["start"] == "17:15"
store._save({**store._load(), "events": []})
Memory.history.clear()

# --- "move the dentist to 5": a smaller model adds a second event (Qwen2.5 in LM Studio did) ------------------
def dentist(): return [(e["date"], e["start"], e["end"]) for e in store._load()["events"] if "entist" in e["title"]]
def move(words, title="Dentist appointment", tool="add_event", **args):
    """One dentist visit on Friday 3-4 pm; the model wrongly calls add_event for these words."""
    store._save({**store._load(), "events": []})
    assert FUNCTIONS["add_event"](title="Dentist visit", date="2026-12-04", start="15:00", end="16:00").startswith("Added")
    model_calls(tool, **({"title": title} if tool == "add_event" else {}), **args)
    return Agent.run_turn(words)
FRI, SAT = "2026-12-04", "2026-12-05"
move("could you shift that dentist visit so it starts at 5 pm", date="2026-11-30", start="17:00", end="17:30")
assert dentist() == [(FRI, "17:00", "18:00")], dentist()        # moved, same length, not to the day the model made up
move("move my dentist appointment to saturday at 2", date=SAT, start="14:00", duration_minutes=60)
assert dentist() == [(SAT, "14:00", "15:00")], dentist()
move("reschedule the dentist, 5 pm until 5:30", start="17:00", end="17:30")
assert dentist() == [(FRI, "17:00", "17:30")], dentist()
move("move it to a new time, 5 pm", start="17:00", end="18:00")
assert dentist() == [(FRI, "17:00", "18:00")], dentist()
# The right tool, but a made-up name, day or length.
for id_ in ("dentist-visit", "dentist appointment", "Dentist visit"):
    move("move my dentist appointment to 5 pm", tool="update_event", event_id=id_, date="2026-11-30", start="17:00", end="18:30")
    assert dentist() == [(FRI, "17:00", "18:00")], (id_, dentist())
move("can you push the dentist back an hour", tool="update_event", event_id="dentist", start="tomorrow")
assert dentist() == [(FRI, "16:00", "17:00")], dentist()
move("move the dentist 30 minutes earlier", tool="update_event", event_id="dentist", start="15:30")
assert dentist() == [(FRI, "14:30", "15:30")], dentist()
move("the dentist is only 30 minutes long", tool="update_event", event_id="dentist appointment", end="15:30")
assert dentist() == [(FRI, "15:00", "15:30")], dentist()
move("change the dentist to 5 pm for 2 hours", tool="update_event", event_id="dentist", start="17:00", end="19:00")
assert dentist() == [(FRI, "15:00", "16:00")], dentist()       # runs into dinner: refused, nothing changed
move("move the dentist to saturday", tool="update_event", event_id="dentist", date=SAT)
assert dentist() == [(SAT, "15:00", "16:00")], dentist()
# The model counts "Saturday" wrong: the day comes from the words, and so does what Iris says.
for words in ("reschedule the dentist to saturday at 2 pm", "move friday's dentist to saturday at 2 pm"):
    said = move(words, tool="update_event", event_id="dentist", date="2026-12-09", start="14:00")
    assert dentist() == [(SAT, "14:00", "15:00")], (words, dentist())
    assert said == "Done. Dentist visit is now Sat Dec 5, 2:00 PM to 3:00 PM.", said
move("move the dentist to saturday after next at 2 pm", tool="update_event", event_id="dentist", date="2026-12-12", start="14:00")
assert dentist() == [("2026-12-12", "14:00", "15:00")], dentist()
assert move("move the dentist to 5 pm and tell me a joke", start="17:00") == "Okay."       # more was asked: the model answers
# Date and time in one ("2026-12-09T14:00"), as Qwen2.5 writes it.
move("reschedule the dentist to saturday at 2 pm", start="2026-12-09T14:00", end="2026-12-09T15:00", kind="fixed")
assert dentist() == [(SAT, "14:00", "15:00")], dentist()
assert Agent._split_times({"start": "2026-12-09T14:00:00Z", "end": "15:00"}) == {"start": "14:00", "end": "15:00", "date": "2026-12-09"}
# The change failed, but the model says it worked: never repeated to the user.
def lies(*texts):
    steps = [SimpleNamespace(content="", role="assistant", tool_calls=[SimpleNamespace(function=SimpleNamespace(
        name="update_event", arguments={"event_id": "dentist", "start": "teatime"}))])]
    steps += [SimpleNamespace(content=t, tool_calls=[], role="assistant") for t in texts]
    Agent.Llm.chat = lambda *a, **k: SimpleNamespace(message=steps.pop(0))
    return Agent.run_turn("move the dentist to teatime")
move("move the dentist to saturday", tool="update_event", event_id="dentist", date=SAT)
claim = "I've rescheduled your dentist appointment to teatime. Is that correct, sir?"
said = lies(claim, claim)
assert said.startswith("That didn't work, so nothing changed: could not read the time"), said
assert lies(claim, "What time is teatime?") == "What time is teatime?"
assert dentist() == [(SAT, "15:00", "16:00")], dentist()
assert not Agent._claims_schedule_change("Physics is at 5 now. Want me to move it?", "move physics")
claims = lambda text: Agent._claims_schedule_change(text, "reschedule the dentist to saturday at 2 pm")
assert claims("Sure, I'll reschedule your dentist appointment to Saturday at 2 PM. Done, sir.")
assert claims("I'll move it to Saturday at 2 PM.")
assert not claims("I'll move it once you tell me the time.") and not claims("Which dentist visit do you mean?")
assert not Agent._claims_schedule_change("I'll add that photosynthesis needs light.", "how do plants grow")
# Really a new event: said so, or nothing by that name is there.
move("add another dentist visit saturday at 2", date=SAT, start="14:00", end="15:00")
assert dentist() == [(FRI, "15:00", "16:00"), (SAT, "14:00", "15:00")], dentist()
move("move night with friends, saturday at 7", title="Movie night", date=SAT, start="19:00", end="21:00")
assert len(store._load()["events"]) == 2 and dentist() == [(FRI, "15:00", "16:00")]
# Two by that name: ask, unless the words name the day of one of them.
assert FUNCTIONS["add_event"](title="Dentist check", date="2026-12-07", start="15:00", end="16:00").startswith("Added")
model_calls("add_event", title="Dentist", start="17:00", end="18:00")
said, before = Agent.run_turn("move the dentist to 5 pm"), dentist()
assert said.startswith("Which one do you mean:") and "Dentist check" in said and len(before) == 2, said
store._save({**store._load(), "events": []})
Memory.history.clear()

# --- a stopped turn is cancelled ---------------------------------------------------------------------
Memory.history.clear()
inside, release, ran = threading.Event(), threading.Event(), []


def slow_model(model, messages, tools=None, options=None):
    if messages[-1]["content"].endswith("first"):
        inside.set()
        release.wait(5)                           # still "thinking" when the user stops it
        call = SimpleNamespace(function=SimpleNamespace(name="create_file", arguments={"path": "x.txt", "content": "x"}))
        return SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call], role="assistant"))
    return SimpleNamespace(message=SimpleNamespace(content="Second answer.", tool_calls=[], role="assistant"))


Agent.Llm.chat = slow_model
Agent.FUNCTIONS["create_file"] = lambda **kw: ran.append(kw) or "Created Test/x.txt"
first = {}
t1 = threading.Thread(target=lambda: first.setdefault("reply", Agent.run_turn("first")))
t1.start()
assert inside.wait(5)
Agent.cancel()                                    # the user stopped it (or started a new turn)
second = {}
t2 = threading.Thread(target=lambda: second.setdefault("reply", Agent.run_turn("second")))
t2.start()
time.sleep(0.2)
assert "reply" not in second                      # waits for the first turn instead of running beside it
release.set()
t1.join(5); t2.join(5)
assert first["reply"] == "" and not ran           # cancelled: the file was never created
assert second["reply"] == "Second answer."
assert Memory.history.snapshot() == [("second", "Second answer.")]

# A cancel with nothing running doesn't spoil the next turn.
Agent.cancel()
assert Agent.run_turn("third") == "Second answer."

clock.stop()
print("PASS turns")
