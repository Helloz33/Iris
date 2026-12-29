"""Backend: serves the HUD and bridges it to the agent.

Agent.py's logic is untouched. We wrap the functions in Agent.FUNCTIONS so every
tool call is logged and pushed to the UI, and we register a confirmation
handler so edits/deletes show the Yes/No popup instead of a terminal prompt.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

import Agent
import Diagnostics
import Memory
import Projects
import Config
import Settings
import Updates
from Personality import greeting
import paths
from Schedule import notes as notes_tools
from Schedule import edit as schedule_edit
from Schedule import timers, week_view
from Tools import SANDBOX, listen, notes_view, reminders, set_confirm_handler, speak
from Tools import screen, system

try:
    import psutil                  # optional: CPU and memory bars in the UI
except ImportError:
    psutil = None

Config.load_saved()                # what was changed in the SETTINGS tab

PORT = 8765
ITERATION = Updates.label()        # from Config.VERSION
ROOT = Path(__file__).resolve().parent
UI_FILE = ROOT / "ui" / "index.html"
EXIT_WORDS = {"exit", "quit", "bye"}
# The conversation is saved to long-term memory however it ends (see Memory.end_session):
STANDBY_SAVE_SECONDS = 90   # in STANDBY (STOP, tapping the core, SHUT DOWN, after a typed turn) for this long: save
IDLE_SAVE_MINUTES = 10      # still listening but nothing said for this long: save
CONFIRM_TIMEOUT_SECONDS = 120
# Only pages served by this app may open the WebSocket (stops other websites
# open in your browser from talking to the assistant).
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}

CATEGORY = {
    "list_files": "FILES", "read_file": "FILES", "create_file": "FILES",
    "edit_file": "FILES", "delete_file": "FILES",
    "run_python": "RUN", "web_search": "WEB", "get_time": "RUN",
    "remember": "MEMORY", "recall": "MEMORY", "forget": "MEMORY",
    "list_schedule": "RUN", "when_is": "RUN", "add_event": "RUN", "place_event": "RUN", "clear_day": "RUN", "add_note": "RUN", "set_timer": "RUN", "cancel_timer": "RUN", "list_timers": "RUN", "list_notes": "RUN", "complete_note": "RUN", "clear_notes": "RUN", "update_event": "RUN", "restore_day": "RUN",
    "delete_event": "RUN", "set_goal": "RUN", "set_day_off": "RUN", "adjust_homework": "RUN", "plan_week": "RUN",
    "add_task": "RUN", "list_tasks": "RUN", "update_task": "RUN", "log_task_progress": "RUN", "delete_task": "RUN",
    "open_item": "RUN", "save_link": "RUN", "list_links": "RUN", "get_weather": "WEB",
    "look_at_screen": "RUN", "check_canvas": "WEB", "weekly_briefing": "RUN",
}
DAILY_CHECK_SECONDS = 300   # how often the morning Canvas check and the Sunday briefing look at the clock
TASK_CHECK_MINUTES = 10     # how often task plans are brought up to date (missed sessions are re-planned)
PULSE_SECONDS = 2           # how often the UI gets running timers and CPU/memory use


def classify(result) -> str:
    if not isinstance(result, str):
        return "ok"
    r = result.strip()
    if r.startswith("Exit code:"):
        return "ok" if r.startswith("Exit code: 0") else "error"
    if r.startswith("Error"):
        return "error"
    if r.startswith(("Deleted ", "Forgot ")):
        return "deleted"
    if r.startswith("Remembered"):
        return "approved"
    if r.startswith("Edited "):
        return "approved"
    if "cancelled" in r[:30].lower():
        return "denied"
    return "ok"


def describe(name: str, kwargs: dict, result) -> str:
    if name == "web_search":
        return str(kwargs.get("query", ""))
    if name == "get_time":
        return str(kwargs.get("timezone", "")) or "local time"
    if name == "list_files":
        return "Test/"
    if name == "remember":
        return str(kwargs.get("fact", ""))
    if name == "recall":
        return str(kwargs.get("query", ""))
    if name == "forget":
        return str(kwargs.get("memory_id", ""))
    if name == "place_event":
        return str(kwargs.get("titles") or kwargs.get("title", ""))
    if name == "add_note":
        return str(kwargs.get("text", ""))
    if name == "set_timer":
        mins = kwargs.get("minutes", 0) or 0
        return f"{kwargs.get('label') or 'timer'} ({mins:g} min)" if isinstance(mins, (int, float)) else str(kwargs.get("label", "timer"))
    if name in ("add_task", "update_task", "log_task_progress", "delete_task"):
        return str(kwargs.get("title") or kwargs.get("task", ""))
    if name == "list_tasks":
        return "tasks"
    if name == "get_weather":
        return (str(kwargs.get("place", "")) or "home") + (" (tomorrow)" if "tomorrow" in str(kwargs.get("when", "")) else "")
    if name == "open_item":
        return str(kwargs.get("what", ""))
    if name == "save_link":
        return str(kwargs.get("name", ""))
    if name == "look_at_screen":
        return "screen: " + str(kwargs.get("question", ""))[:80]
    if name == "check_canvas":
        return "canvas page" if kwargs.get("link") else "canvas"
    if name == "weekly_briefing":
        return "this week"
    if name == "list_links":
        return "saved links"
    if name in ("cancel_timer", "list_timers"):
        return str(kwargs.get("timer", "")) or "timers"
    if name == "complete_note":
        return str(kwargs.get("note", ""))
    if name in ("list_notes", "clear_notes"):
        return "reminders"
    if name in ("add_event", "set_goal"):
        return str(kwargs.get("title", ""))
    if name == "adjust_homework":
        return f"{kwargs.get('minutes', '')} min {kwargs.get('date', 'today')}"
    if name in ("set_day_off", "clear_day"):
        return str(kwargs.get("start_date", ""))
    if name in ("update_event", "delete_event", "restore_day"):
        return str(kwargs.get("event_id", ""))
    if name in ("list_schedule", "plan_week"):
        return str(kwargs.get("start_date", "")) or "this week"
    detail = str(kwargs.get("path", ""))
    if name == "run_python" and isinstance(result, str) and result:
        detail += f"  ({result.splitlines()[0]})"
    return detail


class Hub:
    """Shared state + thread-safe broadcasting to every connected UI."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[WebSocket] = set()
        self.started = time.time()
        self.state = "idle"
        self.idle_since = time.time()     # when STANDBY began (used to save the conversation)
        self.latency_ms: int | None = None
        self.counts = {"FILES": 0, "RUN": 0, "WEB": 0, "MEMORY": 0, "VOICE": 0}
        self.logs: list[dict] = []
        self.pending: dict[str, tuple[threading.Event, dict]] = {}
        self._lock = threading.Lock()
        self._load_logs()

    def _load_logs(self) -> None:
        log_file = paths.LOG_DIR / "logbook.jsonl"
        if not log_file.exists():
            return
        try:
            for line in log_file.read_text(encoding="utf-8").splitlines()[-500:]:
                entry = json.loads(line)
                self.logs.append(entry)
                self.counts[entry["cat"]] = self.counts.get(entry["cat"], 0) + 1
        except (OSError, ValueError, KeyError):
            pass

    def file_count(self) -> int:
        try:
            return sum(
                1 for p in SANDBOX.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts
            )
        except OSError:
            return 0

    def snapshot(self) -> dict:
        home = str(Path.home())
        return {
            "type": "snapshot",
            "model": Config.MODEL,
            "name": Config.NAME,
            "quiet": quiet_info(),
            "screen": bool(Settings.current().get("screen_on")),
            "iteration": ITERATION,
            "needs_setup": Settings.needs_setup(),
            "sandbox": str(SANDBOX).replace(home, "~"),
            "files": self.file_count(),
            "calls": len(self.logs),
            "counts": self.counts,
            "memory": Memory.stats(),
            "pending": len(self.pending),
            "state": self.state,
            "started": self.started,
            "latency_ms": self.latency_ms,
            "logs": list(reversed(self.logs[-200:])),
        }

    # -- broadcasting ----------------------------------------------------
    def emit(self, event: dict) -> None:
        loop = self.loop
        if loop is None or loop.is_closed():
            return                       # the app is shutting down: nobody is listening any more
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(event), loop)
        except RuntimeError:
            pass

    async def _broadcast(self, event: dict) -> None:
        for ws in list(self.clients):
            try:
                await ws.send_json(event)
            except Exception:
                self.clients.discard(ws)

    def set_state(self, state: str) -> None:
        if state == "idle" and self.state != "idle":
            self.idle_since = time.time()
        self.state = state
        self.emit({"type": "state", "state": state})

    def toast(self, text: str) -> None:
        self.emit({"type": "toast", "text": text})

    def add_log(self, tool: str, cat: str, detail: str, result: str) -> None:
        entry = {
            "t": time.strftime("%H:%M:%S"), "ts": time.time(),
            "tool": tool, "cat": cat, "d": detail, "r": result,
        }
        with self._lock:
            self.logs.append(entry)
            self.counts[cat] = self.counts.get(cat, 0) + 1
            try:
                paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
                with (paths.LOG_DIR / "logbook.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
            except OSError:
                pass
        self.emit({
            "type": "log", "entry": entry, "calls": len(self.logs),
            "counts": self.counts, "files": self.file_count(),
            "memory": Memory.stats(),
        })


hub = Hub()


NOTE_TOOLS = {"add_note", "list_notes", "complete_note", "clear_notes"}
SCHEDULE_TOOLS = {"add_event", "place_event", "clear_day", "update_event", "delete_event", "set_goal", "set_day_off",
                  "adjust_homework", "plan_week", "restore_day", "add_task", "update_task", "log_task_progress", "delete_task"}


def instrument_tools() -> None:
    """Wrap every Agent tool so calls are logged and sent to the UI."""
    def make(name, fn):
        def wrapped(**kwargs):
            try:
                result = fn(**kwargs)
            except Exception:
                hub.add_log(name, CATEGORY.get(name, "FILES"),
                            describe(name, kwargs, ""), "error")
                raise
            hub.add_log(name, CATEGORY.get(name, "FILES"),
                        describe(name, kwargs, result), classify(result))
            if name in SCHEDULE_TOOLS:
                hub.emit(schedule_view())   # keep the SCHEDULE tab live
            if name in NOTE_TOOLS:
                hub.emit(notes_view())      # ... and the REMINDERS tab
            return result
        return wrapped

    for name, fn in list(Agent.FUNCTIONS.items()):
        Agent.FUNCTIONS[name] = make(name, fn)


def on_memory_event(kind: str, detail: str) -> None:
    """Automatic memory activity (auto-recall, session summaries) -> Log Book."""
    names = {
        "auto_recall": ("memory_recall", "ok"),
        "summary": ("session_summary", "approved"),
        "summary_error": ("session_summary", "error"),
        "recover": ("session_summary", "ok"),
    }
    tool, result = names.get(kind, (kind, "ok"))
    hub.add_log(tool, "MEMORY", detail, result)


def memory_list() -> dict:
    items = sorted(Memory.store.load_memories(), key=lambda m: m["created"], reverse=True)
    return {
        "type": "memories",
        "items": [
            {"id": m["id"], "text": m["text"], "created": m["created"], "source": m.get("source", "")}
            for m in items
        ],
        "profile": Memory.store.read_profile(),
        "stats": Memory.stats(),
    }


def schedule_view(start: str = "") -> dict:
    view = week_view(start)
    view["type"] = "schedule"
    return view


def edit_schedule(msg: dict) -> None:
    """The user added, changed or deleted something by clicking in the SCHEDULE tab."""
    change = msg.get("change") if isinstance(msg.get("change"), dict) else {}
    try:
        result = schedule_edit.apply(change, bool(msg.get("sure")))
    except Exception as exc:                      # never leave the form waiting for an answer
        print(f"[schedule] {exc!r}")
        result = {"ok": False, "text": "Something went wrong, so nothing was saved.", "ask": False}
    hub.emit({"type": "schedule_edited", "req": msg.get("req"), **result})
    if result["ok"]:
        done = "deleted" if change.get("do") == "delete" else "ok"
        hub.add_log("schedule_edit", "RUN", result["text"][:160], done)
        hub.emit(schedule_view(str(msg.get("start", ""))))
        hub.emit(notes_view())                    # its COMING UP list comes from the schedule


def quiet_info() -> dict:
    on, why, until = Settings.quiet_now()
    return {"on": on, "why": why, "until": until}


def pulse() -> dict:
    event = {"type": "pulse", "timers": timers.timers_view(), "cpu": None, "mem": None, "quiet": quiet_info()}
    if psutil is not None:
        event["cpu"] = psutil.cpu_percent(interval=None)
        event["mem"] = psutil.virtual_memory().percent
    return event


_diag_running = threading.Lock()


def run_diagnostics() -> None:
    """The DIAGNOSTICS button: run the setup checks in the background, sending each line as it finishes."""
    if not _diag_running.acquire(blocking=False):
        return                              # already running: the lines are on their way

    def work():
        try:
            hub.emit({"type": "diag", "phase": "start", "names": Diagnostics.CHECK_NAMES})
            results = Diagnostics.run(on_result=lambda r: hub.emit({"type": "diag", "phase": "result", "result": r}),
                                      mic_busy=hub.state == "listening")
            worst = "fail" if any(r["status"] == "fail" for r in results) else \
                    "warn" if any(r["status"] == "warn" for r in results) else "ok"
            hub.emit({"type": "diag", "phase": "done", "worst": worst,
                      "report": Diagnostics.report(results, ITERATION)})
            hub.add_log("diagnostics", "RUN", f"{sum(r['status'] == 'ok' for r in results)} of {len(results)} ok",
                        "ok" if worst == "ok" else "error" if worst == "fail" else "warning")
        finally:
            _diag_running.release()

    threading.Thread(target=work, daemon=True, name="diagnostics").start()


_SETTING_NAMES = {"name": "name", "user_address": "how you are addressed", "home_place": "home town",
                  "auto_listen": "listen on start", "voice": "voice", "model": "model",
                  "model_app": "program for the model", "lm_model": "model in LM Studio",
                  "tavily_key": "web search key", "quiet_on": "quiet switch", "quiet_hours": "quiet hours",
                  "screen_on": "screen awareness", "model_idle_minutes": "free model memory",
                  "canvas_url": "Canvas address", "canvas_token": "Canvas token",
                  "calendar_link": "calendar link", "daily": "sleep and dinner times",
                  "hearing": "hearing", "whisper_model": "hearing model", "school": "school times",
                  "setup_done": "setup", "update_check": "check for updates"}


def save_settings(changes: dict) -> None:
    """The SETTINGS tab (or the QUIET button) changed something."""
    before = (Config.MODEL_APP, Config.MODEL)
    ok, error, notes = Settings.save(changes)
    hub.emit({"type": "settings_saved", "ok": ok, "error": error, "notes": notes, "changed": sorted(changes)})
    if not ok:
        return
    detail = ", ".join(_SETTING_NAMES.get(k, k) for k in sorted(changes))   # never the values (the key is secret)
    if changes.keys() != {"quiet_on"}:
        hub.add_log("settings", "RUN", f"changed: {detail}", "ok")
    session.check_quiet()
    if {"hearing", "whisper_model"} & set(changes):
        threading.Thread(target=warm_hearing, daemon=True).start()
    if Config.MODEL_APP != before[0]:                                  # the other program needn't keep its model loaded
        threading.Thread(target=Settings.free_other_model, args=before, daemon=True).start()
    if {"model", "model_app", "lm_model", "name", "address", "setup_done"} & set(changes):       # another model, or other instructions
        threading.Thread(target=warm_model, daemon=True).start()
    if {"school", "daily"} & set(changes):
        hub.emit(schedule_view())
    if changes.get("setup_done") and Config.AUTO_LISTEN_ON_START and not session.greeted:
        session.greeted = True                     # the setup is finished: now the usual greeting
        session.start_listening(greeting())
    hub.emit(hub.snapshot())
    hub.emit(pulse())
    hub.emit(Settings.view())


def setup_info() -> None:
    """The setup wizard's computer check: memory, the suggested model, and whether Ollama is ready."""
    import LmStudio
    import Setup
    info = Setup.machine()
    hub.emit({"type": "setup_info", "machine": info, "recommend": Setup.recommend(info),
              "ollama": Setup.ollama_status(), "lm": LmStudio.status(), "voices": Settings.installed_voices(),
              "voice_in_use": Config.voice(), "model_in_use": Config.MODEL, "values": {k: v for k, v in Settings.current().items()
                                                         if k not in Settings.SECRETS},
              **{k: v for k, v in Settings.view(with_options=False).items() if k in ("school", "daily")}})


_pulling = threading.Lock()


def pull_model(model: str) -> None:
    """The setup wizard's DOWNLOAD button: get a model in Ollama, with progress in the window."""
    import Setup
    if not _pulling.acquire(blocking=False):
        hub.toast("A model is already downloading.")
        return
    try:
        hub.emit({"type": "pull", "model": model, "percent": 0, "status": "starting"})
        ok, message = Setup.pull(model, lambda pct, st: hub.emit({"type": "pull", "model": model,
                                                                  "percent": pct, "status": st}))
        hub.emit({"type": "pull", "model": model, "done": True, "ok": ok, "text": message})
        hub.add_log("pull_model", "RUN", model, "ok" if ok else "error")
    finally:
        _pulling.release()


def free_model() -> None:
    """The "Free it now" button: unload the model; the next answer loads it again."""
    import Llm
    ok = Llm.free_model()
    hub.emit({"type": "settings_saved", "ok": ok, "changed": [],
              "error": "" if ok else f"{Llm.app_name()} did not answer, so nothing was freed.",
              "notes": ["Freed. The next answer takes a few seconds longer while the model loads."] if ok else []})
    if ok:
        hub.add_log("free_model", "RUN", Config.MODEL, "ok")


# --- updates (Updates.py) ---------------------------------------------------------------------------
_update = {"phase": "none", "text": "", "info": None, "percent": 0}


def update_view() -> dict:
    info = _update["info"]
    return {"type": "update", "phase": _update["phase"], "text": _update["text"], "percent": _update["percent"],
            "current": ITERATION, "version": Updates.label(info["version"]) if info else "",
            "notes": info["notes"] if info else "", "cannot": Updates.cannot_install(info) if info else ""}


def set_update(phase: str, text: str = "", percent: int = 0) -> None:
    _update.update(phase=phase, text=text, percent=percent)
    hub.emit(update_view())


def check_updates(asked: bool = False) -> None:
    """Look for a newer version. By itself (asked=False) it only speaks up, silently, when there is one."""
    if _update["phase"] in ("checking", "downloading", "installing"):
        return
    before = _update["info"]
    if asked:
        set_update("checking", "Checking GitHub...")
    try:
        info = Updates.check()
    except Updates.UpdateError as exc:
        if asked:
            set_update("available" if before else "error", str(exc))
        return
    if not asked and info == before:
        return                               # no news: leave what the card says (perhaps an error being read)
    _update["info"] = info
    if info:
        set_update("available")
        if not before or before["version"] != info["version"]:
            hub.toast(f"{Updates.label(info['version'])} is out. You can update in SETTINGS.")
            hub.add_log("update", "WEB", f"{Updates.label(info['version'])} is out", "ok")
    else:
        set_update("none", "You have the newest version." if asked else "")


def install_update() -> None:
    """The UPDATE NOW button: get the new version, then close so the helper can swap it in and open it again."""
    info = _update["info"]
    if not info or _update["phase"] in ("downloading", "installing"):
        return
    try:
        Updates.install(info, lambda phase, percent: set_update(phase, percent=percent))
    except Updates.UpdateError as exc:
        set_update("available", str(exc))
        hub.add_log("update", "WEB", Updates.label(info["version"]), "error")
        return
    hub.add_log("update", "WEB", Updates.label(info["version"]), "ok")
    set_update("installing", "Closing now. Iris opens again by herself in a moment.", 100)
    session.stop()
    close_app()


def close_app() -> None:
    if len(Memory.history):
        hub.toast("Saving this conversation to memory...")
        session.save_memory("app closed", wait=True)   # anything unfinished is redone next start
    os._exit(0)


_warming = threading.Lock()


def warm_model(only_if_unloaded: bool = False) -> None:
    """Load the model and let it read its instructions in the background, so the first answer is quick too."""
    import Llm
    if Settings.needs_setup() or not _warming.acquire(blocking=False):
        return
    try:
        if only_if_unloaded and Llm.is_loaded():
            return
        started = time.time()
        Agent.warm_up()
        hub.add_log("warm_model", "RUN", f"{Config.MODEL} ready in {time.time() - started:.0f} s", "ok")
    except Exception as exc:
        print(f"[warm] {exc}")           # Ollama isn't running, or the model isn't there: said when it's needed
    finally:
        _warming.release()


def warm_hearing() -> None:
    """Load the local Whisper model in the background (downloading it once, the first time), so the first
    thing you say isn't slow."""
    from Tools import speech_to_text as stt
    values = Settings.current()
    if values.get("hearing") != "local":
        return
    name = values.get("whisper_model", stt.DEFAULT_MODEL)
    fresh = not stt.is_downloaded(name)
    if fresh:
        hub.toast(f"Downloading the hearing model ({name}) once. Until it's ready, Google does the hearing.")
    try:
        stt.model(name)
        hub.add_log("hearing", "VOICE", f"Whisper {name} ready" + (" (downloaded)" if fresh else ""), "ok")
        if fresh:
            hub.toast("The hearing model is ready: what you say now stays on this computer.")
    except Exception as exc:
        hub.add_log("hearing", "VOICE", f"Whisper {name} not available", str(exc)[:80])


def canvas_test() -> None:
    """The Connections card's TEST button."""
    from Tools import canvas
    text = canvas.test()
    ok = not text.startswith("Error: ")
    hub.emit({"type": "canvas_test", "ok": ok, "text": text.removeprefix("Error: ")})
    hub.add_log("canvas", "WEB", "test connection", "ok" if ok else "failed")


_calendar_busy = threading.Lock()


def calendar_list() -> None:
    from Tools import calendar_link
    hub.emit({"type": "calendar_list", **calendar_link.waiting()})


def calendar_check() -> None:
    """CHECK NOW in the Calendar card (also right after a link was saved): read it, then open the list."""
    from Tools import calendar_link
    if not _calendar_busy.acquire(blocking=False):
        return
    try:
        result = calendar_link.check()
        found = calendar_link.summary(result)
        hub.add_log("calendar", "WEB", "check", f"{result['new']} new")
        hub.emit({"type": "calendar_checked", "ok": True, "text": found or "Nothing new in your calendar."})
        if found or result["left_out"] and any(result["left_out"].values()):
            calendar_list()
    except calendar_link.CalendarError as exc:
        hub.add_log("calendar", "WEB", "check", "failed")
        hub.emit({"type": "calendar_checked", "ok": False, "text": str(exc)})
    except Exception as exc:
        print(f"[calendar] {type(exc).__name__}")          # never the details: they could contain the link
        hub.emit({"type": "calendar_checked", "ok": False, "text": "Something went wrong while reading your calendar."})
    finally:
        _calendar_busy.release()
    hub.emit(Settings.view())


def calendar_apply(msg: dict) -> None:
    """The list's COPY button: only the keys come from the page, the events themselves are kept here."""
    from Tools import calendar_link
    keys = msg.get("keys") if isinstance(msg.get("keys"), list) else []
    try:
        answer = calendar_link.apply(keys, skip=bool(msg.get("skip")), sure=bool(msg.get("sure")))
    except Exception as exc:
        print(f"[calendar] {type(exc).__name__}: {exc}")
        answer = {"ok": False, "ask": False, "text": "Something went wrong, so not everything was copied."}
    hub.add_log("calendar", "RUN", "copy", answer["text"][:120])
    hub.emit({"type": "calendar_applied", **answer, **{"list": calendar_link.waiting()}})
    hub.emit(schedule_view())
    hub.emit(Settings.view())


def preview_voice(voice: str) -> None:
    """The PREVIEW button: say one line with that voice ("" = the automatic choice)."""
    if voice and voice not in Settings.installed_voices():
        hub.toast(f"The voice {voice} is not installed.")
        return
    line = f"Hello, I'm {Config.NAME}. This is how I sound."
    if not system.speak(line, voice or Config.voice()):
        hub.toast("This computer cannot preview voices.")


def confirm(action: str, path: str, detail: str) -> bool:
    """Called from the agent thread. Blocks until the UI answers (or times out)."""
    req_id = uuid.uuid4().hex[:8]
    event, box = threading.Event(), {"ok": False}
    hub.pending[req_id] = (event, box)
    hub.set_state("confirm")
    hub.emit({"type": "confirm", "id": req_id, "action": action,
              "file": path, "detail": detail, "pending": len(hub.pending)})
    event.wait(timeout=CONFIRM_TIMEOUT_SECONDS)   # a timeout counts as "no"
    hub.pending.pop(req_id, None)
    hub.emit({"type": "confirm_done", "id": req_id, "pending": len(hub.pending)})
    hub.set_state("thinking")
    return box["ok"]


MAX_SPOKEN = 1200          # characters of one reply that are read aloud


class Speaker:
    """Says the sentences of one reply in order, in its own thread, while the model is still writing the rest."""

    def __init__(self, say, wanted) -> None:
        self.say, self.wanted = say, wanted          # say(text) blocks; wanted() is False once the turn was stopped
        self.cond = threading.Condition()
        self.queue: list[str] = []
        self.busy = self.closed = False
        self.used = 0
        self.thread: threading.Thread | None = None

    def add(self, text: str) -> None:
        with self.cond:
            text = text[:max(0, MAX_SPOKEN - self.used)]
            if not text or self.closed:
                return
            self.used += len(text)
            self.queue.append(text)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            self.cond.notify_all()

    def _run(self) -> None:
        while True:
            with self.cond:
                self.busy = False
                self.cond.notify_all()
                while not self.queue and not self.closed:
                    self.cond.wait()
                if not self.queue or not self.wanted():
                    self.queue.clear()
                    self.closed = True
                    self.cond.notify_all()
                    return
                text, self.queue, self.busy = " ".join(self.queue), [], True     # all that is ready, in one go
            try:
                self.say(text)
            except Exception as exc:
                print(f"[speech] {exc}")

    def wait(self) -> None:
        """Until everything added so far was said."""
        with self.cond:
            while self.queue or self.busy:
                self.cond.wait()

    def finish(self) -> None:
        """Nothing more comes: wait until the rest was said."""
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        if self.thread:
            self.thread.join()


def left_to_say(reply: str, said: list[str]) -> str:
    """The part of the reply that wasn't spoken yet. All of it if the final reply is a different one."""
    if not said:
        return reply
    whole, spoken = " ".join(reply.split()), " ".join(" ".join(said).split())
    return whole[len(spoken):].strip() if whole.startswith(spoken) else reply


class Session:
    """Runs the listen -> think -> speak loop in background threads."""

    def __init__(self) -> None:
        self.sid = 0
        self.lock = threading.Lock()
        self.say_proc: subprocess.Popen | None = None
        self.speaker: Speaker | None = None       # says the reply of the turn that is running
        self.greeted = False
        self.reminder_lines: list[str] = []
        self.was_quiet = Settings.quiet_now()[0]

    def _new_sid(self) -> int:
        Agent.cancel()                       # a turn still thinking for the old loop stops at its next step
        with self.lock:
            self.sid += 1
            return self.sid

    def toggle(self) -> None:
        if hub.state == "idle":
            if Settings.quiet_now()[0]:
                hub.toast("Quiet mode is on, so the microphone stays off. Type in the box, or press QUIET to turn it off.")
                return
            self.start_listening()
        else:
            self.stop()

    def start_listening(self, greeting_text: str = "") -> None:
        """Start the voice loop, optionally greeting the user first."""
        if hub.state != "idle":
            return
        if Settings.quiet_now()[0]:
            if greeting_text:                # quiet mode: the greeting is shown, not spoken, and nothing listens
                hub.emit({"type": "reply", "text": greeting_text, "latency_ms": hub.latency_ms})
            return
        sid = self._new_sid()
        # The model may have been unloaded while idle: get it ready while the user starts talking.
        threading.Thread(target=warm_model, args=(True,), daemon=True).start()
        threading.Thread(
            target=self._voice_loop, args=(sid, greeting_text), daemon=True
        ).start()

    def stop(self) -> None:
        self._new_sid()                      # invalidates any running loop
        self._kill_speech()
        for event, box in list(hub.pending.values()):
            box["ok"] = False                # stopping denies open requests
            event.set()
        hub.set_state("idle")

    def save_memory(self, reason: str, wait: bool = False) -> bool:
        """End the conversation and summarize it into long-term memory."""
        if not len(Memory.history):
            return False
        started = Memory.end_session(Config.MODEL, on_done=lambda: hub.emit(memory_list()), wait=wait, timeout=25)
        if started:
            hub.add_log("end_session", "MEMORY", f"conversation saved ({reason})", "ok")
        return started

    def watch_session(self) -> None:
        """Background check: save the conversation after STOP or when it has gone quiet."""
        while True:
            time.sleep(15)
            try:
                self.check_session()
            except Exception:
                pass

    def check_session(self, now: float | None = None) -> str:
        """Save the conversation once the assistant has been in STANDBY for 90 seconds (however it got
        there: STOP, tapping the core, SHUT DOWN, the end of a typed turn), or after 10 minutes
        of listening with nothing said."""
        if not len(Memory.history):
            return ""
        now = now or time.time()
        if hub.state == "idle":
            if now - max(hub.idle_since, Memory.history.last) >= STANDBY_SAVE_SECONDS:
                self.save_memory("standby")
                return "standby"
        elif hub.state == "listening" and now - Memory.history.last >= IDLE_SAVE_MINUTES * 60:
            self.save_memory("idle")
            return "idle"
        return ""

    def watch_tasks(self) -> None:
        """Keep task plans up to date: a session that passed without progress counts as missed, and
        its time is planned again; urgency rises as due dates come closer."""
        import Schedule
        day = datetime.now().date()
        while True:
            try:
                result = Schedule.plan_tasks()
                if datetime.now().date() != day:          # a new day: tasks due yesterday leave the panel
                    day = datetime.now().date()
                    hub.emit(schedule_view())
                if result:
                    hub.add_log("plan_tasks", "RUN", result[:160], "ok")
                    hub.emit(schedule_view())
                    for line in [l for l in result.split(". ") if "treating it as" in l]:
                        hub.toast(line.rstrip(".") + ".")
            except Exception as exc:
                print(f"[tasks] {exc}")
            time.sleep(TASK_CHECK_MINUTES * 60)

    def watch_daily(self) -> None:
        """Once a day: the morning Canvas check. Once a week: the Sunday-evening briefing."""
        while True:
            time.sleep(DAILY_CHECK_SECONDS)
            try:
                self.daily_once()
            except Exception as exc:
                print(f"[daily] {exc}")

    def daily_once(self, now: datetime | None = None) -> None:
        from Tools import briefing, calendar_link, canvas
        now = now or datetime.now()
        if canvas.configured() and now.hour >= Config.CANVAS_CHECK_HOUR \
                and canvas._load().get("last_check", "")[:10] != now.date().isoformat():
            try:
                result = canvas.check(now.date())
                hub.add_log("canvas", "WEB", "morning check", f"{result['new']} new")
                line = canvas.summary_line(result)
                if line:
                    self.announce_line(line)
            except canvas.CanvasError as exc:
                hub.add_log("canvas", "WEB", "morning check", str(exc)[:80])
        if calendar_link.configured() and now.hour >= Config.CANVAS_CHECK_HOUR \
                and calendar_link._load()["last_check"][:10] != now.date().isoformat():
            try:
                line = calendar_link.summary(calendar_link.check(now.date()))
                hub.add_log("calendar", "WEB", "morning check", line or "nothing new")
                if line:
                    known = "Google Calendar" if "Google" in line else "calendar link"
                    self.announce_line(f'{line} Say "check my {known}" to pick what I copy.')
            except calendar_link.CalendarError as exc:
                hub.add_log("calendar", "WEB", "morning check", str(exc)[:80])
        if briefing.due_now(now):
            briefing.mark_given(now)
            hub.add_log("weekly_briefing", "RUN", "Sunday briefing", "ok")
            self.announce_line(briefing.plan_and_text(now.date()))    # plans the week's goals first
            hub.emit(schedule_view())

    def announce_line(self, text: str) -> None:
        """Something Iris brings up by herself: a toast and a notification; spoken unless quiet."""
        hub.toast(text)
        reminders.notify(text)
        if Settings.quiet_now()[0]:
            return
        with self.lock:
            self.reminder_lines.append(text)
        if hub.state == "idle":
            self.say_reminders()

    def watch_updates(self) -> None:
        """At start and once a day, unless it's switched off in SETTINGS."""
        time.sleep(15)                       # after the busy first seconds
        while True:
            try:
                if Settings.current()["update_check"] and Updates.public_key():
                    check_updates()
            except Exception as exc:
                print(f"[update] {exc}")
            time.sleep(Updates.CHECK_HOURS * 3600)

    def check_quiet(self) -> None:
        """Quiet mode just began or ended (the switch, or quiet hours starting/ending): act on it once."""
        quiet, why, until = Settings.quiet_now()
        if quiet == self.was_quiet:
            return
        self.was_quiet = quiet
        if quiet:
            if hub.state in ("listening", "speaking"):
                self._new_sid()              # ends the voice loop
                self._kill_speech()
                hub.set_state("idle")
            reason = f"quiet hours until {until}" if why == "hours" else "the switch"
            hub.add_log("quiet_mode", "VOICE", f"on ({reason})", "ok")
            hub.toast(("Quiet hours started" if why == "hours" else "Quiet mode on") +
                      ". Type to " + Config.NAME + "; replies are text only and reminders are silent notifications.")
        else:
            hub.add_log("quiet_mode", "VOICE", "off", "ok")
            hub.toast("Quiet mode is off. Tap the eye to talk.")

    def watch_pulse(self) -> None:
        """Every few seconds: running timers, plus CPU and memory use when psutil is installed.
        Also notices quiet hours starting and ending."""
        while True:
            time.sleep(PULSE_SECONDS)
            try:
                self.check_quiet()
            except Exception as exc:
                print(f"[quiet] {exc}")
            if not hub.clients:
                continue
            try:
                hub.emit(pulse())
            except Exception as exc:
                print(f"[pulse] {exc}")

    def say(self, text: str) -> None:
        """Typed input: the box under the eye sends what you type here, as if you had said it."""
        text = text.strip()
        if not text:
            return
        sid = self._new_sid()

        def work():
            hub.emit({"type": "heard", "text": text})
            self._turn(text, sid)
            if sid == self.sid:
                hub.set_state("idle")

        threading.Thread(target=work, daemon=True).start()

    def remind(self, item: dict) -> None:
        """A schedule reminder is due (called from the reminder thread)."""
        silent = Settings.quiet_now()[0]
        hub.add_log("reminder", "RUN", item["title"], "silent (quiet mode)" if silent else
                    "quiet" if item["quiet"] else "spoken")
        hub.toast(item["text"])
        reminders.notify(item["text"])
        if item["quiet"] or silent:
            return
        with self.lock:
            self.reminder_lines.append(item["text"])
        if hub.state == "idle":
            self.say_reminders()             # otherwise the voice loop says it between turns

    def timer_done(self, text: str) -> None:
        """A timer ended (called from its timer thread). It speaks, except in quiet mode (then it is a
        silent notification, like reminders)."""
        self._tell("timer", text, "done")

    def project_says(self, text: str) -> None:
        """A project's plan is ready, it is finished, or it needs the user (called from its thread)."""
        self._tell("project", text, "spoken")

    def _tell(self, what: str, text: str, result: str) -> None:
        silent = Settings.quiet_now()[0]
        hub.add_log(what, "RUN", text, "silent (quiet mode)" if silent else result)
        hub.toast(text)
        reminders.notify(text)
        if silent:
            return
        with self.lock:
            self.reminder_lines.append(text)
        if hub.state == "idle":
            self.say_reminders()

    def say_reminders(self) -> None:
        if Settings.quiet_now()[0]:          # quiet began after these were queued: they were already shown
            with self.lock:
                self.reminder_lines.clear()
            return
        was = hub.state
        while True:
            with self.lock:
                text = self.reminder_lines.pop(0) if self.reminder_lines else ""
            if not text:
                break
            hub.set_state("speaking")
            hub.emit({"type": "reply", "text": text, "latency_ms": hub.latency_ms})
            self._speak(text)
        if hub.state == "speaking":
            hub.set_state(was if was in ("idle", "listening") else "idle")

    def announce(self, text: str) -> None:
        """Speak a short status line (e.g. "Searching for...") mid-turn."""
        if Settings.quiet_now()[0]:
            return
        if self.speaker:
            self.speaker.wait()              # don't talk over a sentence that is still being spoken
        hub.set_state("speaking")
        self._speak(text)
        hub.set_state("thinking")

    def _voice_loop(self, sid: int, greeting_text: str = "") -> None:
        try:
            if greeting_text:
                time.sleep(1.5)              # let the wake-up animation play
                if sid != self.sid:
                    return
                hub.set_state("speaking")
                hub.emit({"type": "reply", "text": greeting_text, "latency_ms": hub.latency_ms})
                self._speak(greeting_text)
            while sid == self.sid:
                if Settings.quiet_now()[0]:
                    break                    # quiet mode began: stop listening (check_quiet says so)
                if self.reminder_lines:
                    self.say_reminders()
                    if sid != self.sid:
                        return
                hub.set_state("listening")
                try:
                    text = listen()
                except RuntimeError as exc:
                    hub.toast(str(exc))
                    break
                if sid != self.sid:
                    return
                if not text:
                    continue
                hub.add_log("speech_to_text", "VOICE", f'heard: "{text}"', "ok")
                hub.emit({"type": "heard", "text": text})
                if text.strip().lower().strip(".!?, ") in EXIT_WORDS:
                    # Summarize while "Goodbye" is being spoken.
                    self.save_memory("said goodbye")
                    self._speak("Goodbye.")
                    break
                if not self._turn(text, sid):
                    return
        finally:
            if sid == self.sid:
                hub.set_state("idle")

    def _turn(self, text: str, sid: int) -> bool:
        hub.set_state("thinking")
        started = time.time()
        said: list[str] = []                 # sentences already given to the voice while the model still writes
        speaker = self.speaker = Speaker(lambda t: self._speak(t), lambda: sid == self.sid)

        def early(sentence: str, first: bool) -> None:
            if sid != self.sid or Settings.quiet_now()[0]:
                return
            if first:
                said.clear()
            if not said:
                hub.latency_ms = int((time.time() - started) * 1000)
            said.append(sentence)
            hub.set_state("speaking")
            hub.emit({"type": "reply", "text": " ".join(said), "latency_ms": hub.latency_ms})
            speaker.add(sentence)

        Agent.set_sentence_handler(early)
        try:
            reply = Agent.run_turn(text)
        except Exception as exc:
            speaker.finish()
            hub.toast(f"Agent error: {exc}")
            return sid == self.sid
        finally:
            Agent.set_sentence_handler(None)
        if sid != self.sid:
            speaker.finish()
            return False
        rest = left_to_say(reply, said)
        if not said:
            hub.latency_ms = int((time.time() - started) * 1000)
        hub.emit({"type": "reply", "text": reply, "latency_ms": hub.latency_ms})
        if Settings.quiet_now()[0]:
            speaker.finish()
            hub.add_log("text_to_speech", "VOICE", "reply shown, not spoken (quiet mode)", "quiet")
            return sid == self.sid
        hub.set_state("speaking")
        if rest:
            speaker.add(rest)
        speaker.finish()
        hub.add_log("text_to_speech", "VOICE", "reply spoken", "ok")
        return sid == self.sid

    def _speak(self, text: str) -> None:
        text = text[:1200]
        # The system layer talks through the OS voice (interruptible); pyttsx3 is the last resort.
        spoken = system.speak(text, Config.voice(), on_start=lambda p: setattr(self, "say_proc", p))
        if not spoken:
            speak(text)

    def _kill_speech(self) -> None:
        proc = self.say_proc
        if proc and proc.poll() is None:
            proc.terminate()


session = Session()


def project_view() -> None:
    hub.emit({"type": "projects", **Projects.view()})


def project_do(msg: dict) -> None:
    """The buttons of the PROJECTS tab."""
    kind, pid = msg.get("type"), str(msg.get("id", ""))
    try:
        if kind == "project_new":
            ok, text = Projects.plan(str(msg.get("topic", "")), str(msg.get("notes", "")))
        elif kind == "project_open":
            path = Projects.file_of(Projects._get(pid))
            ok = bool(path and system.open_file(path))
            text = "Opened your study guide." if ok else "I couldn't open that file."
        else:
            ok, text = Projects.act(pid, str(msg.get("what", "")), msg.get("parts"))
    except Exception as exc:
        print(f"[project] {type(exc).__name__}: {exc}")
        ok, text = False, "That didn't work. Try it again."
    hub.add_log("project", "RUN", str(msg.get("what") or kind), "ok" if ok else text[:120])
    hub.emit({"type": "project_said", "ok": ok, "text": text, "new": kind == "project_new"})
    project_view()


@asynccontextmanager
async def lifespan(app: FastAPI):
    from Tools import calendar_link
    hub.loop = asyncio.get_running_loop()
    instrument_tools()
    set_confirm_handler(confirm)
    Memory.set_event_handler(on_memory_event)
    Agent.set_status_handler(session.announce)
    screen.set_look_handler(lambda: hub.emit({"type": "screen_look"}))   # the UI flashes its SCREEN badge
    calendar_link.set_list_handler(calendar_list)
    Projects.set_handlers(changed=project_view, announce=session.project_says,
                          busy=lambda: Agent.answering() or hub.state in ("thinking", "confirm"))
    threading.Timer(20, Projects.resume).start()       # after the busy first seconds
    reminders.start(deliver=session.remind)
    timers.start(deliver=session.timer_done)
    # A conversation the app never got to save (crash, force quit, closed window) is saved now.
    threading.Thread(target=lambda: Memory.recover_session(Config.MODEL, on_done=lambda: hub.emit(memory_list())),
                     daemon=True).start()
    threading.Thread(target=session.watch_session, daemon=True, name="session-watch").start()
    threading.Thread(target=session.watch_tasks, daemon=True, name="task-watch").start()
    threading.Thread(target=session.watch_daily, daemon=True, name="daily-watch").start()
    threading.Thread(target=warm_hearing, daemon=True, name="hearing-warm").start()
    threading.Thread(target=warm_model, daemon=True, name="model-warm").start()
    threading.Thread(target=session.watch_updates, daemon=True, name="update-watch").start()
    threading.Thread(target=session.watch_pulse, daemon=True, name="pulse").start()
    yield
    session.save_memory("app closed", wait=True)


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def index():
    # The page says the assistant's name wherever it has __NAME__ / __NAME_UP__ / __NAME_DOTS__ (I.R.I.S).
    html = UI_FILE.read_text(encoding="utf-8")
    dots = ".".join(Config.NAME.upper()) + ("" if len(Config.NAME) > 1 else "")
    return HTMLResponse(html.replace("__NAME_DOTS__", dots).replace("__NAME_UP__", Config.NAME.upper())
                        .replace("__NAME__", Config.NAME))


def handle(msg: dict) -> None:
    kind = msg.get("type")
    if kind == "toggle_voice":
        session.toggle()
    elif kind == "stop":
        session.stop()
    elif kind == "say":
        session.say(str(msg.get("text", "")))
    elif kind == "confirm_answer":
        item = hub.pending.get(str(msg.get("id")))
        if item:
            item[1]["ok"] = bool(msg.get("ok"))
            item[0].set()
    elif kind == "list_memories":
        hub.emit(memory_list())
    elif kind == "list_schedule":
        # In its own thread: the schedule is locked while Iris waits for a Yes/No, and this loop must hear the answer.
        threading.Thread(target=lambda: hub.emit(schedule_view(str(msg.get("start", "")))), daemon=True).start()
    elif kind == "schedule_edit":
        threading.Thread(target=edit_schedule, args=(msg,), daemon=True).start()
    elif kind == "list_notes":
        hub.emit(notes_view())
    elif kind == "list_projects":
        threading.Thread(target=project_view, daemon=True).start()
    elif kind in ("project_new", "project_act", "project_open"):
        threading.Thread(target=project_do, args=(msg,), daemon=True).start()
    elif kind in ("toggle_note", "delete_note"):
        # The user clicked it themselves in the Reminders tab, so no popup.
        nid = str(msg.get("id", ""))
        if kind == "toggle_note" and notes_tools.toggle_note(nid):
            hub.add_log("complete_note", "RUN", nid, "ok")
        elif kind == "delete_note" and notes_tools.delete_note(nid):
            hub.add_log("complete_note", "RUN", nid, "deleted")
        hub.emit(notes_view())
    elif kind == "delete_memory":
        # The user clicked delete themselves in the Memory view, so no popup.
        mid = str(msg.get("id", ""))
        if Memory.forget(mid):
            hub.add_log("forget", "MEMORY", mid, "deleted")
        hub.emit(memory_list())
    elif kind == "diagnostics":
        run_diagnostics()
    elif kind == "get_settings":
        threading.Thread(target=lambda: hub.emit(Settings.view()), daemon=True).start()
    elif kind == "save_settings":
        changes = msg.get("changes")
        if isinstance(changes, dict):
            threading.Thread(target=save_settings, args=(changes,), daemon=True).start()
    elif kind == "set_quiet":
        threading.Thread(target=save_settings, args=({"quiet_on": bool(msg.get("on"))},), daemon=True).start()
    elif kind == "canvas_test":
        threading.Thread(target=canvas_test, daemon=True).start()
    elif kind == "calendar_check":
        threading.Thread(target=calendar_check, daemon=True).start()
    elif kind == "calendar_list":
        threading.Thread(target=calendar_list, daemon=True).start()
    elif kind == "calendar_apply":
        threading.Thread(target=calendar_apply, args=(msg,), daemon=True).start()
    elif kind == "calendar_again":
        def again() -> None:
            from Tools import calendar_link
            calendar_link.show_skipped_again()
            calendar_check()
        threading.Thread(target=again, daemon=True).start()
    elif kind == "setup_info":
        threading.Thread(target=setup_info, daemon=True).start()
    elif kind == "pull_model":
        threading.Thread(target=pull_model, args=(str(msg.get("model", "")),), daemon=True).start()
    elif kind == "check_updates":
        threading.Thread(target=check_updates, args=(True,), daemon=True).start()
    elif kind == "install_update":
        threading.Thread(target=install_update, daemon=True).start()
    elif kind == "open_release_page":
        webbrowser.open(Updates.PAGE)
    elif kind == "free_model":
        threading.Thread(target=free_model, daemon=True).start()
    elif kind == "preview_voice":
        threading.Thread(target=preview_voice, args=(str(msg.get("voice", "")),), daemon=True).start()
    elif kind == "quit":
        session.stop()
        threading.Thread(target=close_app, daemon=True).start()


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if ws.headers.get("origin") not in ALLOWED_ORIGINS:
        await ws.close(code=1008)
        return
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_json(hub.snapshot())
    await ws.send_json(pulse())
    updated = Updates.mark_started()               # after an update: tell the helper it worked
    await ws.send_json(update_view())
    if updated:
        await ws.send_json({"type": "toast", "text": updated, "long": True})
        hub.add_log("update", "RUN", updated, "ok")
    # First window of this run: greet, then go straight to listening (after the first-start setup, if it shows).
    if Config.AUTO_LISTEN_ON_START and not session.greeted and not Settings.needs_setup():
        session.greeted = True
        session.start_listening(greeting())
    try:
        while True:
            try:
                msg = await ws.receive_json()
            except (ValueError, KeyError):
                continue
            handle(msg)
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)