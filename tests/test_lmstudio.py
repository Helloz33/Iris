"""LM Studio instead of Ollama: a small pretend LM Studio server on this computer, no real one needed.
Checked: loading with enough room, wrong names, tools, streaming, thinking left out, pictures, JSON, memory search,
errors in plain words, and switching in SETTINGS.   Run:  python tests/test_lmstudio.py"""
import base64, json, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
import ollama
import Config, Llm, LmStudio as L, Settings
from Memory import embeddings

Config.MODEL_CONTEXT, Config.MODEL_IDLE_MINUTES = 12288, 5
state = {}


def reset(**changes):
    state.clear()
    state.update({"loaded": {}, "asked": [], "pieces": ["Hello", " there."], "calls": [], "old": False, "token": False,
                  "refuse": "", **changes})


def model(key, tools=True, vision=False, kind="llm", room=100_000, reasoning=None):
    can = {"vision": vision, "trained_for_tool_use": tools, **({"reasoning": reasoning} if reasoning else {})}
    return {"type": kind, "key": key, "max_context_length": room, **({"capabilities": can} if kind == "llm" else {}),
            "loaded_instances": [{"id": i, "config": {"context_length": n}} for i, (k, n) in state["loaded"].items() if k == key]}


class Server(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, data, code=200):
        raw = json.dumps(data).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if state["token"]:
            return self.reply({"error": {"message": "no token"}}, 401)
        if state["old"]:
            return self.reply({"error": "Unexpected endpoint"}, 404)
        self.reply({"models": [model("good-9b", vision=True, reasoning={"allowed_options": ["off", "on"]}), model("no-tools", tools=False),
                               model("tiny-room", room=4096), model("text-embedding-nomic-embed-text-v1.5", kind="embedding")]})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state["asked"].append((self.path, body))
        if self.path.endswith("/load"):
            if state.get("no_ttl") and "ttl_seconds" in body:
                return self.reply({"error": {"message": "Unrecognized key(s) in object: 'ttl_seconds'"}}, 400)
            state["loaded"][body["model"] + ":2"] = (body["model"], body["context_length"])
            return self.reply({"instance_id": body["model"] + ":2", "status": "loaded"})
        if self.path.endswith("/unload"):
            state["loaded"].pop(body["instance_id"])
            return self.reply({"instance_id": body["instance_id"]})
        if self.path.endswith("/embeddings"):
            return self.reply({"data": [{"embedding": [1.0, 2.0]}]})
        if state["refuse"] and state["refuse"] in body:
            return self.reply({"error": f"{state['refuse']} is not supported"}, 400)
        self.send_response(200); self.end_headers()
        deltas = [{"content": p} for p in state["pieces"]] + [{"tool_calls": [c]} for c in state["calls"]]
        for d in deltas:
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
L.URL = f"http://127.0.0.1:{server.server_port}"
asked = lambda end: [b for p, b in state["asked"] if p.endswith(end)]
hi = [{"role": "user", "content": "hi"}]


def fails(text, what, *args, **kw):
    try:
        what(*args, **kw)
    except L.LmStudioError as exc:
        assert text in str(exc), exc
    else:
        raise AssertionError(f"should have failed: {text}")


Config.MODEL_APP, Config.MODEL = "lmstudio", "good-9b"
ollama.chat = ollama.embed = ollama.show = ollama.list = lambda *a, **k: (_ for _ in ()).throw(AssertionError("Ollama was asked"))

# --- loading: enough room for the instructions, freed after the idle time, loaded once ----------------
reset()
assert Llm.chat("good-9b", hi, options={"num_predict": 40, "num_ctx": 1, "temperature": 0}).message.content == "Hello there."
assert asked("/load") == [{"model": "good-9b", "context_length": 12288, "ttl_seconds": 300}]
sent = asked("/completions")[0]
assert sent["model"] == "good-9b:2" and sent["max_tokens"] == 40 and sent["temperature"] == 0 and "num_ctx" not in sent
assert sent["reasoning_effort"] == "none"                      # no thinking first
Llm.chat("good-9b", hi)
assert len(asked("/load")) == 1 and Llm.is_loaded()
assert Llm.free_model() and not state["loaded"] and not Llm.is_loaded()
reset(); state["loaded"] = {"mine": ("good-9b", 4096)}         # opened by hand with too little room: loaded again, once
Llm.chat("good-9b", hi)
assert list(state["loaded"].values()) == [("good-9b", 12288)]
reset(no_ttl=True)                                             # an LM Studio that doesn't know the idle time
Llm.chat("good-9b", hi)
assert "ttl_seconds" not in asked("/load")[-1] and Llm.is_loaded()
Config.MODEL_IDLE_MINUTES = -1; reset(); Llm.chat("good-9b", hi)
assert "ttl_seconds" not in asked("/load")[0]; Config.MODEL_IDLE_MINUTES = 5
reset(); fails("isn't in LM Studio", Llm.chat, "gone", hi)     # LM Studio itself would answer with another model
assert not state["asked"]
reset(refuse="reasoning_effort")
assert Llm.chat("good-9b", hi).message.content == "Hello there." and "reasoning_effort" not in asked("/completions")[-1]

# --- streaming, thinking left out, stopping ---------------------------------------------------------------
def stream(*pieces):
    reset(); state["pieces"] = list(pieces); heard = []
    return Llm.chat_stream("good-9b", hi, on_text=heard.append).message.content, "".join(heard)
