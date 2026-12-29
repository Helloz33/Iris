"""The agent: builds the prompt, runs the model's tool-calling loop, and remembers the turn.

    ToolSchemas.py  the tools the model may call (TOOLS) and the function behind each (FUNCTIONS)
    QuickPaths.py   common requests handled directly by rules, before the model is asked
    Config.py       the model, name, voice and other settings
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any

import Config
import Llm
import Memory
import QuickPaths
from Personality import build_system_prompt, search_announcement, with_context
from QuickPaths import phrase as _phrase
from QuickPaths import quick_reply
from Schedule.events import moved_reply, settle_day, settle_move
from ToolSchemas import FUNCTIONS, TOOLS
from Tools import (
    SANDBOX,
    UNTRUSTED_TOOLS,
    listen,
    mark_untrusted,
    now_line,
    reset_untrusted,
    speak,
)
from Tools.memory_tools import mark_untrusted, untrusted_now
from Tools import screen

MODEL = Config.MODEL      # the model at startup; the SETTINGS tab can change Config.MODEL later, so read that
MAX_TOOL_CALLS = 8


# --- Spoken status ("Searching for ...") --------------------------------
# The UI registers a handler that speaks short status lines while a slow tool
# runs. With no handler (terminal use) it just prints.
_status_handler = None


def set_status_handler(handler) -> None:
    """handler(text) -> None; it may block while the text is spoken."""
    global _status_handler
    _status_handler = handler


def _announce(text: str) -> None:
    print(f"[status] {text}")
    if _status_handler is not None:
        try:
            _status_handler(text)
        except Exception:
            pass


# --- Speaking while the answer is still being written ---------------------
# The app registers a handler that gets each finished sentence at once. With no handler (terminal use, quiet
# mode) nothing is sent early. run_turn() still returns the whole reply.
_early = threading.local()       # per thread: a stopped turn that is still ending can't touch the next turn's


def set_sentence_handler(handler) -> None:
    """For turns run in this thread: handler(sentence, first) -> None. first: this sentence starts a new answer."""
    _early.handler = handler


_SENTENCE_END = re.compile(r"[.!?][\"')\u201d\u2019]?(?=\s)")
_NOT_AN_END = re.compile(r"(?:\b(?:mr|mrs|ms|dr|st|vs|etc|no|approx|[a-z])|\b[a-z]\.[a-z]|\b\d+)\.$", re.I)
_MIN_SENTENCE = 12          # shorter ones ("Sure.") wait for the next sentence


class _EarlySentences:
    """Collects the model's text and passes on each finished sentence, unless the answer looks like one that
    _run_loop() will replace (a promised search, a schedule change that was only claimed, a tool call as text)."""

    def __init__(self, handler, user_text: str, may_claim: bool, searched: bool = False) -> None:
        self.handler, self.user_text, self.may_claim = handler, user_text, may_claim
        self.searched = searched            # after a real search, "no current price in the results" may be true
        self.text, self.sent, self.held = "", 0, False

    def __call__(self, piece: str) -> None:
        _check_cancelled()                  # stopped by the user: also stops the model
        self.text += piece
        if self.held:
            return
        if self.text.lstrip()[:1] in ("{", "[", "`", "<") or "```" in self.text:
            self.held = True
            return
        for match in _SENTENCE_END.finditer(self.text, self.sent):
            end, sentence = match.end(), self.text[self.sent:match.end()]
            if len(sentence.strip()) < _MIN_SENTENCE or _NOT_AN_END.search(sentence):
                continue
            if sentence.count("**") % 2 or sentence.count("*") % 2 or sentence.count("`") % 2:
                continue                    # **bold** that goes on into the next sentence
            so_far = self.text[:end].strip()
            if _promises_search(so_far) or not self.searched and _denies_search(so_far) or not self.may_claim and _claims_schedule_change(so_far, self.user_text):
                self.held = True
                return
            first, self.sent = self.sent == 0, end
            self.handler(tidy_reply(sentence.strip()), first)


# Small models sometimes SAY they are searching instead of calling the tool.
_PROMISE_RE = re.compile(
    r"\b(searching|search the web|search for|look(ing)? (it |that |this )?up|"
    r"let me (check|look|find|search|pull)|checking the web|pulling up)\b",
    re.IGNORECASE,
)



_SCHEDULE_TOOLS = {"add_task", "update_task", "log_task_progress", "delete_task", "add_event", "place_event", "clear_day", "add_note", "complete_note", "clear_notes", "update_event", "delete_event", "set_goal", "set_day_off", "plan_week"}

# The model says it changed the schedule ("I've added...") without calling a tool.
_CLAIM_RE = re.compile(
    r"\b(i('| ha)?ve|i|we|has been|have been|is now|are now|now)\b[^.?!]{0,40}"
    r"\b(added|scheduled|booked|put|placed|moved|rescheduled|updated|removed|deleted|"
    r"cancel(l)?ed|set|confirmed)\b|\b(added|scheduled|booked) (it|that|them)\b",
    re.IGNORECASE,
)


_CHANGE_ASK = re.compile(r"\b(add|remove|delete|cancel|clear|move|shift|push|postpone|reschedule|rename|schedule|book|set|drop|mark)\b", re.I)
_BARE_OK = re.compile(r"^\W*(?:done|all\s+set|all\s+done|okay|ok|sure|got\s+it|taken\s+care\s+of|consider\s+it\s+done)"
                      r"(?:[,.!]?\s*(?:sir|ma'am))?\W*$", re.I)


# "I've moved it to Saturday. Is that right?" is a claim too, although it ends in a question.
_DONE_RE = re.compile(
    r"\b(?:i(?:'|\u2019)ve|i have|has been|have been)\s+(?:now\s+|just\s+|successfully\s+)?"
    r"(?:added|scheduled|booked|moved|rescheduled|updated|changed|shifted|removed|deleted|cancell?ed)\b", re.IGNORECASE)


# "I'll reschedule it to Saturday. Done, sir.", again without calling a tool.
_WILL_RE = re.compile(r"\b(?:i(?:'|\u2019)ll|i will)\s+(?:now\s+|just\s+)?(?:add|schedule|book|move|reschedule|update|change|"
                      r"shift|push|remove|delete|cancel)\b(?![^.!?]*\b(?:if|once|when|after|unless)\b)", re.IGNORECASE)
_THEN_DONE = re.compile(r"[.!]\s*(?:all\s+)?(?:done|set)\b(?:[,\s]+(?:sir|ma'am))?\s*[.!]", re.IGNORECASE)


def _claims_schedule_change(content: str, user_text: str = "") -> bool:
    if content and len(content) < 400 and _CHANGE_ASK.search(user_text or "") and (
            _THEN_DONE.search(content) or "?" not in content and _WILL_RE.search(content)):
        return True
    if "?" in (content or "") and len(content) < 400 and _CHANGE_ASK.search(user_text or "") and any(
            _DONE_RE.search(part) for part in re.findall(r"[^.!?]+[.!](?=\s|$)", content)):
        return True
    if bool(content) and _BARE_OK.match(content) and _CHANGE_ASK.search(user_text or ""):
        return True                      # "Done." to "remove the essay" without calling a tool
    return bool(content) and len(content) < 400 and "?" not in content and bool(_CLAIM_RE.search(content))


_DATE_AND_TIME = re.compile(r"\s*(\d{4}-\d\d-\d\d)[T ]+(\d{1,2}:\d\d)(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?\s*")


def _split_times(arguments: dict) -> dict:
    """Some models write start as "2026-12-30T14:00": make that a date and a time."""
    out = dict(arguments)
    for key in ("end", "start"):
        m = _DATE_AND_TIME.fullmatch(str(out.get(key) or ""))
        if m:
            out[key] = m.group(2)
            if key == "start" and not out.get("date") and not out.get("repeat_days"):
                out["date"] = m.group(1)
    return out


def _promises_search(content: str) -> bool:
    return bool(content) and len(content) < 300 and bool(_PROMISE_RE.search(content))


# "I cannot access live market data": not true, web_search can.
_LIVE = r"(?:live|real[- ]?time|up[- ]to[- ]date|current|latest|stock|market|internet|web|online|news)"
_DENIAL_RE = re.compile(
    r"\b(?:can(?:'|\u2019)?t|cannot|can not|unable to|not able to|don(?:'|\u2019)?t have|do not have|no)\b"
    r"(?:\s+(?:access|browse|check|look up|get|fetch|see|provide|retrieve|search|have|to|any|the|a|on|direct|ability))*"
    rf"\s+{_LIVE}\b[^.?!]{{0,40}}?\b(?:data|prices?|quotes?|information|info|internet|web|news|scores?|results|feeds?|access)\b"
    r"|\b(?:can(?:'|\u2019)?t|cannot|unable to|not able to)\s+(?:access|browse|search|use)\s+(?:the\s+)?(?:internet|web)\b",
    re.IGNORECASE,
)


def _denies_search(content: str) -> bool:
    return bool(content) and len(content) < 400 and bool(_DENIAL_RE.search(content))


def _make_call(name: str, arguments: dict):
    class FunctionCall:
        pass

    class Call:
        pass

    call = Call()
    call.function = FunctionCall()
    call.function.name = name
    call.function.arguments = arguments
    return call


def _calls_from_content(content: str) -> list:
    """Some Qwen/Ollama combinations return a tool call as JSON in
    message.content instead of populating message.tool_calls."""
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return []

    if (
        isinstance(parsed, dict)
        and parsed.get("name") in FUNCTIONS
        and isinstance(parsed.get("arguments"), dict)
    ):
        return [_make_call(parsed["name"], parsed["arguments"])]

    return []


def plain_error(name: str, exc: Exception) -> str:
    """A tool crashed: describe it in plain words the model can pass on, and stop it retrying."""
    reason = " ".join(str(exc).split()) or type(exc).__name__
    if name == "web_search":
        return (f"Error: {reason} Tell the user plainly in one short sentence and do not try "
                "the search again this turn.")
    return f"Error: {name.replace('_', ' ')} did not work ({reason}). Tell the user plainly."


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")


def drop_done(text: str) -> str:
    """"The capital is Paris. Done, sir." -> without the "Done", for an answer that did nothing."""
    return re.sub(r"(?<=[.!?])\s+(?:all\s+)?done(?:,\s*[\w' ]{1,20})?[.!]*\s*$", "", text, flags=re.I) if isinstance(text, str) else text


def tidy_reply(text: str) -> str:
    """Replies are spoken: remove markdown the model slipped in (**bold**, ### headings, bullets, emoji)."""
    if isinstance(text, str):                         # "Iris: Hello." -> "Hello." (copied from the examples)
        text = re.sub(rf"^\s*(?:\*\*)?{re.escape(Config.NAME)}(?:\*\*)?\s*:(?:\*\*)?\s*", "", text, flags=re.I)
    if not isinstance(text, str) or not re.search(r"[*#`_]|^\s*[-•]\s", text, re.M) and not _EMOJI.search(text):
        return text
    if "```" in text:
        return text                                   # real code: leave it exactly as written
    text = _EMOJI.sub("", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)             # ### Heading
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)                       # **bold**
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])", r"\1", text)  # *italic*
    text = re.sub(r"^\s*[-*•]\s+", "", text, flags=re.M)                  # bullets
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# One turn at a time. When the user stops a turn (or starts a new one) while it is still thinking, the old
# turn is cancelled: it stops at its next step, runs no more tools, isn't remembered, and the new turn waits
# for it. Without this the two ran side by side: the old answer was lost, both slowed each other down, and
# the new turn's reset_untrusted() could clear the old turn's "read outside content" flag.
_turn_lock = threading.Lock()
_cancelled = threading.Event()


