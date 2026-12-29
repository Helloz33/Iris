"""LM Studio instead of Ollama: talks to the server LM Studio runs on this computer (Developer tab > Start server).

    status()                 {"running", "models": [{"name", "tools", "vision"}]}
    chat(...)                same arguments and same kind of answer as Llm.chat / Llm.chat_stream
    embed(text)              memory search with the same embedding model as Ollama's (nomic-embed-text)
    is_loaded / free         is the model in memory; take it out

LM Studio copies OpenAI's web format, so this needs no extra library (httpx comes with the ollama package).
Three things it does differently, handled here:
  - a wrong model name is answered by whatever model is loaded, so the name is checked first;
  - the context size is fixed when the model loads, so Iris loads it herself with room for all her instructions;
  - it has no plain "JSON only" switch, it wants a schema.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from urllib.parse import urlsplit

import httpx
import ollama

import Config

URL = os.getenv("IRIS_LMSTUDIO_URL") or "http://localhost:1234"
if urlsplit(URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    URL = "http://localhost:1234"            # only ever this computer: what you say doesn't leave it
EMBED_KEY = "nomic-embed-text-v1.5"          # the same model as Ollama's nomic-embed-text, so saved memories still match
START_HINT = "Open LM Studio, go to the Developer tab and start the server."
_OPTIONS = {"temperature": "temperature", "num_predict": "max_tokens", "top_p": "top_p", "top_k": "top_k",
            "presence_penalty": "presence_penalty", "repeat_penalty": "repeat_penalty", "seed": "seed", "stop": "stop"}
_loading = threading.Lock()


class LmStudioError(Exception):
    """Something the user should read, in plain words."""


# --- asking the server -----------------------------------------------------------------------------
def _client(seconds: float = 300) -> httpx.Client:
    # trust_env=False: a school's or parent's web filter must not get in between two programs on this computer.
    return httpx.Client(base_url=URL, timeout=httpx.Timeout(seconds, connect=3), trust_env=False)


def _problem(reply: httpx.Response) -> str:
    try:
        error = reply.json().get("error")
        text = error.get("message") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        text = ""
    return " ".join(str(text or f"error {reply.status_code}").split())[:200]


def _checked(reply: httpx.Response) -> httpx.Response:
    if reply.status_code in (401, 403):
        raise LmStudioError("LM Studio asks for an API token. Turn that off in its Developer tab > Server Settings.")
    if reply.status_code >= 400:
        raise LmStudioError(f"LM Studio said: {_problem(reply)}")
    return reply


def _ask(method: str, path: str, body: dict | None = None, seconds: float = 300) -> dict:
    try:
        with _client(seconds) as client:
            return _checked(client.request(method, path, json=body)).json()
    except httpx.TimeoutException:
        raise LmStudioError("LM Studio took too long to answer.") from None
    except httpx.HTTPError:
        raise LmStudioError(f"LM Studio isn't answering. {START_HINT}") from None
    except ValueError:
        raise LmStudioError("LM Studio's answer made no sense. Update LM Studio, then try again.") from None


def _models() -> list[dict]:
    try:
        found = _ask("GET", "/api/v1/models", seconds=10).get("models")
    except LmStudioError as exc:
        if "said:" in str(exc):
            raise LmStudioError("This LM Studio is too old for Iris. Update it to 0.4 or newer.") from None
        raise
    return [m for m in found or [] if isinstance(m, dict) and m.get("key")]


# --- which models are there --------------------------------------------------------------------------
def installed() -> list[dict]:
    """[{"name", "tools", "vision"}] of the chat models. Raises LmStudioError if the server doesn't answer."""
    out = []
    for m in _models():
        if m.get("type") != "llm":
            continue
        can = m.get("capabilities") or {}
        roomy = (m.get("max_context_length") or Config.MODEL_CONTEXT) >= Config.MODEL_CONTEXT
        out.append({"name": m["key"], "tools": bool(can.get("trained_for_tool_use")) and roomy,
                    "vision": bool(can.get("vision"))})
    return sorted(out, key=lambda m: m["name"])


def status() -> dict:
    try:
        return {"running": True, "models": installed(), "error": ""}
    except LmStudioError as exc:
        return {"running": False, "models": [], "error": str(exc)}


