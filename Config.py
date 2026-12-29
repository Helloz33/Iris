"""The default settings. The SETTINGS tab in the app changes them for you (saved in settings.json
in your data folder, see Settings.py); a value set there wins over the one here."""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()  # reads .env in the current directory, if present

# This version. Updates.py compares it with the newest release. x.y.z, or x.y.z-testN for a test build.
VERSION = "1.1.0"

NAME = "Iris"                 # the assistant's name: used in the persona, the UI, notifications and the wake phrase
USER_ADDRESS = "sir"          # how the assistant addresses you; "" to never address you
# The voice: the first one installed on this computer is used (macOS: `say -v '?'` lists them;
# better-sounding Premium/Enhanced voices are in System Settings > Accessibility > Spoken Content >
# System Voice > Manage Voices). If none is installed, the system's default voice is used.
VOICES_MAC = ["Serena (Premium)", "Serena (Enhanced)", "Serena", "Kate (Enhanced)", "Kate", "Samantha (Enhanced)", "Samantha"]
VOICES_WINDOWS = ["Microsoft Hazel Desktop", "Microsoft Zira Desktop"]
VOICE = ""                    # one voice picked in the SETTINGS tab; "" = the first installed one from the lists above
HOME_PLACE = ""               # your town for "what's the weather?", e.g. "Baden, PA". "" = always ask which place
AUTO_LISTEN_ON_START = True   # greet when the window opens, then go straight to listening
# How long the model stays loaded after its last answer. Loaded = fast answers but ~6 GB of memory in use;
# freed = memory back for other apps, but the next answer waits a few seconds while it loads. -1 = never free it.
MODEL_IDLE_MINUTES = 5        # Ollama's own default
# How much text (in tokens, ~3.5 letters each) the model can see at once: instructions + tools + conversation.
# Ollama's own default (4096) is too small for Iris: it silently cut off most of the instructions.
MODEL_CONTEXT = 12288

# Canvas (Tools/canvas.py): checked once a day from this hour on, while Iris is open (and whenever you ask).
CANVAS_CHECK_HOUR = 7
# The weekly briefing (Tools/briefing.py) is given once by itself: weekday 6 = Sunday, from this hour on.
BRIEFING_WEEKDAY = 6
BRIEFING_HOUR = 19

# The program that runs the model: "ollama" or "lmstudio" (LmStudio.py). Picked in SETTINGS > Model.
MODEL_APP = "ollama"
# The model: change it here, or without editing code with IRIS_MODEL=qwen3:8b in .env
MODEL = os.getenv("IRIS_MODEL") or os.getenv("JARVIS_MODEL") or "qwen3.5:9b"


_voice: str | None = None


def voice() -> str:
    """The voice to speak with (checked once, then remembered)."""
    global _voice
    if _voice is None:
        from Tools import system
        wanted = VOICES_WINDOWS if system.IS_WIN else VOICES_MAC
        _voice = system.pick_voice(([VOICE] if VOICE else []) + wanted)
    return _voice


def wake_phrases() -> set[str]:
    """What counts as the wake phrase, with spaces and punctuation removed. Speech recognition
    sometimes mishears a name, so a few close spellings count too."""
    name = "".join(ch for ch in NAME.lower() if ch.isalpha())
    spellings = {name} | ({"iris", "irish", "iriss", "irus", "irys", "eyeris", "ires"} if name == "iris" else set())
    return {f"{s}wakeup" for s in spellings}


def load_saved() -> None:
    """Apply what was changed in the SETTINGS tab (Settings.py). Called once at startup."""
    try:
        import paths
        paths.move_old_data()            # V1.0: data moves out of the project folder (once)
    except Exception as exc:
        print(f"[data] {exc}")
    try:
        import Settings
        Settings.current()
    except Exception as exc:                 # a damaged settings.json must never stop the app
        print(f"[settings] using the defaults: {exc}")
