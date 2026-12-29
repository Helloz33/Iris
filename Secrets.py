"""Keys and tokens (the web search key, the Canvas token, the calendar link) live in the computer's own password store:
Keychain on macOS, Credential Manager on Windows (through the `keyring` package). Not in settings.json.

    available()          can this computer's password store be used?
    get(name) / put(name, value) / delete(name)
    move_from(stored)    take any keys out of the settings.json values (the V0.9 way) into the store

If the store can't be used (keyring not installed, or no store on this system), Settings keeps the keys in
settings.json as before, so nothing breaks.

The tests never touch the real store: while the data folder is a temporary folder, a store in memory is used.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import paths

SERVICE = "Iris"
NAMES = ("tavily_key", "canvas_token", "calendar_link")


class _MemoryStore:
    """Stand-in for the password store in the tests."""

    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, name):
        return self.items.get((service, name))

    def set_password(self, service, name, value):
        self.items[(service, name)] = value

    def delete_password(self, service, name):
        self.items.pop((service, name), None)


_test_store = _MemoryStore()
_real = None          # the keyring module, once it was loaded; False if it can't be used


def _in_tests() -> bool:
    try:
        return Path(paths.DATA_ROOT).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False


def _store():
    """The password store to use, or None."""
    global _real
    if _in_tests():
        return _test_store
    if _real is None:
        try:
            import keyring
            backend = keyring.get_keyring()
            # 'fail' / 'null' backends mean there is no real store (e.g. a Linux machine without one).
            _real = keyring if getattr(backend, "priority", 0) > 0 and "fail" not in type(backend).__module__ else False
        except Exception:
            _real = False
    return _real or None


def available() -> bool:
    return _store() is not None


def get(name: str) -> str:
    store = _store()
    if store is None:
        return ""
    try:
        return store.get_password(SERVICE, name) or ""
    except Exception:
        return ""


def put(name: str, value: str) -> bool:
    """Store a key ("" removes it). False if the store couldn't be used."""
    store = _store()
    if store is None:
        return False
    try:
        if value:
            store.set_password(SERVICE, name, value)
        else:
            try:
                store.delete_password(SERVICE, name)
            except Exception:
                pass                                      # it wasn't there
        return True
    except Exception:
        return False


def delete(name: str) -> bool:
    return put(name, "")


def move_from(stored: dict) -> bool:
    """Move keys found in the settings.json values into the store. Removes them from `stored` (the caller saves
    the file). -> True if something was moved."""
    moved = False
    for name in NAMES:
        value = stored.get(name)
        if value and available() and put(name, str(value)) and get(name) == str(value):
            stored.pop(name)
            moved = True
    return moved
