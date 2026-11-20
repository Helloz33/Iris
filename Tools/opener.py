"""Open an app or a website: "open Spotify", "open my school portal", "open youtube.com".

Opening a website only tells your normal browser to show it, exactly as if you had clicked a
link. The assistant never sees the page. Nicknames for links ("school portal") are saved in
Schedule_data/links.json, which you can also edit by hand.

Safety: only http(s) links, app names can never be paths or carry options, and a web address the
model picked up from web/file/script content this turn is only opened after you say yes.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import paths

from . import memory_tools, system
from .filesystem import ask_permission

# What people say -> the app's real name (macOS). Anything else is matched against installed apps.
APP_ALIASES = {
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "chrome": "Google Chrome", "word": "Microsoft Word", "excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint", "teams": "Microsoft Teams", "settings": "System Settings",
    "system preferences": "System Settings", "imessage": "Messages", "itunes": "Music",
    "apple music": "Music", "terminal": "Terminal", "files": "Finder", "browser": "Safari",
}
# "open notes.py" is a file for the file tools, not a website (.py and .md are real web endings).
_FILE_ENDINGS = {"py", "txt", "md", "json", "csv", "js", "ts", "html", "css", "pdf", "doc", "docx", "xls", "xlsx",
                 "ppt", "pptx", "png", "jpg", "jpeg", "gif", "zip", "log", "sh", "yml", "yaml", "toml", "ipynb"}
_URL = re.compile(r"^(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?$", re.I)
_APP_NAME = re.compile(r"^[\w][\w .+&'()-]{0,59}$")


# --- saved links ---------------------------------------------------------------------------
def _file() -> Path:
    return paths.SCHEDULE_DIR / "links.json"


def _load() -> dict[str, str]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save(links: dict[str, str]) -> bool:
    path = _file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(links, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _key(name: str) -> str:
    words = re.findall(r"[a-z0-9]+", str(name).lower())
    while words and words[0] in ("my", "the", "a", "an"):
        words.pop(0)
    while words and words[-1] in ("website", "site", "page", "link", "app", "application"):
        words.pop()
    return " ".join(words)


def as_url(text: str) -> str:
    """'youtube.com' -> 'https://youtube.com'. '' if it is not a web address we will open."""
    text = str(text).strip().strip("\"'<>").rstrip(".,!?")
    if not text or " " in text or not _URL.match(text):
        return ""
    if not re.match(r"^https?://", text, re.I):
        if text.rsplit(".", 1)[-1].lower() in _FILE_ENDINGS:
            return ""
        text = "https://" + text
    return text


def find_link(name: str) -> tuple[str, str] | None:
    """(nickname, url) for a saved link: an exact match, else the only one containing every word."""
    links, key = _load(), _key(name)
    if not key:
        return None
    for saved, url in links.items():
        if _key(saved) == key:
            return saved, url
    want = key.split()
    hits = [(saved, url) for saved, url in links.items() if all(w in _key(saved).split() for w in want)]
    return hits[0] if len(hits) == 1 else None


def save_link(name: str, url: str = "") -> str:
    """Save a nickname for a web address. An empty url removes the nickname."""
    key = _key(name)
    if not key:
        return "Error: the link needs a name, e.g. school portal."
    links = _load()
    if not str(url).strip():
        hit = find_link(key)
        if not hit:
            return f"Error: there is no saved link called {key}."
        links.pop(hit[0], None)
        return f"Removed the link {hit[0]}." if _save(links) else "Error: the links file could not be written."
    address = as_url(url)
    if not address:
        return "Error: that is not a web address I can open. It should look like https://example.com."
    for saved in [s for s in links if _key(s) == key]:
        links.pop(saved)
    links[key] = address
    return f"Saved link: {key} opens {address}" if _save(links) else "Error: the links file could not be written."


def list_links() -> str:
    links = _load()
    if not links:
        return 'No links are saved yet. Save one with: save https://example.com as school portal.'
    return "; ".join(f"{name}: {url}" for name, url in sorted(links.items()))


# --- apps ----------------------------------------------------------------------------------
def find_app(name: str) -> str:
    """The real name of an installed app, or '' if there is none (or more than one) like it."""
    said = " ".join(str(name).split())
    low = _key(said) or said.lower()
    if not said or not _APP_NAME.match(said):
        return ""
    apps = system.installed_apps()
    if not apps:                                   # this system cannot list its apps
        return "" if system.IS_MAC else said
    by_low = {a.lower(): a for a in apps}
    if low in by_low:
        return by_low[low]
    alias = APP_ALIASES.get(low, "").lower()
    if alias in by_low:
        return by_low[alias]
    words = low.split()
    hits = [a for a in apps if all(w in re.findall(r"[a-z0-9]+", a.lower()) for w in words)]
    return hits[0] if len(hits) == 1 else ""


# --- the tool ------------------------------------------------------------------------------
def resolve(what: str) -> tuple[str, str, str] | None:
    """What 'open <what>' means: ('link', nickname, url), ('url', url, url) or ('app', name, name)."""
    what = " ".join(str(what).split())
    link = find_link(what)
    if link:
        return "link", link[0], link[1]
    url = as_url(what)
    if url:
        return "url", url, url
    app = find_app(what)
    if app:
        return "app", app, app
    return None


def open_item(what: str) -> str:
    """Open an app, a saved link or a web address."""
    what = " ".join(str(what).split())
    if not what:
        return "Error: say what to open, e.g. Spotify or my school portal."
    found = resolve(what)
    if not found:
        return (f"Error: there is no app or saved link called {what}. To save a website, the user can say "
                f"or type: save https://example.com as {_key(what) or what}.")
    kind, name, target = found
    if kind == "app":
        return f"Opened {name}." if system.open_app(name) else f"Error: {name} would not open."
    if kind == "url" and memory_tools.untrusted_now():
        if not ask_permission("open", target, "This turn read web/file/script content, so I'm checking before "
                                                 "opening a web address that came from it."):
            return "Opening cancelled by the user. Do not retry."
    if not system.open_url(target):
        return "Error: the browser would not open."
    site = re.sub(r"^https?://(?:www\.)?", "", target, flags=re.I).split("/")[0]
    return f"Opened {name} in the browser." if kind == "link" else f"Opened {site} in the browser."


# --- understanding plain requests (no model needed) ------------------------------------------
_OPEN = re.compile(r"^(?:(?:hey |ok |okay )?(?:please |can you |could you |would you )*)"
                   r"(open up|open|launch|pull up|bring up|go to|take me to|start up|start)\s+(.+?)"
                   r"(?:\s+(?:for me|please|right now|now|real quick))*\s*[.!?]*$", re.I)
_SAVE = re.compile(r"^(?:please |can you |could you )*(?:save|add|remember|store)\s+(?:the link |link |the website |website )?"
                   r"(\S+\.\S+)\s+as\s+(.+?)\s*[.!?]*$", re.I)
_LIST = re.compile(r"\b(what|which|list|show)\b.*\b(links|websites|sites)\b.*\b(saved|have|there)\b|"
                   r"\b(list|show)( me)? (my |the )?(saved )?links\b", re.I)
_FORGET = re.compile(r"^(?:please )?(?:remove|delete|forget)\s+(?:the |my )?(?:saved )?link\s+(?:to |for |called )?(.+?)\s*[.!?]*$", re.I)


def parse_open_request(text: str) -> dict | None:
    """{'action': 'open'|'save'|'list'|'remove', ...} for requests this module can do by itself.
    'open X' only counts when X really is a saved link, a web address or an installed app, so
    'open calculator.py' and 'start my essay' still go to the model."""
    text = " ".join(str(text).split())
    m = _SAVE.match(text)
    if m and as_url(m.group(1)) and _key(m.group(2)):
        return {"action": "save", "name": _key(m.group(2)), "url": as_url(m.group(1))}
    m = _FORGET.match(text)
    if m and find_link(m.group(1)):
        return {"action": "remove", "name": m.group(1)}
    if _LIST.search(text) and len(text) < 60:
        return {"action": "list"}
    m = _OPEN.match(text)
    if m:
        what = re.sub(r"\s+(?:app|application)$", "", m.group(2), flags=re.I)
        if resolve(what):
            return {"action": "open", "what": what}
    return None