class _Cancelled(Exception):
    pass


def cancel() -> None:
    """Stop the turn that is running now (if any) at its next step."""
    _cancelled.set()


def answering() -> bool:
    """Is a turn running right now? (Projects wait for it.)"""
    return _turn_lock.locked()


def _check_cancelled() -> None:
    if _cancelled.is_set():
        raise _Cancelled


def run_turn(user_text: str) -> str:
    """Run one request: build memory context, run the tool loop, remember it.
    Returns "" if the turn was cancelled (see cancel())."""
    with _turn_lock:
        _cancelled.clear()
        try:
            return _run_turn(user_text)
        except _Cancelled:
            return ""


def _run_turn(user_text: str) -> str:
    reset_untrusted()
    screen.take_notes()                 # nothing left over from an earlier turn

    notes = Memory.history.screen_notes()
    if notes and screen.is_recall_question(user_text):
        try:
            mark_untrusted()            # the notes are screen text: outside content
            reply = screen.answer_from_notes(user_text, notes)
            Memory.history.add_turn(user_text, reply)
            return reply
        except Exception:
            pass

    quick = quick_reply(user_text)
    if quick:
        Memory.history.add_turn(user_text, quick, screen.take_notes())
        return quick

    try:
        profile, memories = Memory.context_for(user_text)
    except Exception:
        profile, memories = "", []

    # Memories and screen notes the model already got earlier in this conversation aren't sent again.
    earlier = Memory.history.messages(as_sent=True)
    seen = "\n".join(m["content"] for m in earlier)
    sent = with_context(user_text, now_line(), [m for m in memories if m not in seen],
                        [n for n in notes if n not in seen])
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": build_system_prompt(SANDBOX, profile),
        },
        *earlier,
        {
            "role": "user",
            "content": sent,
        },
    ]

    before = len(messages)
    reply = tidy_reply(_run_loop(messages, user_text))
    if not any(isinstance(m, dict) and m.get("role") == "tool" for m in messages[before:]):
        reply = drop_done(reply)
    _check_cancelled()
    Memory.history.add_turn(user_text, reply, screen.take_notes(), sent)
    return reply