def _find(model: str) -> dict:
    found = next((m for m in _models() if m["key"] == model), None)
    if not found:
        raise LmStudioError(f"{model} isn't in LM Studio. Download it there, or pick another model in SETTINGS > Model."
                            if model else "No LM Studio model is picked yet. Pick one in SETTINGS > Model.")
    return found


# --- in and out of memory ----------------------------------------------------------------------------
def _unload(entry: dict) -> None:
    for instance in entry.get("loaded_instances") or []:
        _ask("POST", "/api/v1/models/unload", {"instance_id": instance["id"]}, seconds=30)


def _ready(model: str) -> tuple[str, dict]:
    """Make sure the model is loaded with enough room for Iris's instructions. -> (its id, what LM Studio says of it)."""
    with _loading:
        entry = _find(model)
        for instance in entry.get("loaded_instances") or []:
            if ((instance.get("config") or {}).get("context_length") or 0) >= Config.MODEL_CONTEXT:
                return instance["id"], entry
        _unload(entry)                      # loaded with too little room: twice in memory would be worse
        body = {"model": model, "context_length": Config.MODEL_CONTEXT}
        minutes = Config.MODEL_IDLE_MINUTES
        timed = {**body, "ttl_seconds": int(minutes) * 60} if minutes > 0 else body
        try:
            loaded = _ask("POST", "/api/v1/models/load", timed)
        except LmStudioError as exc:
            if "ttl_seconds" not in str(exc):
                raise
            loaded = _ask("POST", "/api/v1/models/load", body)       # an older one: it stays loaded until "Free it now"
        return loaded.get("instance_id") or model, entry


def is_loaded(model: str) -> bool:
    try:
        return any(((i.get("config") or {}).get("context_length") or 0) >= Config.MODEL_CONTEXT
                   for i in _find(model).get("loaded_instances") or [])
    except LmStudioError:
        return False


def free(model: str) -> bool:
    try:
        _unload(_find(model))
        return True
    except LmStudioError:
        return False


# --- chat ----------------------------------------------------------------------------------------------
def _picture(image) -> str:
    raw = image if isinstance(image, (bytes, bytearray)) else None
    if raw is None:
        raw = base64.b64decode(str(image))
    kind = "jpeg" if raw[:2] == b"\xff\xd8" else "webp" if raw[8:12] == b"WEBP" else "gif" if raw[:3] == b"GIF" else "png"
    return f"data:image/{kind};base64,{base64.b64encode(raw).decode()}"


def to_openai(messages: list) -> list[dict]:
    """Iris keeps the conversation in Ollama's form. LM Studio wants an id on every tool call and its result."""
    out, waiting, count = [], [], 0
    for m in messages:
        get = m.get if isinstance(m, dict) else lambda key, default=None, m=m: getattr(m, key, default)
        role, content = get("role"), get("content") or ""
        item: dict = {"role": role, "content": content}
        if get("images"):
            item["content"] = [{"type": "text", "text": content}] + [
                {"type": "image_url", "image_url": {"url": _picture(getattr(i, "value", i))}} for i in get("images")]
        if role == "assistant":
            waiting, calls = [], []
            for call in get("tool_calls") or []:
                f = call["function"] if isinstance(call, dict) else call.function
                name, args = (f["name"], f["arguments"]) if isinstance(f, dict) else (f.name, f.arguments)
                count += 1
                waiting.append((f"call_{count}", name))
                calls.append({"id": f"call_{count}", "type": "function", "function": {
                    "name": name, "arguments": args if isinstance(args, str) else json.dumps(dict(args or {}))}})
            if calls:
                item["tool_calls"] = calls
        elif role == "tool":
            if waiting:
                item["tool_call_id"] = waiting.pop(0)[0]
            else:                      # a result nobody asked for in so many words (a forced web search)
                count += 1
                name = get("tool_name") or "tool"
                call = {"id": f"call_{count}", "type": "function", "function": {"name": name, "arguments": "{}"}}
                if out and out[-1]["role"] == "assistant" and not out[-1].get("tool_calls"):
                    out[-1]["tool_calls"] = [call]
                else:
                    out.append({"role": "assistant", "content": "", "tool_calls": [call]})
                item["tool_call_id"] = f"call_{count}"
        out.append(item)
    return out


