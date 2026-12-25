"""Settings and quiet mode: values are checked, saved and used at once; quiet hours (also across
midnight); in quiet mode nothing is spoken or listened to and reminders are silent.
Run:  python tests/test_settings.py"""
import json, sys, tempfile, time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
import Config, Settings, Personality, QuickPaths

# Nothing touched: the defaults, and no file.
assert Settings.current()["name"] == "Iris" and not (root / "settings.json").exists()

# Checking: bad values are refused with a plain reason, nothing is written.
for bad, words in [({"name": "R2-D2"}, "letters"), ({"name": ""}, "letters"), ({"user_address": "x" * 31}, "30"),
                   ({"auto_listen": "yes"}, "on or off"), ({"tavily_key": "has spaces in it"}, "Tavily"),
                   ({"quiet_hours": [{"days": [], "start": "08:00", "end": "15:00"}]}, "day"),
                   ({"quiet_hours": [{"days": ["MO"], "start": "8am", "end": "15:00"}]}, "08:00"),
                   ({"quiet_hours": [{"days": ["MO"], "start": "09:00", "end": "9:00"}]}, "same"),
                   ({"nonsense": 1}, "no setting")]:
    ok, error, _ = Settings.save(bad)
    assert not ok and words in error, (bad, error)
assert not (root / "settings.json").exists()

# Saving applies at once: the persona, greetings, wake phrase and Config all follow.
Settings.installed_voices = lambda: ["Daniel", "Serena (Premium)"]
ok, error, notes = Settings.save({"name": "Nova", "user_address": "boss", "voice": "Daniel"})
assert ok and "Nova wake up" in notes[0], (error, notes)
assert Config.NAME == "Nova" and Config.wake_phrases() == {"novawakeup"} and Config.VOICE == "Daniel"
assert Personality.persona().startswith("You are Nova,") and ', boss' in Personality.greeting()
assert "{" not in Personality.persona() and "boss" in Personality.phrase_prompt()
assert not Settings.save({"voice": "Not A Voice"})[0]
stored = json.loads((root / "settings.json").read_text())
assert stored == {"name": "Nova", "user_address": "boss", "voice": "Daniel"}       # only what changed

# Back to a default value: removed from the file again.
assert Settings.save({"name": "Iris", "user_address": "sir"})[0]
assert json.loads((root / "settings.json").read_text()) == {"voice": "Daniel"}

# Model: only installed models that can use tools; "" = the .env/default model.
Settings.installed_models = lambda: [{"name": "qwen3.5:9b", "tools": True, "vision": True},
                                     {"name": "tinyllama", "tools": False, "vision": False}]
assert not Settings.save({"model": "tinyllama"})[0]
assert not Settings.save({"model": "llama9000"})[0]
assert Settings.save({"model": "qwen3.5:9b"})[0] and Config.MODEL == "qwen3.5:9b"

# The web search key: stored, used, never shown back; removing it falls back to .env (none here).
assert Settings.save({"tavily_key": "tvly-abcdef123456"})[0]
import os
assert os.environ["TAVILY_API_KEY"] == "tvly-abcdef123456"
v = Settings.view(with_options=False)
assert "tavily_key" not in v["values"] and v["key"] == {"saved": True, "from_env": False, "ends": "3456"}
assert "tvly-abcdef123456" not in json.dumps(v)
assert Settings.save({"tavily_key": ""})[0]
assert os.environ.get("TAVILY_API_KEY", "") == Settings._ENV_TAVILY    # back to the .env key, or none if there is none

# A change made by another process (the app, while Wake.py runs) is picked up.
(root / "settings.json").write_text(json.dumps({"name": "Echo"}))
st = (root / "settings.json").stat()
os.utime(root / "settings.json", (st.st_atime, st.st_mtime + 5))
assert Settings.current()["name"] == "Echo" and Config.NAME == "Echo"
# A damaged file never stops the app: defaults are used.
(root / "settings.json").write_text("{ not json")
os.utime(root / "settings.json", (st.st_atime, st.st_mtime + 10))
assert Settings.current()["name"] == "Iris"
(root / "settings.json").unlink()
Settings.reset_cache()

# Quiet hours: school days 07:30-14:30 and Sunday night 22:00-07:00 (crosses midnight).
assert Settings.save({"quiet_hours": [{"days": ["MO", "TU", "WE", "TH", "FR"], "start": "7:30", "end": "14:30"},
                                      {"days": ["SU"], "start": "22:00", "end": "07:00"}]})[0]
Q = Settings.quiet_now
assert Q(datetime(2026, 11, 30, 9, 0)) == (True, "hours", "14:30")          # Monday in school
assert Q(datetime(2026, 11, 30, 14, 30))[0] is False                         # the end minute is free
assert Q(datetime(2026, 11, 28, 9, 0))[0] is False                           # Saturday
assert Q(datetime(2026, 11, 29, 23, 0)) == (True, "hours", "07:00")          # Sunday night
assert Q(datetime(2026, 11, 30, 6, 30)) == (True, "hours", "07:00")          # ... into Monday morning
assert Q(datetime(2026, 12, 1, 6, 30))[0] is False                           # Tuesday early: not covered
assert Settings.save({"quiet_on": True})[0] and Q(datetime(2026, 11, 28, 9, 0)) == (True, "switch", "")

