"""Hearing: record one phrase from the microphone and turn it into text.

Two ways to turn speech into text (SETTINGS > Voice > Hearing):
  * "local" (the default): Whisper, on this computer (faster-whisper). Private, works offline once the model is
    downloaded, and better with names ("Iris", "Canvas") because it's told to expect them.
  * "google": Google's free online service (the way Iris always heard before V1.0).
If the local model can't be loaded (not downloaded yet and no internet), Iris falls back to Google for that phrase.

Recording is the same either way: SpeechRecognition waits for you to start talking and stops after a pause.

    listen()                 the text of one phrase ("" if nothing was heard)
    transcribe(samples)      16 kHz mono float32 samples -> text (local Whisper)
    tidy(text)               fixes the way Whisper writes times ("6 10 pm" -> "6:10 pm") and drops its
                             well-known filler ("Thanks for watching." heard in silence)
"""
from __future__ import annotations

import re
import threading

import numpy as np
import speech_recognition as sr

import Config

_recognizer = sr.Recognizer()
_recognizer.pause_threshold = 1.4   # wait through short pauses so a sentence is not cut in half

MODELS = ("tiny.en", "base.en", "small.en")
DEFAULT_MODEL = "base.en"
_model = None
_model_name = ""
_model_lock = threading.Lock()


def _settings() -> tuple[str, str]:
    try:
        import Settings
        values = Settings.current()
        return values.get("hearing", "local"), values.get("whisper_model", DEFAULT_MODEL)
    except Exception:
        return "local", DEFAULT_MODEL


def model(name: str = "", download: bool = True, wait: bool = True):
    """The Whisper model, loaded once. Uses the downloaded copy; downloads it the first time if allowed.

    wait=False: if another thread is loading or downloading it right now, raise instead of waiting (so
    listening can use Google for that phrase rather than hang until a download finishes)."""
    global _model, _model_name
    name = name if name in MODELS else DEFAULT_MODEL
    if _model is not None and _model_name == name:
        return _model
    if not _model_lock.acquire(blocking=wait):
        raise RuntimeError("the hearing model is still loading")
    try:
        if _model is not None and _model_name == name:
            return _model
        from faster_whisper import WhisperModel
        try:
            loaded = WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)
        except Exception:
            if not download:
                raise
            _trust_system_certificates()                 # school networks that check https (see Tools/canvas.py)
            loaded = WhisperModel(name, device="cpu", compute_type="int8")     # first time: downloads it
        _model, _model_name = loaded, name
        return _model
    finally:
        _model_lock.release()


def _trust_system_certificates() -> None:
    """Let the one-time download use this computer's trusted certificates (needs the 'truststore' package)."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass


def is_downloaded(name: str) -> bool:
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True)
        return True
    except Exception:
        return False


def _prompt() -> str:
    # Words Iris should expect, so Whisper spells them right (her name above all).
    return (f"{Config.NAME}. Canvas, quiz, test, homework, schedule, timer, reminder, physics, chemistry, "
            "calculus, essay, stocks.")


_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_ONES = {w: i for i, w in enumerate("one two three four five six seven eight nine".split(), 1)}
_FILLER = {"","you", "thanks for watching", "thank you for watching"}   # not "bye" or "thank you": real things to say


def tidy(text: str) -> str:
    text = " ".join(str(text or "").split())
    if re.sub(r"[^a-z ]", "", text.lower()).strip() in _FILLER:
        return ""                                   # Whisper's habit of "hearing" these in silence or noise
    # A clipped "What's" is heard as "That's": "That's the current stock price of Nvidia." was a question.
    text = re.sub(r"^That(?:'|\u2019)s (the (?:current|latest|newest|weather|temperature|forecast|time|date|score|news"
                  r"|(?:stock )?price)\b[^.?!]*)[.?!]?$", r"What's \1?", text)
    # "twenty-five minutes" -> "25 minutes" (the timer would otherwise read only the "five")
    text = re.sub(r"\b(twenty|thirty|forty|fifty)[- ](one|two|three|four|five|six|seven|eight|nine)\b",
                  lambda m: str(_TENS[m.group(1).lower()] + _ONES[m.group(2).lower()]), text, flags=re.I)
    # "6.10 to 6.40pm" -> "6:10 to 6:40 pm" (Whisper sometimes writes times with a dot)
    text = re.sub(r"\b(\d{1,2})\.([0-5]\d)\s*(?=(?:a\.?m\b|p\.?m\b|a\.m\.|p\.m\.|to\b|until\b|-|and\b))",
                  r"\1:\2 ", text, flags=re.I)
    text = re.sub(r"\b(\d{1,2}:[0-5]\d)\s+(?=[,.?!]|$)", r"\1", text)
    # "6:40 p.m." -> "6:40 pm" (the schedule parser reads "pm")
    text = re.sub(r"\b(\d{1,2}(?::[0-5]\d)?)\s*([ap])\.m\.?(?=\W|$)", lambda m: f"{m.group(1)} {m.group(2).lower()}m",
                  text, flags=re.I)
    # "6 10 to 6 40 pm" / "at 7 30" -> "6:10 to 6:40 pm" / "at 7:30" (the schedule parser reads 6:10)
    text = re.sub(r"\b(\d{1,2}) ([0-5]\d)\b(?=\s*(?:a\.?m\.?|p\.?m\.?|to\b|until\b|-|and\b|o'clock|$|[,.?!]))",
                  r"\1:\2", text, flags=re.I)
    text = re.sub(r"\b(at|from|by|until|till) (\d{1,2}) ([0-5]\d)\b", r"\1 \2:\3", text, flags=re.I)
    return text


def transcribe(samples: np.ndarray, name: str = "", wait: bool = True) -> str:
    """wait=False (used while listening): never download here and never wait for a download in progress;
    raise instead, so the caller can use Google for this phrase."""
    whisper = model(name or _settings()[1], download=wait, wait=wait)
    segments, _ = whisper.transcribe(
        samples, language="en", beam_size=5, initial_prompt=_prompt(), vad_filter=True)
    return tidy("".join(s.text for s in segments))


def listen(timeout: int = 5, phrase_time_limit: int = 15) -> str:
    """Record one phrase from the default microphone and return the recognized text.

    Returns "" if nothing was heard in time, or if speech was heard but could not be understood. Raises
    RuntimeError if there is no microphone, or (Google only) the service can't be reached.

    timeout: how many seconds to wait for speech to *start* before giving up.
    phrase_time_limit: max seconds of speech to capture once it starts.
    """
    try:
        with sr.Microphone() as source:
            print("Listening... (speak now)")
            _recognizer.adjust_for_ambient_noise(source, duration=0.5)
            try:
                audio = _recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
            except sr.WaitTimeoutError:
                return ""
    except OSError as exc:
        raise RuntimeError(f"No microphone available: {exc}") from exc

    engine, name = _settings()
    if engine == "local":
        try:
            raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
            return transcribe(np.frombuffer(raw, np.int16).astype(np.float32) / 32768, name, wait=False)
        except Exception as exc:
            print(f"[hearing] local Whisper unavailable ({exc}); using Google for this phrase")
    try:
        return tidy(_recognizer.recognize_google(audio))
    except sr.UnknownValueError:
        return ""
    except sr.RequestError as exc:
        raise RuntimeError(f"Speech recognition service error: {exc}") from exc