def _message(text: str, calls: list[dict]):
    """The answer in the form the rest of Iris knows."""
    made = []
    for call in calls:
        try:
            args = json.loads(call["arguments"] or "{}")
        except ValueError:
            args = None
        if call["name"] and isinstance(args, dict):
            made.append(ollama.Message.ToolCall(function=ollama.Message.ToolCall.Function(name=call["name"], arguments=args)))
        else:
            raise LmStudioError("The model's request to use a tool was garbled. Try again, or pick another model.")
    return ollama.Message(role="assistant", content=text, tool_calls=made or None)


class _NoThinking:
    """Passes the answer on without a <think>...</think> part in front (some models write it into the answer)."""

    def __init__(self, on_text=None):
        self.on_text, self.text, self._held, self._open = on_text, "", "", True

    def add(self, piece: str) -> None:
        if self._open:
            self._held += piece
            start = self._held.lstrip()
            if start.startswith("<think>"):
                if "</think>" not in start:
                    return
                piece = start.split("</think>", 1)[1].lstrip()
                if not piece:                       # the answer itself is still to come
                    self._held = ""
                    return
            elif "<think>".startswith(start):       # too early to tell (also: nothing but spaces yet)
                return
            else:
                piece = self._held
            self._open, self._held = False, ""
        self.text += piece
        if piece and self.on_text:
            self.on_text(piece)

    def end(self) -> str:
        if self._open and self._held and not self._held.lstrip().startswith("<think>"):
            self._open, held, self._held = False, self._held, ""
            self.add(held)
        return self.text


def chat(model: str, messages: list, tools: list | None = None, options: dict | None = None,
         format: str | dict | None = None, on_text=None):
    """One answer. on_text(piece) is called while it's being written; an exception in it stops the model."""
    name, entry = _ready(model)
    body: dict = {"model": name, "messages": to_openai(messages), "stream": True}
    body.update({_OPTIONS[k]: v for k, v in (options or {}).items() if k in _OPTIONS})
    if tools:
        body["tools"] = tools
    if format:
        schema = format if isinstance(format, dict) else {"type": "object"}
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
    thinking = (entry.get("capabilities") or {}).get("reasoning") or {}
    if "off" in (thinking.get("allowed_options") or []):
        body["reasoning_effort"] = "none"           # like Llm.THINK: thinking first is too slow for talking
    try:
        return _answer(body, on_text)
    except LmStudioError as exc:
        if "reasoning_effort" in body and "reason" in str(exc).lower():
            del body["reasoning_effort"]
            return _answer(body, on_text)
        raise


def _answer(body: dict, on_text):
    from types import SimpleNamespace
    text, calls = _NoThinking(on_text), {}
    try:
        with _client() as client, client.stream("POST", "/v1/chat/completions", json=body) as reply:
            if reply.status_code >= 400:
                reply.read()
                _checked(reply)
            for line in reply.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                part = json.loads(data)
                if part.get("error"):
                    error = part["error"]
                    raise LmStudioError("LM Studio said: " + str(error.get("message") if isinstance(error, dict) else error)[:200])
                delta = ((part.get("choices") or [{}])[0]).get("delta") or {}
                for c in delta.get("tool_calls") or []:
                    call = calls.setdefault(c.get("index", 0), {"name": "", "arguments": ""})
                    f = c.get("function") or {}
                    call["name"] = call["name"] or f.get("name") or ""
                    call["arguments"] += f.get("arguments") or ""
                if delta.get("content"):
                    text.add(delta["content"])
    except httpx.TimeoutException:
        raise LmStudioError("LM Studio took too long to answer.") from None
    except httpx.HTTPError:
        raise LmStudioError(f"LM Studio stopped answering. {START_HINT}") from None
    except json.JSONDecodeError:
        raise LmStudioError("LM Studio's answer was cut off. Try again.") from None
    return SimpleNamespace(message=_message(text.end(), [calls[i] for i in sorted(calls)]))


# --- memory search ----------------------------------------------------------------------------------
def embed(text: str) -> list[float] | None:
    """None if LM Studio doesn't have the embedding model (then memories are matched by keywords)."""
    try:
        key = next((m["key"] for m in _models() if m.get("type") == "embedding" and EMBED_KEY in m["key"]), None)
        if not key:
            return None
        return list(_ask("POST", "/v1/embeddings", {"model": key, "input": [text]}, seconds=60)["data"][0]["embedding"])
    except (LmStudioError, KeyError, IndexError, TypeError):
        return None