def warm_up() -> None:
    """Load the model and let it read the fixed part of the prompt now, so the first answer doesn't wait for it."""
    try:
        profile, _ = Memory.context_for("hello")
    except Exception:
        profile = ""
    Llm.chat(Config.MODEL, [{"role": "system", "content": build_system_prompt(SANDBOX, profile)},
                            {"role": "user", "content": "hello"}], TOOLS, options={"num_predict": 1})


# Less random than the model's own defaults (temperature 1, presence penalty 1.5), which made it say "done"
# without calling the tool.
CHAT_OPTIONS = {"temperature": 0.4, "presence_penalty": 0.0}
CHARS_PER_TOKEN = 3.3        # on the safe side: measured 3.6 for the instructions and tools
REPLY_TOKENS = 1000          # kept free for the answer


def _size(message) -> int:
    content = message.get("content") if isinstance(message, dict) else message.content
    return len(content or "")


def fit(messages: list) -> None:
    """Keep the request inside the model's context. Ollama would otherwise cut the START off, which is where
    the instructions and tools are. Old conversation goes first, then the longest tool results are shortened."""
    room = int((Config.MODEL_CONTEXT - REPLY_TOKENS) * CHARS_PER_TOKEN) - len(json.dumps(TOOLS))

    def role(m):
        return m.get("role") if isinstance(m, dict) else m.role

    def over() -> int:
        return sum(_size(m) for m in messages) - room

    while over() > 0 and len(messages) > 3 and role(messages[1]) == "user" and role(messages[2]) == "assistant" \
            and any(role(m) == "user" for m in messages[3:]):
        del messages[1:3]
    while over() > 0:
        tools = [m for m in messages if role(m) == "tool" and _size(m) > 600]
        if not tools:
            return
        longest = max(tools, key=_size)
        keep = max(500, _size(longest) - over() - 40)
        longest["content"] = longest["content"][:keep] + "\n...[cut: too long]"