# Saying it works too. (Quiet hours cleared first: this test must not depend on the real clock.)
assert Settings.save({"quiet_hours": [], "quiet_on": True})[0]
assert QuickPaths.quick_reply("turn off quiet mode").startswith("Quiet mode off")
assert Settings.current()["quiet_on"] is False
assert QuickPaths.quick_reply("quiet mode on").startswith("Quiet mode on")
assert Settings.current()["quiet_on"] is True
assert QuickPaths._quick_quiet("what is quiet mode") is None
assert QuickPaths._quick_quiet("quiet mode") is None

# The app in quiet mode: replies are not spoken, the eye does not listen, reminders are silent.
Settings.save({"quiet_hours": []})
import Server as S
spoken, toasts, logs = [], [], []
S.session._speak = lambda text: spoken.append(text)
S.hub.toast = lambda text: toasts.append(text)
real_log = S.hub.add_log
S.hub.add_log = lambda *a, **k: (logs.append(a), real_log(*a, **k))[1]
S.reminders.notify = lambda text: None
S.Agent.run_turn = lambda text: "Here is your answer."
assert S.session._turn("hello", S.session.sid) and spoken == []
assert any(a[0] == "text_to_speech" and "not spoken" in a[2] for a in logs)
S.hub.state = "idle"                       # (say() does this after a typed turn)
S.session.toggle()
assert S.hub.state == "idle" and "Quiet mode is on" in toasts[-1]
S.session.remind({"title": "Physics", "text": "Sir, we have Physics at 4.", "quiet": False, "key": "k"})
S.session.timer_done("Sir, your 5 minute timer is done.")
assert spoken == [] and S.session.reminder_lines == [] and "Physics at 4" in toasts[-2]
S.session.announce("Searching...")
assert spoken == []

# Turning quiet off: everything speaks again, and the change is noticed once.
S.session.was_quiet = True
assert Settings.save({"quiet_on": False})[0]
S.session.check_quiet()
assert "Quiet mode is off" in toasts[-1]
S.session.check_quiet()
assert toasts.count(toasts[-1]) == 1
S.session._turn("hello", S.session.sid)
assert spoken == ["Here is your answer."]

# Quiet starting while listening ends the voice loop.
S.hub.state = "listening"
assert Settings.save({"quiet_on": True})[0]
S.session.check_quiet()
assert S.hub.state == "idle" and "Quiet mode on" in toasts[-1]
Settings.save({"quiet_on": False}); S.session.check_quiet()

# Through the WebSocket: the tab loads settings and saves them; the key never comes back.
from fastapi.testclient import TestClient
S.session.greeted = True
S.warm_model = lambda *a: None             # the tests never load the real model
with TestClient(S.app) as c:
    with c.websocket_connect("/ws", headers={"origin": f"http://127.0.0.1:{S.PORT}"}) as ws:
        assert ws.receive_json()["type"] == "snapshot"
        ws.send_json({"type": "save_settings", "changes": {"home_place": "", "tavily_key": "tvly-zzzzzzzzzz9876"}})
        got = {}
        for _ in range(30):
            m = ws.receive_json()
            got.setdefault(m["type"], m)
            if "settings" in got and "settings_saved" in got:
                break
        assert got["settings_saved"]["ok"] and "tvly-zzzzzzzzzz9876" not in json.dumps(got)
        assert got["settings"]["key"]["ends"] == "9876"
        ws.send_json({"type": "save_settings", "changes": {"name": "!!"}})
        for _ in range(30):
            m = ws.receive_json()
            if m["type"] == "settings_saved":
                assert not m["ok"] and "letters" in m["error"]
                break
        ws.send_json({"type": "set_quiet", "on": True})
        for _ in range(30):
            m = ws.receive_json()
            if m["type"] == "pulse" and m["quiet"]["on"]:
                break
        else:
            raise AssertionError("quiet mode did not reach the window")
assert any(a[0] == "settings" and "web search key" in a[2] and "tvly" not in a[2] for a in logs)
# Freeing the model's memory: only the listed choices; every model call carries it as keep_alive.
import Llm
assert Settings.current()["model_idle_minutes"] == 5 and Llm.keep_alive() == "5m"
for bad in (7, "15", True, None):
    assert not Settings.save({"model_idle_minutes": bad})[0], bad
assert Settings.save({"model_idle_minutes": 30})[0] and Llm.keep_alive() == "30m"
assert Settings.save({"model_idle_minutes": -1})[0] and Llm.keep_alive() == -1
sent = []
real_chat = Llm.ollama.chat
Llm.ollama.chat = lambda **kw: sent.append(kw) or "reply"
assert Llm.chat("m", []) == "reply" and sent[0]["keep_alive"] == -1 and sent[0]["think"] is False
Llm.ollama.chat = real_chat
assert Settings.save({"model_idle_minutes": 5})[0]
assert "model_idle_minutes" not in json.loads((root / "settings.json").read_text())     # default: not stored
assert Settings.view(with_options=False)["idle_choices"] == Settings.IDLE_CHOICES

print("PASS settings")