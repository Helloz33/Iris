"""Quick replies: the start of the prompt never changes (so the model reads it once), nothing is cut off by the
model's context, and finished sentences are spoken while the rest is still being written. The model is faked.
Run:  python tests/test_speed.py"""
import sys, tempfile, threading, time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
import Agent, Config, Llm, Memory
from Memory.history import History
from Personality import build_system_prompt, with_context

# --- one context size for every request, big enough for the instructions and tools -------------------
sent = []
real = Llm.ollama.chat


def part(text="", calls=None):
    return NS(message=NS(content=text, tool_calls=calls))


def fake(**kw):
    sent.append(kw)
    return iter([part("Hello there, sir. "), part("All good."), part()]) if kw.get("stream") else "reply"


Llm.ollama.chat = fake
Llm.chat("m", [])
Llm.chat("m", [], options={"temperature": 0})
heard = []
assert Llm.chat_stream("m", [], on_text=heard.append).message.content == "Hello there, sir. All good."
assert heard == ["Hello there, sir. ", "All good."]
assert [kw["options"]["num_ctx"] for kw in sent] == [Config.MODEL_CONTEXT] * 3
assert sent[1]["options"]["temperature"] == 0
import json
fixed = len(json.dumps(Agent.TOOLS)) + len(build_system_prompt("/x"))
assert fixed / Agent.CHARS_PER_TOKEN < Config.MODEL_CONTEXT - 2000, "the instructions and tools got too long"

# --- the system prompt is the same every turn; the time and picked memories go with the message --------
Memory.history.clear()
Memory.context_for = lambda text: ("Name: Sam", [f"[1] about {text}"])
asked = []
Agent.Llm.chat = lambda model, messages, tools=None, options=None: asked.append(
    [dict(m) for m in messages]) or NS(message=NS(content="Right away, sir.", tool_calls=None))
Agent.warm_up()
Agent.run_turn("tell me a fact"); Agent.run_turn("another one please")
assert asked[0][0] == asked[1][0] == asked[2][0] and "Name: Sam" in asked[0][0]["content"]
assert "about another one" in asked[2][-1]["content"] and asked[2][-1]["content"].endswith("another one please")
assert asked[2][:2] == asked[1] and "tell me a fact" in asked[2][1]["content"]     # word for word what it read before
assert Memory.history.snapshot()[0][0] == "tell me a fact"                         # the summary never sees the background
assert Memory.history.messages()[0]["content"] == "tell me a fact"                 # nor do the shortcuts
from Schedule.parsers import parse_add_request
done = "add an hour of physics at 7 pm tomorrow"
assert parse_add_request(done) and parse_add_request("thanks, and explain gravity in two sentences", done) is None
assert parse_add_request("at 7 pm", "add physics for an hour tomorrow")             # said in two halves: still one request
Memory.context_for = lambda text: ("Name: Sam", ["[1] always the same"])
Agent.run_turn("and now?"); Agent.run_turn("and then?")
assert "always the same" in asked[3][-1]["content"] and "always the same" not in asked[4][-1]["content"]   # sent once
assert with_context("hi") == "hi"

# Old turns leave in groups, so the start of the conversation stays the same for several turns.
h = History(max_turns=10)
starts = []
for i in range(30):
    h.add_turn(f"q{i}", "a")
    starts.append(h.messages()[0]["content"])
    assert len(h.messages()) <= 20
assert len(set(starts)) <= 6 and h.messages()[-2]["content"] == "q29"

# --- too long: old conversation goes first, then tool results; instructions and question stay ------------
def msgs(turns, tool=0):
    out = [{"role": "system", "content": "RULES"}]
    for i in range(turns):
        out += [{"role": "user", "content": f"old {i} " + "x" * 3000}, {"role": "assistant", "content": "y" * 3000}]
    out.append({"role": "user", "content": "the question"})
    if tool:
        out.append({"role": "tool", "tool_name": "read_file", "content": "z" * tool})
    return out


small = msgs(1)
Agent.fit(small)
assert small == msgs(1)
for m in (msgs(8), msgs(3, 60000), msgs(0, 60000)):
    Agent.fit(m)
    assert m[0]["content"] == "RULES" and any(x["content"] == "the question" for x in m)
    assert sum(len(x["content"]) for x in m) + len(json.dumps(Agent.TOOLS)) <= \
        (Config.MODEL_CONTEXT - Agent.REPLY_TOKENS) * Agent.CHARS_PER_TOKEN + 50
assert msgs(8) != m

