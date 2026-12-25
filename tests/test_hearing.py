"""Hearing: local Whisper by default, Google as the fallback, and the clean-up of what Whisper writes.
No microphone, no model and no network are used (all replaced here). Temporary data folder.
Run:  python tests/test_hearing.py"""
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
import numpy as np
import speech_recognition as sr
import Settings
from Tools import speech_to_text as stt

# --- tidying what Whisper writes ------------------------------------------------------------------
assert stt.tidy("Add a physics study session from 6 10 to 6 40 pm on Thursday.") == \
    "Add a physics study session from 6:10 to 6:40 pm on Thursday."
assert stt.tidy("set a reminder at 7 30") == "set a reminder at 7:30"
assert stt.tidy("meet at 10 15 am") == "meet at 10:15 am"
assert stt.tidy("I have 3 hours of homework") == "I have 3 hours of homework"
assert stt.tidy("the score was 21 35 today") == "the score was 21 35 today"      # not a time: left alone
# What base.en and small.en really wrote in the 2026-12-06 comparison:
assert stt.tidy("Add a physics study session from 6.10 to 6.40pm on Thursday.") == \
    "Add a physics study session from 6:10 to 6:40 pm on Thursday."
assert stt.tidy("Add a physics study session from 6.10 to 6.40 p.m. on Thursday.") == \
    "Add a physics study session from 6:10 to 6:40 pm on Thursday."
assert stt.tidy("Set a timer for twenty-five minutes.") == "Set a timer for 25 minutes."
assert stt.tidy("Remind me at 7 p.m.") == "Remind me at 7 pm"
assert stt.tidy("the price was 3.50 today") == "the price was 3.50 today"        # a dot that isn't a time
assert stt.tidy("I scored 9.5 out of 10") == "I scored 9.5 out of 10"
for filler in ["you", "You.", "Thanks for watching!", "  "]:
    assert stt.tidy(filler) == "", filler
for real in ["Thank you.", "bye", "okay"]:                                           # real things to say
    assert stt.tidy(real) == real, real

# --- settings: local by default; only the listed choices ------------------------------------------
assert Settings.current()["hearing"] == "local" and Settings.current()["whisper_model"] == "base.en"
assert not Settings.save({"hearing": "siri"})[0]
assert not Settings.save({"whisper_model": "large-v3"})[0]
stt.is_downloaded = lambda name: name == "base.en"
ok, _, notes = Settings.save({"whisper_model": "small.en"})
assert ok and any("downloads the first time" in n for n in notes), notes
assert [m["name"] for m in Settings.view(with_options=False)["hearing_models"]] == list(stt.MODELS)
Settings.save({"whisper_model": "base.en"})

# --- listen(): the phrase goes to Whisper, Google only as a fallback -------------------------------
class FakeMic:
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


audio = sr.AudioData((np.sin(np.arange(16000) / 5) * 8000).astype(np.int16).tobytes(), 16000, 2)
sr.Microphone = FakeMic
stt._recognizer.adjust_for_ambient_noise = lambda source, duration=0.5: None
stt._recognizer.listen = lambda source, timeout=None, phrase_time_limit=None: audio
google_calls, whisper_calls = [], []
stt._recognizer.recognize_google = lambda a: google_calls.append(1) or "check canvas"


def whisper(samples, name="", wait=True):
    whisper_calls.append((samples.dtype, len(samples), name))
    return "Check Canvas."


real_transcribe = stt.transcribe
stt.transcribe = whisper
assert stt.listen() == "Check Canvas." and not google_calls
assert whisper_calls == [(np.float32, 16000, "base.en")]          # 16 kHz float samples, the chosen model


def broken(samples, name="", wait=True):
    raise RuntimeError("model not downloaded and no internet")


stt.transcribe = broken
assert stt.listen() == "check canvas" and google_calls == [1]     # fell back to Google for that phrase

# The hearing model is still downloading (another thread holds it): listening must not wait for it.
stt.transcribe = real_transcribe
stt._model = None
assert stt._model_lock.acquire()
try:
    try:
        stt.model("base.en", wait=False)
        raise AssertionError("should not wait for a download in progress")
    except RuntimeError:
        pass
    google_calls.clear()
    assert stt.listen() == "check canvas" and google_calls == [1]   # Google heard it, no hang
finally:
    stt._model_lock.release()

Settings.save({"hearing": "google"})
stt.transcribe = whisper
whisper_calls.clear()
assert stt.listen() == "check canvas" and not whisper_calls        # Google chosen: Whisper never runs

# Nothing heard in time: "".
def silent(source, timeout=None, phrase_time_limit=None):
    raise sr.WaitTimeoutError()


stt._recognizer.listen = silent
assert stt.listen() == ""

# Iris's own name is the first word Whisper is told to expect.
import Config
assert stt._prompt().startswith(Config.NAME + ".")

# A clipped "What's" comes out as "That's".
for heard, meant in (("That's the current stock price of Nvidia.", "What's the current stock price of Nvidia?"),
                     ("That's the weather tomorrow", "What's the weather tomorrow?"),
                     ("That's the wrong day.", "That's the wrong day."), ("That's great, thanks.", "That's great, thanks."),
                     ("That's the time I leave. Move it to 5.", "That's the time I leave. Move it to 5.")):
    assert stt.tidy(heard) == meant, stt.tidy(heard)
print("PASS hearing")
