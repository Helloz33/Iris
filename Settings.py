"""Your settings, as changed in the SETTINGS tab. Saved in <data folder>/settings.json.

Config.py holds the defaults; this file only stores what you changed. A setting you never touched
keeps following Config.py (and .env: IRIS_MODEL and TAVILY_API_KEY still work).

    current()            every setting (defaults + your changes), re-read if the file changed,
                         so Wake.py sees a change made in the app without a restart
    save(changes)        check and store changes -> (ok, message, notes)
    quiet_now(now=None)  (is quiet mode on right now?, why, until when)
    view()               what the SETTINGS tab shows (the web search key, Canvas token and calendar link are never sent back)

Keys (the web search key, the Canvas token, the calendar link) are kept in Keychain / Credential Manager (Secrets.py), not in the
file. Keys still in an older settings.json are moved there the first time it is read.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime, timedelta

import Config
import Secrets
import paths

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]          # index = date.weekday()
MAX_QUIET_WINDOWS = 6

# The code defaults, captured once before any saved setting is applied.
DEFAULTS = {
    "name": Config.NAME,
    "user_address": Config.USER_ADDRESS,
    "home_place": Config.HOME_PLACE,
    "auto_listen": Config.AUTO_LISTEN_ON_START,
    "voice": "",                       # "" = the first installed voice from Config.VOICES_MAC / VOICES_WINDOWS
    "model": "",                       # "" = IRIS_MODEL from .env, else Config's default
    "model_app": "ollama",             # the program that runs the model: "ollama" or "lmstudio" (LmStudio.py)
    "lm_model": "",                    # the model picked in LM Studio ("model" is the one in Ollama)
    "tavily_key": "",                  # "" = TAVILY_API_KEY from .env
    "quiet_on": False,                 # the QUIET switch
    "quiet_hours": [],                 # [{"days": ["MO", ...], "start": "08:00", "end": "15:00"}, ...]
    "screen_on": False,                # screen awareness: may look at the screen when asked (Tools/screen.py)
    "model_idle_minutes": Config.MODEL_IDLE_MINUTES,   # free the model's memory after this long idle; -1 = never
    "hearing": "local",                # "local" = Whisper on this computer; "google" = Google's online service
    "whisper_model": "base.en",        # tiny.en / base.en / small.en (bigger = more accurate, more memory)
    "canvas_url": "",                  # the school's Canvas site, https://<school>.instructure.com (Tools/canvas.py)
    "canvas_token": "",                # a Canvas personal access token: read-only use, never sent back to the UI
    "calendar_link": "",               # a private calendar link (Google's "secret address"): works like a password
    "update_check": True,              # look for a newer Iris on GitHub at start and once a day (Updates.py)
    "setup_done": False,               # the first-start setup (Setup.py, the wizard in the UI) was finished or skipped
}
# Not stored in settings.json but saved through the same SAVE buttons: these times live in the schedule.
EXTRA = ("school", "daily")
SECRETS = ("tavily_key", "canvas_token", "calendar_link")
IDLE_CHOICES = [1, 5, 15, 30, 60, -1]
_ENV_MODEL = Config.MODEL
_ENV_TAVILY = os.getenv("TAVILY_API_KEY", "")

_lock = threading.Lock()
_cache: dict | None = None
_cache_mtime: float | None = -1.0


def _file():
    return paths.DATA_ROOT / "settings.json"


# --- reading and applying ---------------------------------------------------------------------
def _read() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k in DEFAULTS} if isinstance(data, dict) else {}


def _mtime() -> float | None:
    try:
        return _file().stat().st_mtime
    except OSError:
        return None


def _apply(values: dict) -> None:
    """Make the rest of the app use these values (everything reads Config at the moment it needs it)."""
    Config.NAME = values["name"]
    Config.USER_ADDRESS = values["user_address"]
    Config.HOME_PLACE = values["home_place"]
    Config.AUTO_LISTEN_ON_START = values["auto_listen"]
    Config.MODEL_APP = values["model_app"]
    Config.MODEL = values["lm_model"] if values["model_app"] == "lmstudio" else values["model"] or _ENV_MODEL
    Config.MODEL_IDLE_MINUTES = values["model_idle_minutes"]
    if Config.VOICE != values["voice"]:
        Config.VOICE = values["voice"]
        Config._voice = None                      # pick again on next use
    key = values["tavily_key"] or _ENV_TAVILY
    if key:
        os.environ["TAVILY_API_KEY"] = key
    else:
        os.environ.pop("TAVILY_API_KEY", None)


def _write(stored: dict) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(stored, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _with_secrets(stored: dict) -> dict:
    """Every setting: the defaults, the file, and the keys from the password store."""
    values = {**DEFAULTS, **stored}
    if Secrets.available():
        for name in SECRETS:
            values[name] = Secrets.get(name) or stored.get(name, "")
    return values


def current() -> dict:
    """All settings. Cheap to call often: the file is only read again when it changed."""
    global _cache, _cache_mtime
    mtime = _mtime()
    with _lock:
        if _cache is None or mtime != _cache_mtime:
            stored = _read()
            if Secrets.move_from(stored):          # keys from an older settings.json -> the password store
                try:
                    _write(stored)
                    mtime = _mtime()
                except OSError:
                    pass
            _cache = _with_secrets(stored)
            _cache_mtime = mtime
            _apply(_cache)
        return dict(_cache)


def reset_cache() -> None:
    """Forget what was read (the tests point the data folder somewhere new)."""
    global _cache, _cache_mtime
    with _lock:
        _cache, _cache_mtime = None, -1.0


# --- checking and saving ----------------------------------------------------------------------
_NAME_OK = re.compile(r"^[A-Za-z][A-Za-z '\-]{0,23}$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _clean_hours(value) -> tuple[list, str]:
    if not isinstance(value, list):
        return [], "Quiet hours must be a list."
    if len(value) > MAX_QUIET_WINDOWS:
        return [], f"At most {MAX_QUIET_WINDOWS} quiet-hour windows."
    out = []
    for i, w in enumerate(value, 1):
        if not isinstance(w, dict):
            return [], f"Quiet hours {i} is not valid."
        days = [d for d in DAYS if d in {str(x).upper() for x in (w.get("days") or [])}]
        start, end = str(w.get("start", "")).strip(), str(w.get("end", "")).strip()
        if not days:
            return [], f"Quiet hours {i}: pick at least one day."
        if not _TIME.match(start) or not _TIME.match(end):
            return [], f"Quiet hours {i}: times look like 08:00 or 15:30."
        start, end = (f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in (start, end))
        if start == end:
            return [], f"Quiet hours {i}: the start and end are the same time."
        out.append({"days": days, "start": start, "end": end})
    return out, ""


def check(changes: dict) -> tuple[dict, str, list[str]]:
    """Check changes. -> (cleaned changes, error or "", notes for the user)."""
    clean, notes = {}, []
    for key, value in (changes or {}).items():
        if key == "school":
            from Schedule.school import check_school
            if not isinstance(value, dict):
                return {}, "School times are not valid.", []
            days, start, end, error = check_school(value.get("days"), value.get("start", ""), value.get("end", ""))
            if error:
                return {}, error, []
            clean[key] = {"days": days, "start": start, "end": end}
            continue
        if key == "daily":
            from Schedule.daily import check_daily
            clean[key], error = check_daily(value)
            if error:
                return {}, error, []
            continue
        if key not in DEFAULTS:
            return {}, f"There is no setting called {key}.", []
        if key == "name":
            value = " ".join(str(value).split())
            if not _NAME_OK.match(value):
                return {}, "The name can use letters, spaces, ' and - (up to 24 characters), starting with a letter.", []
        elif key == "user_address":
            value = " ".join(str(value).split())
            if len(value) > 30:
                return {}, "How she addresses you can be at most 30 characters.", []
        elif key == "home_place":
            value = " ".join(str(value).split())
            if len(value) > 60:
                return {}, "The home town can be at most 60 characters.", []
            if value:
                try:
                    from Tools import weather
                    spot = weather.find_place(value)
                except Exception:
                    spot = "offline"
                if spot is None:
                    return {}, f'The weather service does not know "{value}". Try the town with its state, like "Baden, PA".', []
                if spot == "offline":
                    notes.append("The home town could not be checked right now (no internet?), so it was saved as typed.")
                else:
                    notes.append(f"Home town found: {spot['name']}, {spot['region']}.".replace(", .", "."))
        elif key in ("auto_listen", "quiet_on", "screen_on", "setup_done", "update_check"):
            if not isinstance(value, bool):
                return {}, f"{key} must be on or off.", []
        elif key == "voice":
            value = str(value).strip()
            voices = installed_voices()
            if value and voices and value not in voices:
                return {}, f"The voice {value} is not installed on this computer.", []
        elif key == "model":
            value = str(value).strip()
            models = installed_models()
            if value and models:
                found = next((m for m in models if m["name"] == value), None)
                if not found:
                    return {}, f"The model {value} is not installed. Install it with: ollama pull {value}", []
                if found["tools"] is False:
                    return {}, f"{value} cannot use tools, so {Config.NAME} could not do anything with it. Pick another model.", []
            if value and value != current()["model"]:
                notes.append("The first answer with the new model is slower while it loads.")
        elif key == "model_app":
            if value not in ("ollama", "lmstudio"):
                return {}, "The model runs in Ollama or in LM Studio.", []
        elif key == "lm_model":
            value = str(value).strip()
        elif key == "tavily_key":
            value = str(value).strip()
            if value and (len(value) < 10 or len(value) > 200 or re.search(r"\s", value)):
                return {}, "That does not look like a Tavily key (it has no spaces and usually starts with tvly-).", []
        elif key == "hearing":
            if value not in ("local", "google"):
                return {}, "Hearing is either on this computer (local) or Google.", []
        elif key == "whisper_model":
            from Tools.speech_to_text import MODELS
            if value not in MODELS:
                return {}, "Pick one of the listed hearing models.", []
            from Tools import speech_to_text
            if not speech_to_text.is_downloaded(value):
                notes.append(f"The {value} hearing model downloads the first time Iris listens (one time, needs internet).")
        elif key == "canvas_url":
            from Tools import canvas
            value = str(value).strip()
            if value:
                fixed = canvas.normalize_url(value)
                if not fixed:
                    return {}, "That doesn't look like a Canvas address. It looks like yourschool.instructure.com.", []
                value = fixed
        elif key == "canvas_token":
            value = str(value).strip()
            if value and (len(value) < 20 or len(value) > 200 or re.search(r"\s", value)):
                return {}, "That doesn't look like a Canvas token (a long code with no spaces, from Account > Settings).", []
        elif key == "calendar_link":
            from Tools import calendar_link
            value = str(value).strip()
            if value:
                value, error = calendar_link.check_link(value)
                if error:
                    return {}, error, []
        elif key == "model_idle_minutes":
            if isinstance(value, bool) or value not in IDLE_CHOICES:
                return {}, "Pick one of the choices for freeing the model's memory.", []
        elif key == "quiet_hours":
            value, error = _clean_hours(value)
            if error:
                return {}, error, []
        clean[key] = value
    if {"model_app", "lm_model"} & clean.keys():
        error = _check_lm_studio(clean, notes)
        if error:
            return {}, error, []
    return clean, "", notes


def _check_lm_studio(clean: dict, notes: list[str]) -> str:
    """Switching to LM Studio, or to another model in it: it must be running and have a usable model. -> error or ""."""
    now = current()
    app, model = clean.get("model_app", now["model_app"]), clean.get("lm_model", now["lm_model"])
    if app != "lmstudio" or (now["model_app"], now["lm_model"]) == (app, model) and model:
        return ""                                   # nothing about LM Studio changes: it may be closed
    import LmStudio
    try:
        models = LmStudio.installed()
    except LmStudio.LmStudioError as exc:
        return str(exc)
    usable = [m["name"] for m in models if m["tools"]]
    if not model or "lm_model" not in clean and model not in usable:
        if not usable:
            return (f"LM Studio has no model that can use tools, so {Config.NAME} could not do anything with it. "
                    "Download one there, like Qwen3.5 9B.")
        model = clean["lm_model"] = usable[0]
    if model not in [m["name"] for m in models]:
        return f"The model {model} isn't in LM Studio."
    if model not in usable:
        return f"{model} cannot use tools, so {Config.NAME} could not do anything with it. Pick another model."
    notes.append(f"Using {model} in LM Studio. The first answer is slower while it loads.")
    return ""


def save(changes: dict) -> tuple[bool, str, list[str]]:
    """Check, store and apply changes. -> (ok, error message or "", notes)."""
    global _cache, _cache_mtime
    clean, error, notes = check(changes)
    if error:
        return False, error, []
    school = clean.pop("school", None)
    if school is not None:
        from Schedule.school import set_school
        ok, message = set_school(school["days"], school["start"], school["end"])
        if not ok:
            return False, message, []
    daily = clean.pop("daily", None)
    if daily is not None:
        from Schedule.daily import set_daily
        ok, message, more = set_daily(daily)
        if not ok:
            return False, message, []
        notes += more
    if not clean:
        return True, "", notes
    with _lock:
        stored = _read()
        for key, value in clean.items():
            if key in SECRETS and Secrets.put(key, value):
                stored.pop(key, None)          # kept in Keychain / Credential Manager, not in the file
            elif value == DEFAULTS[key]:
                stored.pop(key, None)          # back to the default: keep the file small
            else:
                stored[key] = value            # (a key lands here only if there is no password store)
        try:
            _write(stored)
        except OSError as exc:
            return False, f"Settings could not be saved ({exc.strerror or exc}).", []
        _cache, _cache_mtime = _with_secrets(stored), _mtime()
        _apply(_cache)
    if clean.get("screen_on"):
        notes.append(_screen_note())
    if "name" in clean:
        notes.append(f'The wake phrase is now "{Config.NAME} wake up". The window title changes the next time the app starts.')
    return True, "", notes


# --- quiet mode -------------------------------------------------------------------------------
def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def quiet_now(now: datetime | None = None) -> tuple[bool, str, str]:
    """(quiet?, "switch" or "hours" or "", until "15:00" or ""). Windows may cross midnight (22:00-07:00)."""
    values = current()
    if values["quiet_on"]:
        return True, "switch", ""
    now = now or datetime.now()
    today, yesterday = DAYS[now.weekday()], DAYS[(now - timedelta(days=1)).weekday()]
    t = now.hour * 60 + now.minute
    for w in values["quiet_hours"]:
        start, end = _minutes(w["start"]), _minutes(w["end"])
        if start < end:
            if today in w["days"] and start <= t < end:
                return True, "hours", w["end"]
        elif (today in w["days"] and t >= start) or (yesterday in w["days"] and t < end):
            return True, "hours", w["end"]
    return False, "", ""


def _screen_note() -> str:
    from Tools import screen
    if screen.has_permission() is False:
        screen._ask_permission()
        return ("Screen awareness is on. macOS also needs to allow it: System Settings > Privacy & Security > "
                "Screen & System Audio Recording, turn on the app Iris runs in, then restart Iris.")
    if screen.model_sees() is False:
        return f"Screen awareness is on, but {Config.MODEL} can't read images. Pick a model marked tools + vision."
    return "Screen awareness is on. I only look when you ask about your screen, and the picture is never saved."


# --- what the tab shows -----------------------------------------------------------------------
def installed_voices() -> list[str]:
    try:
        from Tools import system
        return system.installed_voices()
    except Exception:
        return []


def installed_models() -> list[dict]:
    """[{"name", "tools": True/False/None, "vision": ...}] for the models Ollama has. [] if Ollama is not running."""
    try:
        import ollama
        listed = ollama.list()
    except Exception:
        return []
    out = []
    for m in getattr(listed, "models", None) or []:
        name = getattr(m, "model", "") or ""
        if not name or "embed" in name:
            continue
        caps = None
        try:
            caps = list(getattr(ollama.show(name), "capabilities", None) or []) or None
        except Exception:
            pass
        out.append({"name": name, "tools": None if caps is None else "tools" in caps,
                    "vision": None if caps is None else "vision" in caps})
    return sorted(out, key=lambda m: m["name"])


def _screen_status() -> dict:
    try:
        from Tools import screen, system
        return {"supported": system.can_capture_screen(), "permission": screen.has_permission()}
    except Exception:
        return {"supported": False, "permission": None}


def _school() -> dict | None:
    try:
        from Schedule.school import school_times
        return school_times()
    except Exception:
        return None


def _calendar(link: str) -> dict:
    """What the card shows: never the link itself, only which site it is on."""
    try:
        from Tools import calendar_link
        return {"saved": bool(link), "site": calendar_link.site(link), **calendar_link.status()}
    except Exception:
        return {"saved": bool(link), "site": ""}


def _daily() -> dict | None:
    try:
        from Schedule.daily import daily_times
        return daily_times()
    except Exception:
        return None


def free_other_model(app: str, model: str) -> None:
    """After switching programs: the old one gives its memory back, so two models aren't loaded at once."""
    import LmStudio
    try:
        if app == "lmstudio":
            LmStudio.free(model)
        else:
            import ollama
            if any(m.model == model for m in ollama.ps().models):
                ollama.generate(model=model, prompt="", keep_alive=0)
    except Exception:
        pass