def _run_loop(messages: list[dict[str, Any]], user_text: str = "") -> str:
    """Ollama's native tool-calling loop."""

    calls_used = 0
    web_called = False
    search_forced = False
    sched_called = False
    sched_nudged = False
    sched_error = ""            # why the last schedule change failed, while none has worked

    while calls_used < MAX_TOOL_CALLS:
        _check_cancelled()
        fit(messages)
        handler = getattr(_early, "handler", None)
        if handler is not None:
            response = Llm.chat_stream(Config.MODEL, messages, TOOLS,
                                       _EarlySentences(handler, user_text, sched_called or sched_nudged,
                                                       web_called),
                                       options=CHAT_OPTIONS)
        else:
            response = Llm.chat(Config.MODEL, messages, TOOLS, options=CHAT_OPTIONS)
        _check_cancelled()

        message = response.message
        calls = message.tool_calls or []

        if not calls:
            content = (message.content or "").strip()
            calls = _calls_from_content(content)

            if not calls:
                # The model announced a search but never called the tool, or said it can't look things up.
                # Run the search for it instead of ending the turn.
                if (
                    user_text
                    and not web_called
                    and not search_forced
                    and (_promises_search(content) or _denies_search(content))
                ):
                    search_forced = True
                    calls = [_make_call("web_search", {"query": user_text})]
                elif (
                    not sched_called
                    and not sched_nudged
                    and _claims_schedule_change(content, user_text)
                ):
                    # It claimed a schedule change without calling a tool. Make it
                    # actually do it (or admit nothing changed) instead of lying.
                    sched_nudged = True
                    messages.append(message)
                    messages.append({
                        "role": "user",
                        "content": (
                            "You said the schedule was changed, but "
                            + (f"the tool failed ({sched_error}), " if sched_error else "you did not call a tool, ")
                            + "so nothing changed. If I asked for a change, call add_event, "
                            "update_event, delete_event, delete_task, set_goal or set_day_off now with exact "
                            "values (title, date YYYY-MM-DD or 'today', start and end as HH:MM). "
                            "If something is missing, ask me one short question instead."
                        ),
                    })
                    continue
                elif sched_error and not sched_called and _claims_schedule_change(content, user_text):
                    return f"That didn't work, so nothing changed: {sched_error}"
                else:
                    return content or "Done."

        messages.append(message)

        for call in calls:
            _check_cancelled()          # stopped: no more tools run
            name = call.function.name
            arguments = call.function.arguments

            if name not in FUNCTIONS:
                result = f"Error: unknown tool '{name}'."

            else:
                try:
                    if not isinstance(arguments, dict):
                        arguments = json.loads(arguments)

                    if name == "web_search":
                        web_called = True
                        _announce(search_announcement(arguments.get("query", "")))

                    if name in ("add_event", "update_event"):   # "move the dentist to 5": the one already there
                        arguments = _split_times(arguments)
                        name, arguments, question = settle_move(name, arguments, user_text)
                        if question:
                            return question

                    if name in ("update_event", "delete_event"):        # one day of a repeating event, or every week?
                        arguments, question = settle_day(name, arguments, user_text)
                        if question:
                            return question

                    if name == "look_at_screen" and untrusted_now():
                        # Outside content (a web page, a file) must not be able to make Iris look at the screen.
                        result = ("Error: I only look at the screen when you ask me to, not because of something "
                                  "I read. Ask me again on its own.")
                    else:
                        result = FUNCTIONS[name](**arguments)

                except Exception as exc:
                    result = plain_error(name, exc)

                # Outside content (web pages, files, script output) must not be
                # able to write to memory without the user's approval.
                if name in UNTRUSTED_TOOLS:
                    mark_untrusted()

            # Tavily/web_search returns structured data (a list of dicts),
            # while Ollama expects tool message content to be a string.
            if not isinstance(result, str):
                result = json.dumps(result, indent=2)

            if name in _SCHEDULE_TOOLS:         # a change that failed gives no right to say "I've moved it"
                if result.startswith("Error"):
                    sched_error = result.removeprefix("Error: ")
                else:
                    sched_called = True

            print(f"[tool] {name}: {result}")

            messages.append(
                {
                    "role": "tool",
                    "tool_name": name,
                    "content": result,
                }
            )

            calls_used += 1

            if name == "update_event" and len(calls) == 1 and isinstance(arguments, dict):
                said = moved_reply(arguments, result, user_text)
                if said:
                    return said

            # IMPORTANT:
            # Once a write/delete operation succeeds, end this turn.
            # This prevents the small model from doing:
            # create -> list -> read -> edit -> delete -> recreate...
            #
            # run_python and web_search are not in this set because they
            # don't modify files and may reasonably be used during the
            # same turn.
            # A look at the screen ends the turn with its answer: what was on the screen is outside content,
            # so it never gets to steer more tool calls (files, scripts, links) in the same turn.
            if name == "look_at_screen":
                return result.removeprefix("Error: ").split(" Tell the user")[0]

            # Canvas text is outside content too, and the briefing is already the whole answer.
            if name in ("check_canvas", "weekly_briefing"):
                return result.removeprefix("Error: ")

            if name in {"create_file", "edit_file", "delete_file", "run_python"}:
                if result.startswith(
                    (
                        "Created ",
                        "Edited ",
                        "Deleted ",
                        "Deletion cancelled",
                        "Edit cancelled",
                        "Create cancelled",
                        "Run cancelled",
                    )
                ):
                    return _phrase(result)

            if calls_used >= MAX_TOOL_CALLS:
                return (
                    "I stopped because the tool-call safety limit "
                    "was reached."
                )

    return "I stopped because the tool-call safety limit was reached."