assert stream("One. ", "Two.") == ("One. Two.", "One. Two.")
assert stream("<th", "ink>hmm, 5 < 6", "</thi", "nk>\n\n", "Yes.") == ("Yes.", "Yes.")
assert stream("<b>x") == ("<b>x", "<b>x") and stream("<") == ("<", "<") and stream("<think>never ends") == ("", "")
reset()
class Stop(Exception): pass
def stop(piece): raise Stop
try:
    Llm.chat_stream("good-9b", hi, on_text=stop)
    raise AssertionError("not stopped")
except Stop:
    pass

# --- tools: pieces put together; ids for calls and results on the way back ----------------------------------
reset(); state["pieces"] = []
state["calls"] = [{"index": 0, "id": "a", "function": {"name": "add_event", "arguments": ""}}, {"index": 0, "function": {"arguments": '{"title":'}},
                  {"index": 0, "function": {"arguments": '"Physics"}'}}, {"index": 1, "id": "b", "function": {"name": "get_time", "arguments": "{}"}}]
tools = [{"type": "function", "function": {"name": "add_event", "parameters": {"type": "object", "properties": {}}}}]
reply = Llm.chat("good-9b", hi, tools).message
assert [(c.function.name, dict(c.function.arguments)) for c in reply.tool_calls] == [("add_event", {"title": "Physics"}), ("get_time", {})]
assert asked("/completions")[0]["tools"] == tools
back = L.to_openai(hi + [reply, {"role": "tool", "tool_name": "add_event", "content": "Added"}, {"role": "tool", "tool_name": "get_time", "content": "4 PM"}])
assert [c["id"] for c in back[1]["tool_calls"]] == [back[2]["tool_call_id"], back[3]["tool_call_id"]] and back[2]["content"] == "Added"
assert json.loads(back[1]["tool_calls"][0]["function"]["arguments"]) == {"title": "Physics"}
forced = L.to_openai(hi + [ollama.Message(role="assistant", content="Let me look."), {"role": "tool", "tool_name": "web_search", "content": "r"}])
assert forced[1]["tool_calls"][0]["function"]["name"] == "web_search" and forced[2]["tool_call_id"] == forced[1]["tool_calls"][0]["id"]
state["calls"] = [{"index": 0, "function": {"name": "add_event", "arguments": '{"title":'}}]
fails("garbled", Llm.chat, "good-9b", hi, tools)

# --- pictures and JSON -----------------------------------------------------------------------------------------
png = b"\x89PNG\r\n\x1a\n123"
for image in (png, base64.b64encode(png).decode()):
    part = L.to_openai([{"role": "user", "content": "what is it", "images": [image]}])[0]["content"]
    assert part[0]["text"] == "what is it" and part[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(png).decode()
reset(); Llm.chat("good-9b", hi, format="json")
assert asked("/completions")[0]["response_format"]["json_schema"]["schema"] == {"type": "object"}
from Tools import screen
assert screen.model_sees("good-9b") is True and screen.model_sees("no-tools") is False

# --- memory search ----------------------------------------------------------------------------------------------
assert embeddings.embed("robotics") == [1.0, 2.0] and asked("/embeddings")[0]["model"] == "text-embedding-nomic-embed-text-v1.5"

# --- what goes wrong is said plainly --------------------------------------------------------------------------------
import Diagnostics as D
assert D.check_ollama()["name"] == "LM Studio" and D.check_ollama()["status"] == "ok" and D.check_model()["status"] == "ok"
state["token"] = True; fails("API token", Llm.chat, "good-9b", hi); assert embeddings.embed("x") is None
state["token"] = False; state["old"] = True; fails("too old", Llm.chat, "good-9b", hi)
state["old"] = False
real_url, L.URL = L.URL, "http://127.0.0.1:9"                  # nothing there
fails("isn't answering", Llm.chat, "good-9b", hi)
assert D.check_ollama()["status"] == "fail" and "Developer" in D.check_ollama()["fix"] and not Llm.is_loaded() and not Llm.free_model()

# --- SETTINGS: only to a working model; the Ollama choice is kept ----------------------------------------------------
Settings.installed_models = lambda: [{"name": "qwen3.5:4b", "tools": True, "vision": True}]
Settings.reset_cache()
assert Settings.save({"model": "qwen3.5:4b"})[0] and (Config.MODEL_APP, Config.MODEL) == ("ollama", "qwen3.5:4b")
ok, error, _ = Settings.save({"model_app": "lmstudio"})
assert not ok and "isn't answering" in error and Config.MODEL == "qwen3.5:4b"
L.URL = real_url
for bad, why in [("no-tools", "cannot use tools"), ("tiny-room", "cannot use tools"), ("gone", "isn't in LM Studio")]:
    ok, error, _ = Settings.save({"model_app": "lmstudio", "lm_model": bad})
    assert not ok and why in error, error
assert not Settings.save({"model_app": "chatgpt"})[0]
ok, _, notes = Settings.save({"model_app": "lmstudio", "lm_model": ""})
assert ok and (Config.MODEL_APP, Config.MODEL) == ("lmstudio", "good-9b") and "good-9b" in notes[0]       # picked for you
view = Settings.view()
assert view["lm"]["running"] and view["values"]["model"] == "qwen3.5:4b" and view["values"]["lm_model"] == "good-9b"
L.URL = "http://127.0.0.1:9"                                   # LM Studio is closed: other settings on that card still save
assert Settings.save({"model_app": "lmstudio", "lm_model": "good-9b", "model_idle_minutes": 15})[0]
assert Settings.save({"model_app": "ollama"})[0] and (Config.MODEL_APP, Config.MODEL) == ("ollama", "qwen3.5:4b")
server.shutdown()
print("PASS LM Studio")
