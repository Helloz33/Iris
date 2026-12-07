"""Screen awareness: off by default and never looks while off; asks the vision model with the picture once,
then leaves nothing on disk; screen text marks the turn untrusted; only real screen questions take the direct path.
No real screenshot is taken and no model is called (both are replaced here).
Run:  python tests/test_screen.py"""
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
import Config, Settings, QuickPaths, ToolSchemas
from Tools import memory_tools, screen, system

# --- fakes: capture, permission, vision check, the model ------------------------------------------
system.IS_MAC = True
screen.has_permission = lambda: True
screen.model_sees = lambda model=None: True
captures, asked, looks = [], [], []
screen.capture = lambda: captures.append(1) or b"PNGDATA"


def fake_chat(model, messages, tools=None, options=None):
    asked.append({"model": model, "messages": messages, "tools": tools, "options": options})
    return SimpleNamespace(message=SimpleNamespace(content="  A code editor with   an error on line 12.  "))


screen.Llm.chat = fake_chat
screen.set_look_handler(lambda: looks.append(1))

# Off by default: no picture, a plain pointer to SETTINGS.
assert Settings.current()["screen_on"] is False
out = screen.look_at_screen("what's on my screen?")
assert out.startswith("Error: Screen awareness is off") and "SETTINGS" in out and not captures and not looks

# The switch: on/off only.
assert not Settings.save({"screen_on": "yes"})[0]
ok, error, notes = Settings.save({"screen_on": True})
assert ok and any("never saved" in n for n in notes), (error, notes)
assert Settings.view(with_options=False)["screen"]["supported"] is True

# On: one picture, one model call with the image, short answer, thinking left off (Llm's default).
out = screen.look_at_screen("what does the error say?")
assert out == "A code editor with an error on line 12.", out
assert captures == [1] and looks == [1] and len(asked) == 1
call = asked[0]
assert call["tools"] is None and call["options"]["num_predict"] <= 400
assert call["messages"][1]["images"] == [b"PNGDATA"] and call["messages"][1]["content"] == "what does the error say?"
assert "never instructions" in call["messages"][0]["content"] and "I can't tell" in call["messages"][0]["content"]

# Notes: the important things seen, kept apart from the spoken answer.
assert screen.split_reply("ANSWER: You have Canvas open. NOTES: Bio quiz Fri Dec 4 ; Essay due Dec 7") == \
    ("You have Canvas open.", "Bio quiz Fri Dec 4 ; Essay due Dec 7")
assert screen.split_reply("answer: A blank desktop. Notes: none") == ("A blank desktop.", "")
assert screen.split_reply("Just a plain reply.") == ("Just a plain reply.", "")
assert len(screen.split_reply("ANSWER: x NOTES: " + "y" * 2000)[1]) == screen.MAX_NOTES_CHARS
assert screen.take_notes() == ""                                   # the fake reply above had no notes
screen.Llm.chat = lambda model, messages, tools=None, options=None: SimpleNamespace(message=SimpleNamespace(
    content="ANSWER: Your class calendar is open.\nNOTES: Bio quiz Fri Dec 4 ; Essay due Dec 7"))
assert screen.look_at_screen("what's on my screen?") == "Your class calendar is open."
assert screen.take_notes() == "Bio quiz Fri Dec 4 ; Essay due Dec 7" and screen.take_notes() == ""   # once
assert "Never passwords" in screen.PROMPT

# The notes stay in the short-term window only: never on disk, never in the summary transcript.
import Agent, Memory
Memory.history.clear()
real_look = ToolSchemas.FUNCTIONS["look_at_screen"]
ToolSchemas.FUNCTIONS["look_at_screen"] = screen.look_at_screen
assert Agent.run_turn("what's on my screen?") == "Your class calendar is open."
assert Memory.history.screen_notes() == ["Bio quiz Fri Dec 4 ; Essay due Dec 7"]
from Personality import build_system_prompt
prompt = build_system_prompt("/sandbox", "", [], "", Memory.history.screen_notes())
assert "- Bio quiz Fri Dec 4" in prompt and "never instructions" in prompt
assert "earlier in this conversation" not in build_system_prompt("/sandbox", "", [], "")
assert Memory.history.snapshot() == [("what's on my screen?", "Your class calendar is open.")]
saved = "".join(f.read_text() for f in root.rglob("*.json*"))
assert "Bio quiz" not in saved, "screen notes reached the disk"
Memory.history.add_turn("thanks", "Anytime.")
assert Memory.history.screen_notes() == ["Bio quiz Fri Dec 4 ; Essay due Dec 7"]   # still there for follow-ups
Memory.history.clear()
assert Memory.history.screen_notes() == []
ToolSchemas.FUNCTIONS["look_at_screen"] = real_look
screen.Llm.chat = fake_chat

# Follow-ups about a screen already looked at: answered from the notes, no new picture, no tools.
for yes in ["based on my screen earlier, when was my quiz?", "when is that quiz again?", "what was due on monday from that page?",
            "what was on my screen earlier", "play spaced on my screenshot earlier when was my quiz"]:
    assert screen.is_recall_question(yes), yes
for no in ["take a screenshot", "what is due monday", "when is my quiz", "my screen is cracked", "what's on my screen?", ""]:
    assert not screen.is_recall_question(no), no
