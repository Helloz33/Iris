"""Yes/No permission for schedule changes that need it (fixed events, days off, clearing a day).

Calls go through permission.ask(...) at call time, so the app's popup (or a test) can replace it.

Changes the user makes by clicking in the SCHEDULE tab run inside `with clicked(sure):`. They pressed the button
themselves, so nothing asks "may I change this?". A change that takes time away from a task still needs a yes: then
NeedsYes stops the change before anything is saved, the tab shows the reason, and the second press sends sure=True.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

_click = threading.local()
CLICK_IS_YES = {"add a fixed event", "change a fixed event", "delete a fixed event",
                "skip one day of a fixed event", "put back one day of a fixed event"}


class NeedsYes(Exception):
    """A clicked change has a consequence the user should see first."""


@contextmanager
def clicked(sure: bool = False):
    _click.on, _click.sure = True, bool(sure)
    try:
        yield
    finally:
        _click.on = False


def ask(action: str, target: str, detail: str = "") -> bool:
    if getattr(_click, "on", False):
        if _click.sure or action in CLICK_IS_YES:
            return True
        raise NeedsYes(detail.replace(" Still go ahead?", ""))
    from Tools.filesystem import ask_permission     # imported late: Tools imports Schedule too
    return ask_permission(action, target, detail)
