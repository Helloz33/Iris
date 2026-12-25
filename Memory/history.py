"""Short-term memory: this conversation.

Two views of the same conversation:
  * the window: the last few turns, given to the model every turn (small context);
  * the full transcript: every turn of the session, used for the end-of-session summary.

Only the user's words and the assistant's final reply are kept. Tool calls and raw
tool output are dropped so they don't eat the (small) context window. A turn can also carry
short notes (from looking at the screen): those live only in the window, never in the full
transcript, so they are never written to disk or summarized into long-term memory.

Every change is passed to on_change (set by Memory), which writes the session to disk,
so a session survives STOP, closing the window, a crash or a power cut.
"""
from __future__ import annotations

import threading
import time

MAX_TURNS = 10        # one turn = one user message + one reply (the model's window)
MAX_CHARS = 700       # each stored message is trimmed to this length
MAX_FULL_TURNS = 120  # the transcript kept for the summary


class History:
    def __init__(self, max_turns: int = MAX_TURNS) -> None:
        self.max_turns = max_turns
        self._turns: list[tuple[str, str, str, str]] = []      # user, reply, screen notes, what the model was sent
        self._full: list[tuple[str, str]] = []
        self.started: float | None = None
        self.last: float = 0.0
        self.on_change = None          # on_change(dict | None)
        self._lock = threading.Lock()

    def _dump(self) -> dict | None:
        if not self._full:
            return None
        return {"started": self.started, "last": self.last, "turns": [list(t) for t in self._full]}

    def _changed(self, data: dict | None) -> None:
        if self.on_change is not None:
            try:
                self.on_change(data)
            except Exception:
                pass

    def add_turn(self, user_text: str, reply: str, notes: str = "", sent: str = "") -> None:
        """sent: the user's message as the model got it, with its background. The window repeats it exactly:
        then the model doesn't have to read the conversation again (never on disk, like the notes)."""
        turn = (user_text[:MAX_CHARS], reply[:MAX_CHARS])
        with self._lock:
            now = time.time()
            self.started = self.started or now
            self.last = now
            self._turns.append(turn + ((notes or "")[:MAX_CHARS], sent))
            if len(self._turns) > self.max_turns:
                # Drop several old turns at once: the model re-reads the conversation whenever its start
                # changes, so dropping one turn every time would make every reply slow.
                self._turns = self._turns[-max(1, self.max_turns * 6 // 10):]
            self._full.append(turn)
            self._full = self._full[-MAX_FULL_TURNS:]
            data = self._dump()
        self._changed(data)

    def messages(self, as_sent: bool = False) -> list[dict]:
        """The window. as_sent: the user's messages with their background, exactly as the model read them."""
        with self._lock:
            out: list[dict] = []
            for user_text, reply, _notes, sent in self._turns:
                out.append({"role": "user", "content": (as_sent and sent) or user_text})
                out.append({"role": "assistant", "content": reply})
            return out

    def screen_notes(self) -> list[str]:
        """Notes from screen looks still in the window, oldest first (for the system prompt)."""
        with self._lock:
            return [notes for _u, _r, notes, _s in self._turns if notes]

    def snapshot(self) -> list[tuple[str, str]]:
        """The whole session so far (not just the model's window)."""
        with self._lock:
            return list(self._full)

    def take(self) -> dict | None:
        """Hand over the session (for summarizing) and start a new, empty one."""
        with self._lock:
            data = self._dump()
            self._turns, self._full = [], []
            self.started, self.last = None, 0.0
        self._changed(None)
        return data

    def clear(self) -> None:
        self.take()

    def __len__(self) -> int:
        with self._lock:
            return len(self._full)