# --- finished sentences come early, but never a claim or a promise the loop may take back -----------------
def early(text, ask="how are you?", may_claim=False):
    out = []
    e = Agent._EarlySentences(lambda s, first: out.append((s, first)), ask, may_claim)
    Agent._cancelled.clear()
    for i in range(0, len(text), 3):
        e(text[i:i + 3])
    return out


assert early("Quite well, sir. The day is young. Shall we") == [("Quite well, sir.", True), ("The day is young.", False)]
assert early("Sure. It opens at 3 p.m. on Friday. Bring 2.5 pounds. ") == \
    [("Sure. It opens at 3 p.m. on Friday.", True), ("Bring 2.5 pounds.", False)]
assert early("I've added physics at 7 pm. Anything else? ", "add physics at 7") == []
assert early("I've added physics at 7 pm. Anything else? ", "add physics at 7", may_claim=True)
assert early("Let me check the web for you. One moment please. ") == []
assert early('{"name": "web_search", "arguments": {}}. Then more text. ') == []
assert early("The **bold part is long. It ends** here now. Fine by me. ")[0][0] == "The bold part is long. It ends here now."

# --- "I can't access live prices" isn't true: it's never spoken, and the search is done instead --------------
DENIAL = "Iris: I cannot access live market data or stock prices, sir. My capabilities are limited to your files. "
assert early(DENIAL, "That's the current stock price of Nvidia.") == []
for text in ("I don't have access to real-time data.", "I can't browse the internet, sir.", "Sadly I\u2019m unable to look up current prices.",
             "I do not have live stock prices.", "I can't access the web."):
    assert Agent._denies_search(text), text
for text in ("I can't move school, sir.", "You have no current deadlines.", "I can't find that file.", "I don't have a note about that.",
             "There are no events on the current day.", "You don't have any news to give your mother.", "No, sir. The web is a spider's work."):
    assert not Agent._denies_search(text), text
assert early("Iris: Quite well, sir. The day is young. ")[0][0] == "Quite well, sir."          # no name in front
assert Agent.tidy_reply("**Iris:** Hello.") == "Hello." and Agent.tidy_reply("Iris is my name.") == "Iris is my name."
searched = []
Agent.FUNCTIONS["web_search"] = lambda query: searched.append(query) or [{"title": "Nvidia", "description": "$181"}]
answers = iter([DENIAL, "Nvidia is at 181 dollars, sir."])
Agent.Llm.chat = lambda *a, **k: NS(message=NS(content=next(answers), tool_calls=None))
assert Agent.run_turn("That's the current stock price of Nvidia.") == "Nvidia is at 181 dollars, sir."
assert searched == ["That's the current stock price of Nvidia."]
answers = iter([DENIAL, "I cannot find a current price in the results."])                    # once per turn, never a loop
assert "cannot find" in Agent.run_turn("the price of Nvidia")

Agent.cancel()
try:
    Agent._EarlySentences(lambda *a: None, "", False)("text")
    raise AssertionError("a stopped turn went on")
except Agent._Cancelled:
    pass
Agent._cancelled.clear()

# --- the voice says each sentence once, in order, while the turn is still running --------------------------
import Server as S
from Tools import system
spoken, first_word = [], threading.Event()
S.Settings.quiet_now = lambda *a: (False, "", "")


def voice(text):
    first_word.set()
    time.sleep(0.05)
    spoken.append(text)


S.session._speak = voice


def turn(sentences, reply):
    def run(text):
        for i, s in enumerate(sentences):
            Agent._early.handler(s, i == 0)
            assert first_word.wait(2)                 # speech began before the reply was finished
        return reply
    spoken.clear(); first_word.clear()
    S.Agent.run_turn = run
    assert S.session._turn("hi", S.session.sid)
    assert Agent._early.handler is None
    return " ".join(spoken)


assert turn(["One is here.", "Two is here."], "One is here. Two is here.\nThree.") == "One is here. Two is here. Three."
assert turn(["One is here."], "One is here.") == "One is here."
assert turn([], "Only this.") == "Only this."
assert turn(["Wrong start."], "A different answer.") == "Wrong start. A different answer."
assert len(turn(["A" * 1000 + "."], "A" * 1000 + ". " + "B" * 900)) <= S.MAX_SPOKEN + 1

# Stopped in the middle: nothing more is said.
def stopped(text):
    Agent._early.handler("First sentence.", True)
    first_word.wait(2)
    S.session.sid += 1
    Agent._early.handler("Second sentence.", False)
    return ""
spoken.clear(); first_word.clear()
S.Agent.run_turn = stopped
assert S.session._turn("hi", S.session.sid) is False and spoken == ["First sentence."]

Llm.ollama.chat = real
print("PASS speed")
