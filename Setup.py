"""The first-start setup (the wizard in the UI): what this computer can run, whether Ollama is ready, and
downloading a model with progress.

    machine()            {"ram_gb", "vram_gb", "system", "gpu"}: memory, and graphics memory if there is a card
    recommend(info)      the model tier for this computer: {"model", "why", "size", "others": [...]}
    ollama_status()      {"running", "models": [{"name", "tools", "vision"}]}
    pull(model, report)  download a model in Ollama; report(percent, status) along the way -> (ok, message)

Every answer here is a suggestion: everything can be changed later in SETTINGS.
"""
from __future__ import annotations

import re
import sys

# The model tiers (ROADMAP.md, researched 2026-11-11; to be confirmed by real tests). All use tools + vision.
TIERS = {
    "small": {"model": "qwen3.5:4b", "size": "about 3.5 GB"},
    "standard": {"model": "qwen3.5:9b", "size": "about 6.6 GB"},
    "large": {"model": "gemma4:12b", "size": "about 7.6 GB"},
}
_SAFE_MODEL = re.compile(r"^[a-z0-9][a-z0-9._\-/]{0,80}(:[a-z0-9._\-]{1,40})?$", re.I)


def _windows_vram_gb() -> float:
    """The biggest graphics card memory Windows reports (0 if there's no card or it can't tell)."""
    script = ("Get-ItemProperty -Path 'HKLM:\\SYSTEM\\ControlSet001\\Control\\Class\\"
              "{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' -ErrorAction SilentlyContinue | "
              "ForEach-Object { $_.'HardwareInformation.qwMemorySize' }")
    try:
        from Tools import system
        lines = system._ps_lines(script)
    except Exception:
        return 0.0
    sizes = [int(x) for x in lines if x.isdigit()]
    return round(max(sizes) / 1024 ** 3, 1) if sizes else 0.0


def _windows_gpu_name() -> str:
    try:
        from Tools import system
        names = system._ps_lines("Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }")
    except Exception:
        return ""
    return ", ".join(names[:2])


def machine() -> dict:
    try:
        import psutil
        ram = round(psutil.virtual_memory().total / 1024 ** 3)
    except Exception:
        ram = 0
    info = {"ram_gb": ram, "vram_gb": 0.0, "gpu": "", "system": sys.platform}
    if sys.platform.startswith("win"):
        info["vram_gb"] = _windows_vram_gb()
        info["gpu"] = _windows_gpu_name()
    elif sys.platform == "darwin":
        info["gpu"] = "Apple (shares the computer's memory)"
    return info


def recommend(info: dict | None = None) -> dict:
    info = info or machine()
    ram, vram = info.get("ram_gb", 0), info.get("vram_gb", 0.0)
    if info.get("system") == "darwin":
        # A Mac's graphics share its memory: about 2/3 of it can go to the model.
        tier = "large" if ram >= 24 else "standard" if ram >= 16 else "small"
        why = f"This Mac has {ram} GB of memory."
    elif vram >= 6:
        tier = "large" if vram >= 14 else "standard" if vram >= 8 else "small"
        why = f"Your graphics card has about {vram:g} GB of memory."
    else:
        # No graphics card the model can use: it runs on the processor, which is much slower.
        tier = "standard" if ram >= 32 else "small"
        why = (f"No graphics card with enough memory was found, so the model runs on the processor "
               f"({ram} GB of memory). A smaller model answers faster there.")
    pick = TIERS[tier]
    others = [dict(t, tier=name) for name, t in TIERS.items() if name != tier]
    return {"tier": tier, "model": pick["model"], "size": pick["size"], "why": why, "others": others}


def ollama_status() -> dict:
    try:
        import ollama
        ollama.list()
    except Exception:
        return {"running": False, "models": []}
    try:
        import Settings
        models = Settings.installed_models()
    except Exception:
        models = []
    return {"running": True, "models": models}


def pull(model: str, report=None) -> tuple[bool, str]:
    """Download a model in Ollama (one time). report(percent or None, status text)."""
    model = str(model or "").strip()
    if not _SAFE_MODEL.match(model):
        return False, "That isn't a model name."
    try:
        import ollama
        last = -1
        for part in ollama.pull(model, stream=True):
            total = getattr(part, "total", None) or 0
            done = getattr(part, "completed", None) or 0
            status = getattr(part, "status", "") or ""
            percent = int(done * 100 / total) if total else None
            if report and (percent is None or percent != last):
                report(percent, status)
                last = percent if percent is not None else last
    except Exception as exc:
        text = str(exc)
        if "not found" in text.lower() or "file does not exist" in text.lower():
            return False, f"Ollama doesn't know a model called {model}."
        return False, f"The download stopped ({text[:120]}). Check the internet and try again."
    return True, f"{model} is ready."
