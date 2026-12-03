"""One place that talks to Ollama's chat endpoint.

Turns "thinking" off by default: reasoning models (Qwen3 family) otherwise
think for several seconds before answering, which is painful in a voice
assistant. Models or Ollama versions that don't know the `think` option are
handled by retrying without it.
"""
from __future__ import annotations

import ollama

import Config

THINK = False


def keep_alive() -> str | int:
    """Ollama's keep_alive for the SETTINGS choice: "15m", or -1 to keep the model loaded."""
    minutes = Config.MODEL_IDLE_MINUTES
    return -1 if minutes < 0 else f"{int(minutes)}m"


def chat(model: str, messages: list, tools: list | None = None, options: dict | None = None,
         format: str | dict | None = None):
    """format="json" (or a JSON schema) makes the model reply with JSON only."""
    kwargs = {"model": model, "messages": messages, "keep_alive": keep_alive()}
    if tools:
        kwargs["tools"] = tools
    if options:
        kwargs["options"] = options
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
    try:
        ollama.generate(model=model or Config.MODEL, prompt="", keep_alive=0)
        return True
    except Exception:
        return False