def needs_setup() -> bool:
    """Show the first-start setup? Only on a fresh start: never once it was finished or skipped, and never for
    someone who already used Iris (their settings.json exists from before the setup existed)."""
    return not current()["setup_done"] and not _file().exists()


def _hearing_models() -> list[dict]:
    try:
        from Tools import speech_to_text as stt
        sizes = {"tiny.en": "75 MB", "base.en": "145 MB", "small.en": "480 MB"}
        return [{"name": m, "size": sizes[m], "downloaded": stt.is_downloaded(m)} for m in stt.MODELS]
    except Exception:
        return []


def view(with_options: bool = True) -> dict:
    values = current()
    key = values.pop("tavily_key")
    canvas_token = values.pop("canvas_token")
    calendar = values.pop("calendar_link")
    quiet, why, until = quiet_now()
    out = {
        "type": "settings",
        "values": values,
        "defaults": {k: v for k, v in DEFAULTS.items() if k not in SECRETS},
        "key": {"saved": bool(key), "from_env": bool(not key and _ENV_TAVILY),
                "ends": key[-4:] if key else (_ENV_TAVILY[-4:] if _ENV_TAVILY else "")},
        "canvas": {"token_saved": bool(canvas_token), "ends": canvas_token[-4:] if canvas_token else ""},
        "calendar": _calendar(calendar),
        "hearing_models": _hearing_models(),
        "school": _school(),
        "daily": _daily(),
        "needs_setup": needs_setup(),
        "model_in_use": Config.MODEL,
        "idle_choices": IDLE_CHOICES,
        "env_model": _ENV_MODEL,
        "voice_in_use": Config.voice(),
        "quiet": {"on": quiet, "why": why, "until": until},
        "screen": _screen_status(),
        "file": str(_file()).replace(os.path.expanduser("~"), "~"),
        "keys_in": ("Keychain" if sys.platform == "darwin" else "Credential Manager" if sys.platform.startswith("win")
                    else "the system's password store") if Secrets.available() else "settings.json",
    }
    if with_options:
        out["voices"] = installed_voices()
        out["models"] = installed_models()
        import LmStudio
        out["lm"] = LmStudio.status()
    return out