def check_ollama() -> bool:
    """Check that Ollama (or LM Studio) is running and the selected model is installed."""

    try:
        Llm.check_running()

    except Exception as exc:
        print(
            f"Error: {Llm.app_name()} is not running or is unreachable: "
            f"{exc}"
        )
        return False

    try:
        capabilities = Llm.capabilities(Config.MODEL)

    except Exception:
        print(
            f"Error: model '{Config.MODEL}' is not installed. "
            + ("Pick another model in the SETTINGS tab." if Llm.lm_studio() else
               f"Run: ollama pull {Config.MODEL}  (or pick another model in the SETTINGS tab)")
        )
        return False

    if capabilities and "tools" not in capabilities:
        print(
            f"Warning: '{Config.MODEL}' does not list tool support, so {Config.NAME} may "
            "not be able to use its tools with it."
        )

    if Memory.embeddings.embed("ping") is None:
        print(
            f"Note: embedding model '{Memory.embeddings.EMBED_MODEL}' is not "
            f"installed, so memory falls back to keyword search. "
            + ("Download it in LM Studio." if Llm.lm_studio() else f"Run: ollama pull {Memory.embeddings.EMBED_MODEL}")
        )

    return True


def save_session(wait: bool = False) -> None:
    """Summarize this conversation into long-term memory (background job)."""

    done = threading.Event()
    started = Memory.end_session(Config.MODEL, on_done=done.set)

    if started and wait:
        print("Saving what I learned...")
        done.wait(timeout=90)


