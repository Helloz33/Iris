"""Diagnostics: is everything this app needs working on THIS computer?

The DIAGNOSTICS button runs these checks and shows a green, amber or red line for each, with what
to do about it. This is not the test suite (tests/ checks the code, before a release); this checks
the setup: Ollama, the model, the microphone, the voice, the internet, your data files.

    run(on_result=None, mic_busy=False) -> list of {"id", "name", "status", "detail", "fix"}
    report(results) -> plain text to paste into a bug report (no personal data, home folder as ~)

status is "ok", "warn" (works, but something is missing or slow) or "fail" (needs fixing).
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import sys
import time
from pathlib import Path

import Config
import paths

SLOW_REPLY_SECONDS = 20      # a tiny question taking longer than this is flagged as slow
LOW_DISK_GB = 2


def _result(cid: str, name: str, status: str, detail: str, fix: str = "") -> dict:
    return {"id": cid, "name": name, "status": status, "detail": detail, "fix": fix}


def _short(path) -> str:
    return str(path).replace(str(Path.home()), "~")


# --- the checks ------------------------------------------------------------------------------
def check_ollama() -> dict:
    try:
        import Llm
        Llm.check_running()
    except Exception as exc:
        if Llm.lm_studio():
            return _result("ollama", "LM Studio", "fail", _one_line(exc),
                           "Start its server (LM Studio > Developer tab), then run diagnostics again.")
        return _result("ollama", "Ollama", "fail", f"Not reachable ({_one_line(exc)}).",
                       "Open the Ollama app (or run: ollama serve), then run diagnostics again.")
    return _result("ollama", Llm.app_name(), "ok", "Running.")


def check_model() -> dict:
    model = Config.MODEL
    try:
        import Llm
        caps = Llm.capabilities(model)
    except Exception:
        return _result("model", "Model", "fail", f"{model or 'The model'} is not installed.",
                       "Download it in LM Studio, or pick a model you have in SETTINGS > Model" if Llm.lm_studio() else
                       f"Run: ollama pull {model}   (or pick a model you have in SETTINGS > Model)")
    if caps and "tools" not in caps:
        return _result("model", "Model", "fail", f"{model} is installed but does not support tools.",
                       "Pick another model in SETTINGS > Model (only models that can use tools are offered).")
    extra = " Tools: yes." + (" Vision: yes." if "vision" in caps else " Vision: no." if caps else "")
    return _result("model", "Model", "ok", f"{model} is installed.{extra if caps else ''}")


def check_reply() -> dict:
    """Ask the model one tiny question and time it."""
    try:
        import Llm
        started = time.time()
        response = Llm.chat(Config.MODEL, [{"role": "user", "content": "Reply with the single word: ready"}])
        seconds = time.time() - started
        text = (response.message.content or "").strip()
    except Exception as exc:
        return _result("reply", "Model answers", "fail", f"No answer ({_one_line(exc)}).",
                       f"Check the {Llm.app_name()} and Model lines above. If they are green, restart {Llm.app_name()}.")
    if not text:
        return _result("reply", "Model answers", "warn", f"Answered in {seconds:.1f} s, but the answer was empty.",
                       "Try again. If it stays empty, " + ("pick another model in SETTINGS > Model." if Llm.lm_studio() else
                       "pull the model again: ollama pull " + Config.MODEL))
    if seconds > SLOW_REPLY_SECONDS:
        return _result("reply", "Model answers", "warn", f"Answered in {seconds:.1f} s. That is slow.",
                       "The first answer after starting is slower (the model is loading). If it stays slow, "
                       "close heavy apps or pick a smaller model in SETTINGS > Model.")
    return _result("reply", "Model answers", "ok", f"Answered in {seconds:.1f} s.")


def check_embeddings() -> dict:
    try:
        from Memory import embeddings
        ready, model = embeddings.embedding_ready(), embeddings.EMBED_MODEL
    except Exception as exc:
        return _result("embed", "Memory search", "warn", f"Could not check ({_one_line(exc)}).")
    if ready:
        return _result("embed", "Memory search", "ok", f"{model} is installed: memories are matched by meaning.")
    return _result("embed", "Memory search", "warn", f"{model} is not installed: memories are matched by keywords only.",
                   f"Search for {model} in LM Studio and download it." if Config.MODEL_APP == "lmstudio" else
                   f"Run: ollama pull {model}")


def _mic_app() -> str:
    """The name to look for in the Microphone privacy list."""
    return "Iris" if getattr(sys, "frozen", False) else "Terminal (or VS Code)"


def check_microphone(mic_busy: bool = False) -> dict:
    if mic_busy:
        return _result("mic", "Microphone", "ok", "In use right now (listening), so it is working.")
    try:
        import pyaudio
    except Exception:
        return _result("mic", "Microphone", "fail", "The pyaudio package is not installed.",
                       "macOS: brew install portaudio, then pip install pyaudio")
    audio = None
    try:
        audio = pyaudio.PyAudio()
        device = audio.get_default_input_device_info()
        name = str(device.get("name", "microphone"))
        rate = int(device.get("defaultSampleRate", 16000)) or 16000
        stream = audio.open(format=pyaudio.paInt16, channels=1, rate=rate, input=True, frames_per_buffer=1024)
        try:
            data = b"".join(stream.read(1024, exception_on_overflow=False) for _ in range(max(1, rate // 1024 // 3)))
        finally:
            stream.stop_stream()
            stream.close()
    except Exception as exc:
        return _result("mic", "Microphone", "fail", f"No working microphone ({_one_line(exc)}).",
                       f"Plug in or select a microphone, and allow microphone access for {_mic_app()} in System "
                       "Settings > Privacy & Security > Microphone.")
    finally:
        if audio is not None:
            try:
                audio.terminate()
            except Exception:
                pass
    if not any(data):
        return _result("mic", "Microphone", "warn", f"{name} is giving pure silence.",
                       "That usually means microphone access is switched off: System Settings > Privacy & "
                       f"Security > Microphone, allow {_mic_app()}, then restart the app.")
    return _result("mic", "Microphone", "ok", f"{name} is working.")


def check_hearing() -> dict:
    """Local Whisper: is the model downloaded, and how fast does it turn one second of audio into text?"""
    import Settings
    values = Settings.current()
    if values.get("hearing") != "local":
        return _result("hearing", "Hearing", "ok", "Google (online). SETTINGS > Voice can switch it to this computer.")
    try:
        from Tools import speech_to_text as stt
    except Exception as exc:
        return _result("hearing", "Hearing", "fail", f"Local hearing can't start ({_one_line(exc)}).",
                       "pip install -r requirements.txt (it needs faster-whisper)")
    name = values.get("whisper_model", stt.DEFAULT_MODEL)
    if not stt.is_downloaded(name):
        return _result("hearing", "Hearing", "warn", f"The {name} model isn't downloaded yet, so Google hears for now.",
                       "Start the app with internet once: it downloads by itself.")
    import numpy as np
    start = time.time()
    stt.transcribe(np.zeros(16000, dtype=np.float32), name)
    took = time.time() - start
    return _result("hearing", "Hearing", "ok" if took < 3 else "warn",
                   f"On this computer (Whisper {name}), ready in {took:.1f} s.",
                   "" if took < 3 else "Pick a smaller hearing model in SETTINGS > Voice.")


def check_voice() -> dict:
    try:
        from Tools import system
        voice = Config.voice()
        if system.IS_MAC and not shutil.which("say"):
            return _result("voice", "Voice", "fail", "The macOS 'say' command is missing.", "")
        if system.IS_MAC and not voice:
            wanted = Config.VOICES_MAC[0] if Config.VOICES_MAC else "a voice"
            return _result("voice", "Voice", "warn", "None of the preferred voices is installed, so the system "
                           "default voice is used.",
                           f"Download {wanted} in System Settings > Accessibility > Spoken Content > System Voice > "
                           "Manage Voices, or put a voice you have first in Config.VOICES_MAC.")
    except Exception as exc:
        return _result("voice", "Voice", "warn", f"Could not check ({_one_line(exc)}).")
    return _result("voice", "Voice", "ok", f"Speaking with {voice}." if voice else "Speaking with the system voice.")


def check_internet() -> dict:
    for host in ("www.google.com", "api.tavily.com"):
        try:
            socket.create_connection((host, 443), timeout=4).close()
            return _result("net", "Internet", "ok", "Connected (needed for hearing you and for web search).")
        except OSError:
            continue
    return _result("net", "Internet", "fail", "No connection.",
                   "Hearing you (speech recognition) and web search need the internet. Typing still works.")


def check_search_key() -> dict:
    if (os.getenv("TAVILY_API_KEY") or "").strip():
        return _result("search", "Web search key", "ok", "A Tavily key is set. (The key itself is not tested here.)")
    return _result("search", "Web search key", "warn", "No Tavily key, so web search is off. Everything else works.",
                   "Get a free key at tavily.com and paste it in SETTINGS > Model & keys.")


def check_data() -> dict:
    """Every saved data file opens and is valid; the data folder can be written to."""
    bad, count = [], 0
    for folder in (paths.SCHEDULE_DIR, paths.MEMORY_DIR):
        try:
            files = sorted(folder.glob("*.json")) + sorted(folder.glob("*.jsonl"))
        except OSError:
            files = []
        for path in files:
            count += 1
            try:
                text = path.read_text(encoding="utf-8")
                if path.suffix == ".jsonl":
                    for line in text.splitlines():
                        if line.strip():
                            json.loads(line)
                elif text.strip():
                    json.loads(text)
            except (OSError, ValueError) as exc:
                bad.append(f"{_short(path)} ({_one_line(exc)})")
    if bad:
        return _result("data", "Your data", "fail", "Damaged: " + "; ".join(bad),
                       "Open the file and fix it, or move it away: it is created again, empty, when needed.")
    try:
        paths.DATA_ROOT.mkdir(parents=True, exist_ok=True)
        probe = paths.DATA_ROOT / ".iris_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return _result("data", "Your data", "fail", f"{_short(paths.DATA_ROOT)} cannot be written to ({_one_line(exc)}).",
                       "Check the folder's permissions, or set IRIS_DATA_DIR in .env to a folder you own.")
    return _result("data", "Your data", "ok", f"{count} data file{'s' if count != 1 else ''} readable in "
                   f"{_short(paths.DATA_ROOT)}; the folder can be written to.")


def check_disk() -> dict:
    try:
        free = shutil.disk_usage(paths.DATA_ROOT if paths.DATA_ROOT.exists() else Path.home()).free / 1e9
    except OSError as exc:
        return _result("disk", "Disk space", "warn", f"Could not check ({_one_line(exc)}).")
    if free < LOW_DISK_GB:
        return _result("disk", "Disk space", "warn", f"Only {free:.1f} GB free.",
                       "Free some space: models are several GB and memory needs room to save.")
    return _result("disk", "Disk space", "ok", f"{free:.0f} GB free.")


def _one_line(exc) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return _short(text)[:160]


# --- running them ----------------------------------------------------------------------------
def run(on_result=None, mic_busy: bool = False) -> list[dict]:
    """Run every check in order. on_result(result) is called after each one, so the UI can fill
    in line by line. One check failing (or crashing) never stops the others."""
    ollama_up = True
    checks = [
        ("ollama", "Ollama", check_ollama),
        ("model", "Model", check_model),
        ("reply", "Model answers", check_reply),
        ("embed", "Memory search", check_embeddings),
        ("mic", "Microphone", lambda: check_microphone(mic_busy)),
        ("hearing", "Hearing", check_hearing),
        ("voice", "Voice", check_voice),
        ("net", "Internet", check_internet),
        ("search", "Web search key", check_search_key),
        ("data", "Your data", check_data),
        ("disk", "Disk space", check_disk),
    ]
    results = []
    for cid, name, check in checks:
        if not ollama_up and cid in ("model", "reply", "embed"):
            result = _result(cid, name, "fail", "Skipped: Ollama is not running.", "Fix the Ollama line first.")
        else:
            try:
                result = check()
            except Exception as exc:                     # a check must never take the app down
                result = _result(cid, name, "warn", f"This check itself failed ({_one_line(exc)}).")
        if cid == "ollama" and result["status"] == "fail":
            ollama_up = False
        results.append(result)
        if on_result:
            on_result(result)
    return results


CHECK_NAMES = ["Ollama", "Model", "Model answers", "Memory search", "Microphone", "Hearing", "Voice", "Internet",
               "Web search key", "Your data", "Disk space"]


def report(results: list[dict], version: str = "") -> str:
    """Plain text for a bug report."""
    mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    lines = [f"{Config.NAME} diagnostics {version}".rstrip(),
             f"System: {platform.system()} {platform.release()} ({platform.machine()}), Python {sys.version.split()[0]}",
             f"Model: {Config.MODEL}", ""]
    for r in results:
        lines.append(f"[{mark.get(r['status'], '?   ')}] {r['name']}: {r['detail']}")
        if r.get("fix") and r["status"] != "ok":
            lines.append(f"       Fix: {r['fix']}")
    return "\n".join(lines)


if __name__ == "__main__":            # python Diagnostics.py  -> the same checks in the Terminal
    Config.load_saved()
    print(report(run(on_result=lambda r: print(f"  {r['status']:4}  {r['name']}"))))
