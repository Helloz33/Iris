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