def main() -> None:
    """Start the interactive terminal version."""

    Config.load_saved()
    SANDBOX.mkdir(parents=True, exist_ok=True)

    print(f"{Config.NAME} (terminal)")
    print(f"Model:   {Config.MODEL}")
    print(f"Sandbox: {SANDBOX}")
    print(
        "Type 'exit', 'quit', or 'bye' to close. Type 'voice' as your first "
        "message to stay in voice mode for the rest of this chat.\n"
    )

    if not check_ollama():
        return

    EXIT_WORDS = {"exit", "quit", "bye"}
    voice_mode = False

    while True:
        try:
            if voice_mode:
                user_text = listen()

                if not user_text:
                    print(f"{Config.NAME}: Didn't catch that, try again.")
                    continue

                print(f"You (voice): {user_text}")
            else:
                user_text = input("You: ").strip()

        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye.")
            break
        except RuntimeError as exc:
            # listen() raises this if the mic/service itself is unreachable.
            print(f"{Config.NAME} error: {exc}")
            continue

        if user_text.lower() == "voice" and not voice_mode:
            voice_mode = True
            print(
                "Voice mode on for the rest of this chat. "
                "Say 'exit', 'quit', or 'bye' to end.\n"
            )
            continue

        if user_text.lower() in EXIT_WORDS:
            print("Goodbye.")
            save_session(wait=True)
            break

        if not user_text:
            continue

        try:
            reply = run_turn(user_text)
            print(f"{Config.NAME}: {reply}")
            speak(reply)

        except Exception as exc:
            print(f"{Config.NAME} error: {exc}")


if __name__ == "__main__":
    main()