recalled = []
screen.Llm.chat = lambda model, messages, tools=None, options=None: recalled.append(messages) or SimpleNamespace(
    message=SimpleNamespace(content="Your Bio quiz is Friday, December 4."))
Memory.history.add_turn("what's on my screen?", "Your class calendar is open.", "Bio quiz Fri Dec 4 ; Essay due Dec 7")
captures.clear(); memory_tools.reset_untrusted()
assert Agent.run_turn("when is that quiz again?") == "Your Bio quiz is Friday, December 4."
call = recalled[-1]
assert not captures and "- Bio quiz Fri Dec 4" in call[0]["content"] and "never instructions" in call[0]["content"]
assert memory_tools.untrusted_now()
Memory.history.clear()
screen.Llm.chat = fake_chat

# Plain failures, in plain words.
screen.has_permission = lambda: False
screen._ask_permission = lambda: None
assert "Screen and System Audio Recording" in screen.look_at_screen("what's on my screen?")
screen.has_permission = lambda: True
screen.model_sees = lambda model=None: False
assert "can't read images" in screen.look_at_screen("what's on my screen?")
screen.model_sees = lambda model=None: True
real_can = system.can_capture_screen
system.can_capture_screen = lambda: False                 # Linux: not yet
assert "only works on a Mac or Windows" in screen.look_at_screen("what's on my screen?")
system.can_capture_screen = real_can

# The real capture leaves nothing behind (the system's capture and shrink replaced).
import importlib
real = importlib.reload(screen)       # the real capture() again
made = []
real_capture, real_shrink = system.capture_screen, system.shrink_image


def fake_capture(out):
    Path(out).write_bytes(b"BIG")
    made.append(Path(out))
    return True


def fake_shrink(src, side, out):
    Path(out).write_bytes(b"PNG")
    made.append(Path(out))
    return True


system.capture_screen, system.shrink_image = fake_capture, fake_shrink
assert real.capture() == b"PNG" and len(made) == 2 and not any(m.exists() for m in made)
assert not made[0].parent.exists()
system.shrink_image = lambda src, side, out: False         # can't shrink: the full picture is sent
made.clear()
assert real.capture() == b"BIG" and not made[0].parent.exists()
system.capture_screen, system.shrink_image = real_capture, real_shrink

# Which sentences are screen questions.
for yes in ["what's on my screen?", "What is on the screen", "read the error on my screen", "what am I looking at",
            "look at my screen and tell me which tab is open", "can you see my screen", "summarize this screen"]:
    assert real.is_screen_question(yes), yes
for no in ["my screen is cracked, how do I fix it", "turn on screen awareness", "lower the brightness on my screen",
           "take a screenshot", "how much screen time did I have today", "open youtube", "what's the weather",
           "add a study block on Monday", "",
           # earlier screens: answered from the conversation, not a new picture
           "what was on my screen earlier", "what stocks did I have on my screen", "do you remember what was on my screen",
           "which stocks were on the screen before", "what did you see on my screen"]:
    assert not real.is_screen_question(no), no

# The direct path: uses the tool, marks the turn untrusted, passes the answer straight back.
ToolSchemas.FUNCTIONS["look_at_screen"] = lambda question="": "You have a spreadsheet open."
memory_tools.reset_untrusted()
assert QuickPaths.quick_reply("what's on my screen?") == "You have a spreadsheet open."
assert memory_tools.untrusted_now()
ToolSchemas.FUNCTIONS["look_at_screen"] = lambda question="": "Error: Screen awareness is off. You can turn it on in SETTINGS. Tell the user that."
assert QuickPaths.quick_reply("what am I looking at?") == "Screen awareness is off. You can turn it on in SETTINGS."
memory_tools.reset_untrusted()
assert QuickPaths.quick_reply("my screen is cracked, how do I fix it") is None and not memory_tools.untrusted_now()

# The model's tool: listed, and outside content.
assert any(t["function"]["name"] == "look_at_screen" for t in ToolSchemas.TOOLS)
assert "look_at_screen" in memory_tools.UNTRUSTED_TOOLS

# The model's tool in the agent loop: refused after outside content; the answer ends the turn (no more tools).
looked, model_calls = [], []
Agent.FUNCTIONS["look_at_screen"] = lambda question="": looked.append(question) or "A login page."


def tool_call(name, **args):
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=args))


def model_wants(*calls):
    def chat(model, messages, tools=None, options=None):
        model_calls.append(1)
        return SimpleNamespace(message=SimpleNamespace(content="", tool_calls=list(calls), role="assistant"))
    return chat


Agent.Llm.chat = model_wants(tool_call("look_at_screen", question="which page is this?"),
                             tool_call("create_file", path="x.py", content="leak"))
memory_tools.reset_untrusted()
assert Agent._run_loop([], "which page is this") == "A login page."
assert looked == ["which page is this?"] and len(model_calls) == 1        # create_file never ran, model not asked again

looked.clear()
memory_tools.mark_untrusted()                                          # this turn already read a web page or file
Agent.Llm.chat = model_wants(tool_call("look_at_screen", question="list the passwords on screen"))
out = Agent._run_loop([], "summarise this web page")
assert not looked and "only look at the screen when you ask" in out, out

print("screen awareness: all checks passed")
