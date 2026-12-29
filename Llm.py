"""One place that talks to the model: Ollama, or LM Studio (LmStudio.py) when that is picked in SETTINGS.

Turns "thinking" off by default: reasoning models (Qwen3 family) otherwise
think for several seconds before answering, which is painful in a voice
assistant. Models or Ollama versions that don't know the `think` option are
handled by retrying without it.
"""
from __future__ import annotations

from types import SimpleNamespace

import ollama

import Config
import LmStudio

THINK = False


def lm_studio() -> bool:
    return Config.MODEL_APP == "lmstudio"


def app_name() -> str:
    return "LM Studio" if lm_studio() else "Ollama"


def check_running() -> None:
    """Raises (with a plain reason) if the program that runs the model doesn't answer."""
    LmStudio.installed() if lm_studio() else ollama.list()


def capabilities(model: str) -> list[str]:
    """["tools", "vision"], what the model can do ([] = not known). Raises if it isn't installed."""
    if lm_studio():
        found = next((m for m in LmStudio.installed() if m["name"] == model), None)
        if not found:
            raise LmStudio.LmStudioError(f"{model} isn't in LM Studio.")
        return ["completion"] + [c for c in ("tools", "vision") if found[c]]
    return list(getattr(ollama.show(model), "capabilities", None) or [])


def keep_alive() -> str | int:
    """Ollama's keep_alive for the SETTINGS choice: "15m", or -1 to keep the model loaded."""
    minutes = Config.MODEL_IDLE_MINUTES
    return -1 if minutes < 0 else f"{int(minutes)}m"


def _request(model: str, messages: list, tools: list | None, options: dict | None) -> dict:
    # Every request asks for the same context size: a different one makes Ollama load the model again.
    kwargs = {"model": model, "messages": messages, "keep_alive": keep_alive(),
              "options": {"num_ctx": Config.MODEL_CONTEXT, **(options or {})}}
    if tools:
        kwargs["tools"] = tools
    return kwargs


def chat_stream(model: str, messages: list, tools: list | None = None, on_text=None, options: dict | None = None,
                format: str | dict | None = None):
    """Like chat(), but calls on_text(piece) while the answer is being written. An exception in on_text stops
    the model. Returns the same kind of response as chat(), with the whole answer."""
    if lm_studio():
        return LmStudio.chat(model, messages, tools, options, format, on_text=on_text)
    kwargs = _request(model, messages, tools, options)
    if format:
        kwargs["format"] = format

    def collect(stream):
        text, calls = "", []
        for part in stream:
            calls += part.message.tool_calls or []
            piece = part.message.content or ""
            if piece:
                text += piece
                if on_text:
                    on_text(piece)
        return SimpleNamespace(message=ollama.Message(role="assistant", content=text, tool_calls=calls or None))

    try:
        return collect(ollama.chat(think=THINK, stream=True, **kwargs))
    except ollama.ResponseError as exc:
        if "think" in str(exc).lower():
            return collect(ollama.chat(stream=True, **kwargs))      # the model has no think switch
        raise


def is_loaded(model: str | None = None) -> bool:
    """Is the model in memory now? (False too when Ollama doesn't answer.)"""
    if lm_studio():
        return LmStudio.is_loaded(model or Config.MODEL)
    try:
        return any(m.model == (model or Config.MODEL) for m in ollama.ps().models)
    except Exception:
        return False


def chat(model: str, messages: list, tools: list | None = None, options: dict | None = None,
         format: str | dict | None = None):
    """format="json" (or a JSON schema) makes the model reply with JSON only."""
    if lm_studio():
        return LmStudio.chat(model, messages, tools, options, format)
    kwargs = _request(model, messages, tools, options)
    if format:
        kwargs["format"] = format
    try:
        return ollama.chat(think=THINK, **kwargs)
    except TypeError:
        # Older ollama Python client: no `think` argument.
        return ollama.chat(**kwargs)
    except Exception as exc:
        if "think" in str(exc).lower():
            # Model doesn't support the think switch.
            return ollama.chat(**kwargs)
        raise


def free_model(model: str | None = None) -> bool:
    """Unload the model now, giving its memory back (the next answer loads it again)."""
    if lm_studio():
        return LmStudio.free(model or Config.MODEL)
    try:
        ollama.generate(model=model or Config.MODEL, prompt="", keep_alive=0)
        return True
    except Exception:
        return False