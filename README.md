# Iris V1.1 (formerly Jarvis)

A local, voice-first assistant built around Ollama, with a holographic control-center UI, a personality, long-term memory, a clock, a schedule you can talk to (with spoken reminders and a Reminders tab for "don't forget" notes), a "Iris wake up" wake word, tasks with deadlines that plan themselves, filesystem tools, a controlled Python runner, Tavily web search, and a permanent log book.

## Project layout

```
Iris/                      <- the folder can keep its old name; the assistant is now called Iris
├── App.py                   <- main entry point: starts the server and opens the window
├── Server.py                <- local backend: bridges the UI to the agent over a WebSocket
├── Wake.py                  <- tiny always-on script: listens for "Iris wake up", delivers reminders while the app is closed
├── Agent.py                 <- the tool-calling loop and memory context (also runs in the terminal)
├── ToolSchemas.py           <- the tools the model may call and the function behind each
├── QuickPaths.py            <- common requests handled directly by rules, before the model
├── Config.py                <- the default settings: name, how you are addressed, voices, model
├── Settings.py              <- what you change in the SETTINGS tab (saved in settings.json) and quiet mode
├── Setup.py                 <- the first-start setup: model suggestion for this computer, model download
├── Secrets.py               <- keys in Keychain / Credential Manager
├── Personality.py           <- the persona, example lines and system prompt
├── Strings.py               <- lines Iris says that do not come from the model (reminders, timers)
├── paths.py                 <- where code and personal data live (kept apart)
├── Diagnostics.py           <- SETTINGS > RUN DIAGNOSTICS: checks Ollama, model, microphone, voice, data
├── Llm.py                   <- the one place that calls the model (thinking switched off for speed)
├── LmStudio.py              <- LM Studio instead of Ollama
├── Projects.py              <- projects: study guides made in the background from an approved plan
├── requirements.txt         <- the Python packages the app needs
├── requirements-dev.txt     <- extra packages for the tests
├── .env                     <- your TAVILY_API_KEY (never committed)
├── .env.example             <- the template you copy to .env
├── settings.json            <- your settings from the SETTINGS tab (created when you first save; never committed)
├── Memory/
│   ├── __init__.py          <- memory facade: remember, recall, forget, context, end_session
│   ├── store.py             <- reads/writes memory_data/ (profile + memories)
│   ├── embeddings.py        <- Ollama embeddings + plain numpy cosine search
│   ├── history.py           <- this conversation (the model's last 10 turns + the full session, saved to disk)
│   └── summarizer.py        <- end-of-session summary
├── Schedule/                <- the schedule engine (was Tools/schedule.py, notes.py, timers.py)
│   ├── __init__.py          <- front door: everything other files import from here
│   ├── timeparse.py         <- times, dates, weekdays
│   ├── store.py             <- load / save schedule.json
│   ├── rules.py             <- busy, free, conflicts
│   ├── events.py            <- add, change, delete, place, clear a day
│   ├── planner.py           <- goals, plan_week, homework, days off
│   ├── tasks.py             <- tasks with deadlines: planning, priority, warnings before losing time
│   ├── daily.py             <- sleep and dinner times
│   ├── alerts.py            <- which reminders are due
│   ├── view.py              <- the SCHEDULE tab's data
│   ├── edit.py              <- changes made by clicking in the SCHEDULE tab
│   ├── notes.py             <- the REMINDERS tab
│   ├── timers.py            <- countdown timers
│   ├── parsers.py           <- plain speech -> tool arguments (no model needed)
│   └── permission.py        <- the Yes/No popup hook
├── Tools/
│   ├── __init__.py
│   ├── schedule_tools.py    <- the schedule functions the model calls (thin layer over Schedule/)
│   ├── filesystem.py        <- sandbox + list/read/create/edit/delete + permission hooks
│   ├── memory_tools.py      <- remember / recall / forget
│   ├── clock.py             <- current date/time, and times in other time zones
│   ├── reminders.py         <- the background thread that announces reminders
│   ├── system.py            <- everything that differs per operating system (voice, notifications, app check)
│   ├── opener.py            <- open an app or a website, saved link nicknames
│   ├── screen.py            <- screen awareness: answers questions about what is on your screen
│   ├── canvas.py            <- Canvas (school site), read-only: new work, agenda pages, announcements
│   ├── calendar_link.py     <- copies events from a Google Calendar private link (read-only)
│   ├── briefing.py          <- the weekly briefing, built from your tasks, schedule and Canvas
│   ├── python_runner.py
│   ├── weather.py           <- live weather from Open-Meteo (no key needed)
│   ├── web_search.py        <- Tavily search, with one quiet retry on a connection hiccup
│   ├── speech_to_text.py
│   └── text_to_speech.py
├── tests/                   <- automated tests (python tests/run_all.py); they never touch your data
├── ui/
│   └── index.html           <- the whole UI in one file (works offline)
└── Test/                    <- an example file; the sandbox itself is Test/ in your data folder
```

**Where your data lives** (not in the code folder, so an update never touches it):

| | Folder |
|---|---|
| macOS | `~/Library/Application Support/Iris` |
| Windows | `%APPDATA%\Iris` |
| Linux | `~/.local/share/Iris` |

Inside it: `Test/` (the only folder Iris's file tools may touch), `memory_data/` (your memory), `Schedule_data/` (schedule, notes, timers, Canvas inbox), `projects/` (projects and their progress), `logs/` (the Log
Book), `settings.json` (the SETTINGS tab) and `.window/` (the app window's browser profile). Before V1.0 these lived in
the project folder; the first start of the new version moves them over by itself. Keys (the web search key and the
Canvas token) are kept in **Keychain** (macOS) or **Credential Manager** (Windows), not in a file.

Run it from inside the project folder so the packages import correctly.

## What Iris can do

Everything from V0.5 (memory, personality, clock, search), plus:

- **A SETTINGS tab.** Change things without editing code:
  - **General:** her name (the wake phrase follows it), how she addresses you ("sir", your name, or nothing), your home town for the weather, and whether she starts listening when the window opens.
  - **Voice:** any voice installed on your computer, with a PREVIEW button, and **Hearing**: on this computer (Whisper, the default) or Google, plus the hearing model size.
  - **Quiet mode:** the switch and your quiet hours (see below).
  - **Screen:** the screen awareness switch (see below). Off until you turn it on.
  - **Connections:** your school's Canvas address and an access token, with a TEST button (see below).
  - **Model & keys:** pick from the models installed in Ollama (only ones that can use tools are offered), paste your Tavily key for web search, and choose when the model's memory is freed (see below).
  - **Diagnostics:** the RUN DIAGNOSTICS button.
  Changes apply at once. They are saved in `settings.json` in your data folder; anything you never changed keeps following `Config.py` and `.env`.
- **Quiet mode.** For class, the library or a sleeping house. Press QUIET under the eye (or say or type "quiet mode on"), or set quiet hours in SETTINGS, like Monday to Friday 07:30 to 14:30. While quiet: the microphone stays off and you type instead, replies appear as text only, and reminders and timers arrive as silent notifications. Quiet hours can cross midnight (22:00 to 07:00). The eye turns violet and says QUIET.
- **Screen awareness.** Turn it on in SETTINGS > Screen, then ask "what's on my screen?", "what does this error say?" or "what am I looking at?". Iris takes one picture of your main screen only when you ask, shows it to the model on your computer, and throws it away: it is never saved or uploaded. While the switch is on, a gold SCREEN badge sits under the eye and pulses while she looks. Answers take about 15 to 20 seconds. She says "I can't tell" rather than guess at tiny text. She also jots down a few short notes of the important things she saw (dates, deadlines, numbers, names, errors, never passwords or codes), so follow-ups like "when was that quiz again?" or "what was due Monday on that page?" are answered in a few seconds without a new picture. The notes stay only in the current conversation: they are never written to disk, never put in long-term memory, and are gone when the conversation ends. macOS asks for Screen Recording permission the first time (see Troubleshooting).
- **Canvas.** Connect your school's Canvas in SETTINGS > Connections (the address, like yourschool.instructure.com, and a token from Canvas: Account > Settings > New Access Token). Say "check Canvas" (Iris also checks once each morning while she's open) and she looks for upcoming assignments, quizzes and discussions you haven't turned in, each class's current agenda (found in the course's pages or Modules, or on its home page when the teacher posts work there), tests and due dates on your teachers' Canvas calendars, and last week's announcements. Agendas made as pictures are read by the vision model on your computer. For each new item she asks yes or no before adding it as a task ("Act II quiz (English 10 Honors), due Tue Dec 1"), with a starting estimate you can change. Something you said no to isn't asked again. Work due today is left out (too late to plan time for it); work due tomorrow is planned for today. Missing (past-due) work is left out. You can also paste a page link: "read this agenda https://...". Iris only reads Canvas; she can't change or submit anything.
- **Projects (study guides).** "Make a study guide on the French Revolution", or type the topic in the PROJECTS tab, where you can also paste your class notes. Iris first makes a plan of 3 to 5 parts that you can change; nothing starts before you press START (or say "start the project"). Then she works in the background, one step at a time: search the web (trusted sites like Britannica, OpenStax and Khan Academy first), write a part with source numbers, check it against those sources, then key terms and practice questions from every part. A part that fails the check twice waits for you: try again, keep it, or leave it out. Talking to her goes first; she stops writing and does that step again afterwards, so her answers can take a few seconds longer meanwhile. "How's my project going?", "pause the project", "open my study guide". Closing the app is fine: she goes on next time. The guide is a web page you can print, plus a text version, in `Test/projects/`. It takes 5 to 10 minutes on a 16 GB Mac. Without a web search key it's written from the model's own knowledge, and says so.
- **Google Calendar (copying).** In Google Calendar on the web: Settings > your calendar > Integrate calendar > "Secret address in iCal format". Paste it in SETTINGS > Calendar. Iris shows one list of what's coming; tick what you want and press COPY. She looks once each morning (or say "check my Google Calendar") and offers only what is new, changed or cancelled. She never changes your Google Calendar, and changes you make in Iris don't go back. All-day events are left out, and an event that overlaps something in Iris (dinner, for example) can't be copied until you move one of them.
- **Sleep and dinner times.** Nothing is ever planned on them. Change them in SETTINGS > Sleep & Dinner.
- **A weekly briefing.** "What's my week look like?" or "weekly briefing": what's due, tests and quizzes, your busiest day, anything getting urgent, and Canvas items waiting for a yes or no. Every date and number comes from your data, not from the model. It also lists what's planned for your weekly goals ("Physics self-study 2 hours (Monday and Thursday)"). On Sunday evening, if she's open, Iris first plans the week (your goals go into free time, like "plan my week"), then gives the briefing by herself (as text in quiet mode), including anything that didn't fit.
- **Hearing on your computer (local Whisper).** What you say is turned into text on your own computer by Whisper (faster-whisper), not sent to Google. It's told to expect words like "Iris" and "Canvas", and writes times the way the schedule understands ("6:10 PM"). The model (base.en, about 145 MB; tiny.en and small.en are in SETTINGS > Voice) downloads once, the first time the app starts with internet; until then, and whenever it can't load, Google hears that phrase instead. Diagnostics has a Hearing line.
- **Free the model's memory when idle.** The model uses about 6 GB while it is loaded. SETTINGS > Model & keys sets how long it stays loaded after the last answer (1 minute to 1 hour, or never), and "Free it now" unloads it at once. The next answer after that takes a few seconds longer while it loads.
- **A hologram eye.** The centre of the window is the iris of an eye with rings orbiting it. It shows what Iris is doing: cyan on standby, green listening, violet thinking, gold speaking, red when she is waiting for your yes or no. Around it: today's schedule, open tasks, running timers, and CPU and memory use.
- **Live weather.** "What's the temperature in Baden, PA right now?", "is it going to rain tomorrow?". The answer comes from a weather service (Open-Meteo, free, no key) in about a second, not from a web search. Set `HOME_PLACE = "Baden, PA"` in `Config.py` and "what's the weather?" works without naming the town. Fahrenheit in the US, Celsius elsewhere.
- **Type instead of speaking.** The box under the eye sends what you type as if you had said it.
- **Open apps and websites.** "Open Spotify", "launch VS Code", "open youtube.com". Give a website a nickname once, by typing `save https://canvas.myschool.edu as school portal`, and from then on "open my school portal" works by voice. Nicknames are kept in `Schedule_data/links.json`. Opening a website only shows it in your browser; Iris does not read the page.
- **Diagnostics.** SETTINGS > RUN DIAGNOSTICS checks that this computer is set up: Ollama, the model (and how fast it answers), memory search, the microphone, the voice, the internet, the web search key, your data files and disk space. Each line is green, amber or red with what to do about it, and COPY REPORT gives you text for a bug report. `python Diagnostics.py` runs the same checks in the Terminal.
- **Tasks with deadlines.** "I have a history essay due Friday, it'll take about 4 hours" or "I have a big chem test on Monday" (Iris asks how much time it needs). The work is split into sessions across your free time before the due date, shown in violet on the SCHEDULE tab with a TASKS list underneath (due date, priority, progress, time left and planned). See "Tasks with deadlines" below.
- **A wake word.** Run `Wake.py` and say "Iris wake up". It opens the app, which greets you and goes straight to listening, with a sphere that expands into the dashboard.
- **A schedule you can talk to.** Add, rename, move and delete events by voice ("add a physics session from 3 to 4 PM", "rename the 6 to 7 session to calculus"). The SCHEDULE tab shows the week (Sunday to Saturday) as a calendar with the hours down the left side.
- **Mandatory commitments are protected.** Classes, club and similar fixed events (and protected time such as sleep and dinner) can't be double-booked, and changing a fixed event asks permission first.
- **Goals and a week planner.** "Plan my week" fits goals (study, test prep) into free time. Homework has priority and starts a set time after your last commitment: "I have 3 hours of homework on Thursday" re-plans the week, moving other flexible events to another day by itself.
- **Days off.** "No school Thursday": school, club and gym are skipped that day.
- **A Reminders tab.** "Remind me to bring my charger tomorrow", "remind me at 7 PM to call dad", "don't let me forget the permission slip". Tick notes off by clicking or by voice ("cross off the charger"); "what do I need to remember?" reads them out. A note with a time is announced then, like any reminder (and respects quiet hours).
- **Reminders.** 15 minutes before an event, spoken and as a macOS notification, with quiet hours that hold spoken reminders back. They also work with the window closed (see below).

Earlier versions:

- **A personality.** Dry, quick-witted, a little sarcastic, and it drops the jokes when reporting errors. Edit `Personality.py` to tune it.
- **A clock.** The current date and time is in every prompt, so "what time is it?" just works. For other places Iris uses the `get_time` tool ("what time is it in Tokyo?"). It can also build schedules with real times and dates and save them to a file.
- **Spoken search status.** Iris says "One moment, sir. Searching for ..." before a web search. If the model says it is searching but forgets to call the tool, Iris runs the search for it, once per turn.
- **Short-term memory.** The last 10 turns, so follow-ups work.
- **Long-term memory in three layers:**
  1. **Profile** (`memory_data/profile.md`): core facts, in every prompt. Editable by hand. Capped at 500 words.
  2. **Memories** (`memory_data/memories.jsonl`): facts saved with "remember". While there are 12 or fewer, all go into every prompt. After that, the 4 closest matches by meaning.
  3. **Session summaries:** however a conversation ends (bye, STOP, standby, closing the app, even a crash), Iris saves a short summary of it.
- **Memory tools:** `remember`, `recall`, `forget`. Forgetting asks permission first. You can also read and delete memories in the MEMORY tab.

## Requirements

- A Mac (tested on an M4 MacBook Air, 16 GB), or a Windows PC (**beta**, see [Windows](#windows-beta))
- **Python 3.13** (recommended). 3.14 works on a Mac, but not on Windows; 3.15 doesn't work yet on either, because some libraries aren't ready for it
- [Ollama](https://ollama.com) with these models:
  - `ollama pull qwen3.5:9b` (chat model)
  - `ollama pull nomic-embed-text` (memory search)
  - Run `ollama show qwen3.5:9b` and check that "tools" is listed under Capabilities. If not, use `qwen3:8b` and set `IRIS_MODEL=qwen3:8b` in `.env` (the old `JARVIS_MODEL` still works).
- A free [Tavily](https://tavily.com) API key for web search
- On a Mac, portaudio for the microphone: `brew install portaudio` (Windows doesn't need it)
- For the wake word: `faster-whisper` (installed by `requirements.txt`; the tiny speech model downloads once on first run)
- Internet for setup, web search and weather. Hearing works on your computer (Whisper); Google is only the backup, or if you choose it in SETTINGS
- A working microphone and speakers (on Windows, a USB or wired mic: Bluetooth headset mics may only give static or silence)

Python packages (all in `requirements.txt`): ollama, tavily-python, python-dotenv, SpeechRecognition, pyaudio, pyttsx3, fastapi, uvicorn[standard], pywebview, numpy, psutil, faster-whisper. (`psutil` is optional: without it the CPU and memory bars stay hidden.)

## Install the Mac app

Needs a Mac with an **Apple chip** and **macOS 27 or newer**. On an older macOS, or to change the code, use "Setup (from scratch)" below.

1. Install [Ollama](https://ollama.com/download) and open it once.
2. Download `Iris-mac.dmg` from the [latest release](https://github.com/Helloz33/Iris/releases/latest), open it and drag **Iris** onto **Applications**.
3. Open Iris. macOS blocks her the first time, because she isn't signed with a paid Apple developer account: go to System Settings > Privacy & Security, scroll down and click **Open Anyway**. Only do this for a copy you got from this page.
4. Follow the short setup. It suggests a model for your Mac and downloads it (several GB). Allow the microphone when macOS asks.

Later versions: SETTINGS > Updates > UPDATE NOW.

## Using LM Studio instead of Ollama

1. In [LM Studio](https://lmstudio.ai) (0.4 or newer), download a model that can use tools; one that can also see pictures is best (needed for screen awareness and Canvas agenda pictures).
2. For smarter memory search, also download `nomic-embed-text-v1.5` there. Without it, memories are matched by keywords.
3. In LM Studio's Developer tab, start the server.
4. In Iris: SETTINGS > Model & Keys > **Runs with** > LM Studio, pick the model, SAVE.

Iris loads the model herself with enough room for her instructions, and it leaves memory after the idle time you set. If LM Studio had the same model open with less room, Iris loads it again. How well she picks the right tool depends on the model. Another port: set `IRIS_LMSTUDIO_URL=http://localhost:PORT` (only this computer is allowed). LM Studio's "require API token" switch must be off.

## Setup (from scratch)

1. Get the code:
   ```bash
   git clone https://github.com/Helloz33/Iris.git ~/Jarvis
   cd ~/Jarvis
   ```
2. Install Ollama, start it (the app, or `ollama serve`), then pull the models:
   ```bash
   ollama pull qwen3.5:9b
   ollama pull nomic-embed-text
   ```
3. Install the microphone library **before** the next step, or pyaudio won't build:
   ```bash
   brew install portaudio
   ```
4. Install the Python packages:
   ```bash
   python -m pip install -r requirements.txt
   ```
5. Create your `.env` from the template. The Tavily key is optional: without it everything works except web search.
   ```bash
   cp .env.example .env
   open -e .env
   ```
   Optional lines: `IRIS_MODEL=qwen3:8b` and `JARVIS_EMBED_MODEL=nomic-embed-text`
6. Make sure `.gitignore` contains these lines (memory holds personal facts, never upload it):
   ```
   .env
   logs/
   memory_data/
   Schedule_data/
   models/
   settings.json
   ```
7. The first run, macOS asks for microphone permission. Allow it (System Settings > Privacy & Security > Microphone) for your terminal or VS Code.

## Windows (beta)

Talking, timers, notifications and opening apps worked on a Windows 11 PC, but Windows is tested less than the Mac, and there is no installer for it yet.

1. Install [Python 3.13](https://www.python.org/downloads/), [Git](https://git-scm.com/download/win) and [Ollama](https://ollama.com).
2. In PowerShell, start in your own folder (a protected folder gives "Permission denied"):
   ```powershell
   cd $HOME
   git clone https://github.com/Helloz33/Iris.git
   cd Iris
   py -V:3.13 -m pip install -r requirements.txt
   ollama pull qwen3.5:9b
   ollama pull nomic-embed-text
   py -V:3.13 App.py
   ```
3. If no window appears: `py -V:3.13 App.py --app`.

**Iris doesn't hear you?** Record yourself in Windows' Sound settings first (System > Sound > your microphone > Start test). If that is silent or static, the problem is the microphone or its Bluetooth connection, not Iris.

## Run Iris

From inside `~/Jarvis/`:

```bash
python App.py
```

If the native window can't start on your Python version, Iris opens the same page in your browser (http://127.0.0.1:8765). Terminal mode still works: `python Agent.py`.

Optional shortcut: add this to `~/.zshrc`, run `source ~/.zshrc`, then type `jarvis` from anywhere:

```bash
jarvis() { cd ~/Jarvis && python App.py; }
```

## Wake word and reminders (optional)

`Wake.py` is a tiny script that listens for "Iris wake up" with a small local speech model, then opens the app. While the app is closed it also delivers schedule reminders (a notification and a spoken line). A few close mishearings ("Irish wake up") count too.

Try it first: `python Wake.py`, then say "Iris wake up". macOS asks for microphone access the first time.

To keep it running in the background, create `~/Library/LaunchAgents/com.jarvis.wake.plist` (replace both paths with your own, using full absolute paths) and load it:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.jarvis.wake</string>
  <key>ProgramArguments</key><array>
    <string>/Users/YOU/.pyenv/versions/3.14.8/bin/python</string>
    <string>/Users/YOU/Jarvis/Wake.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
</dict></plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.jarvis.wake.plist
```

**Updating from V0.8:** the script was renamed from `Wake_Jarvis.py` to `Wake.py`. Change that line in your plist, then reload it:

```bash
launchctl unload ~/Library/LaunchAgents/com.jarvis.wake.plist
launchctl load ~/Library/LaunchAgents/com.jarvis.wake.plist
```

## Your schedule

Your schedule is one file, `Schedule_data/schedule.json`, created on first run and never committed. Edit it by hand or just tell Iris. Handy things to say:

- "What's my schedule for today?" / "How is my schedule looking?"
- "Add an hour of physics at 4 PM." / "Set a study session from 6 to 7 PM."
- "Rename the 6 to 7 PM session to calculus."
- "Set my homework to 90 minutes." / "I have 3 hours of homework on Thursday."
- "No school on Friday." / "Plan my week."

### Tasks with deadlines

- **Add:** "I have a history essay due Friday, it'll take about 4 hours", "chem lab report due next Monday, 3 hours, it's worth 30% of my grade", "I have a big chem test on Friday" (Iris asks how long; answer "about 3 hours").
- **Progress:** "I did 45 minutes of the essay", "I finished the history essay" / "the essay is done".
- **Ask:** "What's due this week?", "How much is left on the essay?"
- **Change:** "Make the essay high priority", or ask Iris to change the due date or estimate.

How it plans:

- The time left is split into sessions (30 to 90 minutes, normally 60) across free time before the due date, at most 3 hours of task work a day. "Due Friday" means finished before Friday; give a time ("due Friday at 9 AM") to allow work on the day itself.
- It aims to finish a day early. If that is impossible it uses the last day and says so; if even that is not enough it says how much is missing.
- **Priority** is the higher of what you said (high for "important", "big test", "worth 30%"...; low for "not important", "no rush") and how urgent the task has become: due within 2 days, or the work left is large compared with your free time, counts as high (due within 4 days, at least normal). Iris says once when urgency raises a task.
- A high-priority task that does not fit may move automatically planned goal sessions (e.g. physics self-study) to another time, never your own appointments, fixed events or homework.
- **Before anything takes time from a task** (deleting or moving a session, clearing a day, adding an event on top of a session) Iris checks the deadline. If it still fits, she just does it and says where the time went. If it would only fit by cramming, or not at all, she asks first. High-priority tasks always ask. Saying no never makes it permanent.
- A session that passes without you reporting progress counts as missed, and its time is planned again (checked every 10 minutes). Reported progress removes surplus sessions.
- Settings (optional) go under `settings.tasks` in `schedule.json`: `daily_cap_minutes` (180), `min_session_minutes` (30), `max_session_minutes` (90), `buffer_days` ({"high": 1, "normal": 1, "low": 0}), `urgent_days` (2), `soon_days` (4), `behind_ratio` (0.6).

Reminders come 15 minutes ahead. Events with `"remind": false` (e.g. school) never remind. Settings live under `settings.reminders` in the schedule file: `lead_minutes` and `quiet_until` (a time per weekday, e.g. `{"MO": "18:00"}`). Spoken reminders are held until quiet hours end; an event inside quiet hours gets a silent notification.

## Using Iris

- Click the eye to start listening. Say "bye" (or press STOP) to end. Or type in the box under the eye.
- Approve or deny any edit, delete, forget or permanent-memory popup with YES or NO. Esc counts as NO.
- Open the LOG BOOK to see everything Iris has done. Filter by FILES, RUN, WEB, MEMORY or VOICE.
- Open the MEMORY tab to read your profile and memories, and delete any (click the X twice).
- Something not working? SETTINGS > RUN DIAGNOSTICS.
- STOP (or tapping the eye) puts Iris in STANDBY; the conversation is saved to memory after 90 seconds there.

**First thing to do:** tell Iris about yourself, e.g. "Remember that I live in Baden, Pennsylvania." Then check the MEMORY tab. If something doesn't save, type facts into `memory_data/profile.md` by hand, one per line starting with `- `.

## Test it

1. "Remember that my favourite colour is teal." -> MEMORY entry in the Log Book
2. "What's my favourite colour?" -> answers teal
3. "What time is it?" -> answers from the clock, no search
4. "What time is it in Tokyo?" -> uses `get_time`
5. "Search the web for the Python asyncio docs." -> says it is searching, then answers
6. Say "bye", start again, ask "What did we do last time?" -> uses the saved summary
7. "Forget that my favourite colour is teal." -> popup with the memory text
8. "Create a file hello2.py that prints hi." -> should sound like Iris
9. Check the MEMORY tab: the colour memory is gone after step 7.

## Troubleshooting

Start with SETTINGS > RUN DIAGNOSTICS (or `python Diagnostics.py`): it finds most of the problems below and says how to fix them.

- **"There is no app or saved link called ...":** say the app's name as it appears in the Applications folder, or save the website first: `save https://example.com as <nickname>`.
- **"macOS hasn't given me permission to see the screen":** open System Settings > Privacy & Security > Screen & System Audio Recording and turn on the app Iris runs in (Terminal, iTerm or VS Code if you start it from there, or Python), then quit and restart Iris.
- **"... can't read images":** screen awareness needs a model with vision. `qwen3.5:9b` has it; SETTINGS > Model & keys marks the ones that do as "tools + vision".
- **"model not installed":** `ollama pull qwen3.5:9b`, or pick a model you have in SETTINGS > Model & keys.
- **The window flashes and disappears (or never shows), but she still talks:** pywebview broke after the macOS 27.2.1 update. Put `IRIS_WINDOW=app` in `.env` and Iris opens in a Chrome / Edge / Brave app window instead (its own window, no tabs or address bar). `python App.py --app` does the same once; `--browser` opens a normal tab. Updating pywebview (`pip install -U pywebview pyobjc`) may fix the native window later.
- **She won't listen when I tap the eye:** quiet mode is on (the eye is violet and says QUIET). Press QUIET, or check your quiet hours in SETTINGS.
- **A setting looks stuck:** delete `settings.json` in your data folder to go back to the defaults in `Config.py`.
- **ModuleNotFoundError: No module named 'Tools.schedule'** (or notes/timers): an old file is still importing them. Make sure you replaced every file from V0.8.1 and deleted `Tools/schedule.py`, `Tools/notes.py` and `Tools/timers.py`.
- **The voice is not the one you expected:** Iris uses the first voice in `Config.VOICES_MAC` that is installed. Download Serena (Premium) in System Settings > Accessibility > Spoken Content > System Voice > Manage Voices, or put a voice you have first in the list.
- **`ollama pull` says "blocked redirect to a different host":** your network is intercepting the download. Try a phone hotspot or another network.
- **"embedding model ... is not installed":** `ollama pull nomic-embed-text`. Until then memory uses keyword matching.
- **pyaudio or av fails to install:** on a Mac, run `brew install portaudio` first. On Windows, use Python 3.13, not a newer one.
- **ImportError from Tools or Memory:** save every file (unsaved VS Code tabs are empty on disk) and run from inside the Jarvis folder.
- **Iris ignores something it should know:** a 9B model sometimes does. Check the fact is in the MEMORY tab and say it again plainly.
- **Searches take 30+ seconds:** normal for a local 9B model reading results.

## How memory works

Every turn, `Agent.run_turn` builds the prompt from: persona + rules, the current date and time, your profile, your memories (all while there are 12 or fewer, otherwise the 4 closest matches), and the last 10 turns. Matching uses embeddings and plain numpy cosine similarity. No vector database is needed at this size. Without the embedding model, Iris falls back to keyword matching.

## Security model

Everything from V0.4 still applies: the `Test/` sandbox, approval for edits and deletes, 127.0.0.1-only server, WebSocket origin check.

New in V0.5:

- Forgetting a memory asks first. Saving to the permanent profile asks first.
- Outside content can't write memory silently. If a turn has read a web search, a file, or script output, `remember` asks your permission first. This blocks memory poisoning ("remember that...").
- Recalled memories are given to the model labelled as data, not instructions.
- Screen awareness (V0.9.1) is off by default, looks only when you ask, and never saves the picture. Text on your screen counts as outside content, like a web page: in that turn Iris can't save memories or open links from it without asking you. The model can't decide to look at the screen after reading outside content, and a screen answer ends the turn.
- After outside content (a web page, a file, script output or the screen), creating a file or running a script asks you first and shows what would be written or run (V0.9.1). In a turn that read nothing from outside, they work as before.
- Projects (V1.1): the model that writes a guide has no tools at all, so nothing in a web page or in your notes can make Iris do something. Files are only written to `Test/projects/<name>/`; text from the web is shown as plain text, never as code. A project has limits (12 searches, 60 minutes of work, then it asks you) and waits when the battery is under 20% or a Mac runs hot.
- The Google Calendar link works like a password: it's saved in Keychain / Credential Manager, never shown again in the app, and only used to read the calendar over https. Nothing is copied until you press COPY.
- Canvas (V0.9.2) is read-only: Iris only sends GET requests. The token is saved in Keychain / Credential Manager (never in a file, never shown again in the app) and is only ever sent to your Canvas address over https; a file download that redirects to a storage server, and pictures hosted on other sites, never get it. Everything read from Canvas is outside content: the model that reads a page has no tools, its answer is only a list of dated items that Python checks, and nothing becomes a task until you say yes.
- `memory_data/` is local only. Embeddings and summaries are made by your local Ollama.

## Tuning

- The SETTINGS tab covers the common ones. `Config.py` holds the defaults: NAME (Iris), USER_ADDRESS ("sir", or "" for none), VOICES_MAC / VOICES_WINDOWS (the first one installed is used), MODEL
- `Personality.py`: persona text and examples
- `Strings.py`: the fixed spoken lines (reminders, timers)
- `Memory/history.py`: MAX_TURNS (10), MAX_FULL_TURNS (120, kept for the summary)
- `Server.py`: STANDBY_SAVE_SECONDS (90), IDLE_SAVE_MINUTES (10)
- `Memory/__init__.py`: RECALL_K (4), RECALL_THRESHOLD (0.4), INCLUDE_ALL_BELOW (12)
- `Memory/store.py`: PROFILE_WORD_CAP (500), MAX_FACT_CHARS (300)
- `Agent.py`: MAX_TOOL_CALLS
- `QuickPaths.py`: PERSONA_ON_WRITES (set False for speed)
- `Server.py`: TASK_CHECK_MINUTES (10)
- `paths.py` / `IRIS_DATA_DIR` in `.env`: use another folder for your personal data
- `Llm.py`: THINK (True lets reasoning models think before answering)
- `Config.py`: MODEL_IDLE_MINUTES (5, the default for SETTINGS > Model & keys > Free the model's memory)
- `Tools/screen.py`: MAX_SIDE (1280 px; smaller is faster but reads less), MAX_ANSWER_TOKENS

### Using less memory (Ollama settings, Mac)

Two Ollama settings make the model use less memory with no change in answers you would notice. In Terminal:

```bash
launchctl setenv OLLAMA_FLASH_ATTENTION 1
```

```bash
launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0
```

Then quit Ollama (menu bar icon > Quit Ollama) and open it again. These reset when the Mac restarts, so run them again after a restart. `launchctl getenv OLLAMA_KV_CACHE_TYPE` shows whether one is set. `ollama ps` shows how much memory the model is using.

## What's new in V1.1

- **Projects** (`Projects.py`, the PROJECTS tab): study guides made in the background from a plan you approve.
- **Google Calendar copying** (`Tools/calendar_link.py`) and **sleep and dinner times** you can change (`Schedule/daily.py`).
- Plain answers no longer end with "Done, sir."
- New tests: `tests/test_projects.py`, `tests/test_calendar.py` (made-up model, web results and calendar: no network).
- V1.0.2 was never released by itself; its changes are part of V1.1:

- **LM Studio works too:** SETTINGS > Model & Keys > Runs with, or in the first-start setup. Ollama stays the default. See "Using LM Studio instead of Ollama".
- **Moving events is more reliable:** "move the dentist to Saturday at 2" changes the event that is there instead of adding a second one, keeps its length, and Iris reads the new day and time from your calendar. If a schedule change fails, she can't say it worked.

## What's new in V1.0.1

- **UPDATE works without an administrator account:** when a Mac account can't change the Applications folder, Iris swaps what's inside her own app instead. If the app belongs to someone else, she says where to put her own copy.

## What's new in V1.0

- **A Mac app:** `Iris.app` in a `.dmg`, with Python and all the libraries inside (Ollama and the models stay separate). Build it with `bash packaging/build_mac.sh`; it runs on the macOS version its Python was built for, or newer. It doesn't read `.env`: put keys in SETTINGS.
- **Past-due tasks clear themselves:** the day after its due date, a task leaves the TASKS panel and the lists. It isn't counted as done, and it stays in your schedule file: "move the essay to Friday" brings it back.
- **Change your schedule by clicking:** in the SCHEDULE tab, click an event, a school day or a task to change or delete it, click an empty spot to add an event there, or use + EVENT and + TASK. Tasks can be marked done (and reopened). The same rules hold as when you ask Iris: nothing lands on top of sleep, dinner or another event, and she tells you first when a change takes time away from a task. Sleep, dinner and goals can't be changed there.
- **One day of a repeating event:** practice cancelled, a half day, or you skip it once? Click that day and choose ONLY THAT DAY (skip it, change the time, move it) or EVERY WEEK. A skipped day stays visible, crossed out, so you can put it back. By voice: "skip robotics on Wednesday", "piano got cancelled" (the next one), "robotics is back on".
- **Locked library versions:** `requirements.txt` lists the exact versions that were tested together (made from `requirements.in`).
- **Quicker, more reliable answers:** the model now gets enough room for all of Iris's instructions (Ollama's default silently cut most of them off, so Iris sometimes said "done" without doing it), reads them once instead of for every reply, and Iris starts talking after the first sentence while the rest is still being written. The model gets ready in the background when Iris opens or starts listening.
- **An UPDATE button** (Mac app, SETTINGS > Updates): Iris asks GitHub for the newest version number at start and once a day (switch it off there; nothing about you is sent). UPDATE NOW downloads it, checks its signature, closes Iris, swaps the app and opens it again. Your data stays as it is, and if the new version doesn't start, the old one is put back. To publish one: see the top of `packaging/release.py`.
- **A logo** in the header, and Iris's own icon in the Dock (`assets/`): the installed app opens in its own window, not a Chrome one.

## What's new in V0.9.4

- **First-start setup**: a new computer opens a short setup in the window: what Iris calls you, her name, voice
  (with HEAR IT), home town, school days and hours, the model for this computer (suggested from its memory and
  graphics card, downloaded with a progress bar; tells you how to get Ollama if it's missing), and optional Canvas
  and web search keys. Every step can be skipped. It doesn't show for someone who already used Iris; SETTINGS >
  Setup > RUN SETUP AGAIN opens it any time. The app window now opens even when Ollama isn't running, so the setup
  and Diagnostics can say how to fix it.
- **SETTINGS > School**: school days and hours, the same "School" event the schedule and planner use. Everything the
  setup asks can be changed in SETTINGS.
- **Your data has its own folder** (see "Where your data lives"): moved from the project folder the first time this
  version starts. The file sandbox (`Test/`) is in it too (copied; the example in the project stays).
  `IRIS_DATA_DIR` still picks another folder.
- **Keys in Keychain / Credential Manager** (`Secrets.py`, through the `keyring` package): the web search key and
  the Canvas token. Keys in an older `settings.json` move there by themselves. Without a password store (or without
  `keyring` installed) they stay in `settings.json` as before. A `TAVILY_API_KEY` in `.env` still works; paste it in
  SETTINGS once to keep it in Keychain instead.
- New tests: `tests/test_data_move.py` (temporary folders and a pretend password store: never your real Keychain),
  `tests/test_setup.py` (when the setup shows, school times, model suggestions, a pretend model download).

## What's new in V0.9.3

- **Local hearing** (`Tools/speech_to_text.py`): your voice is turned into text on your computer with Whisper
  (faster-whisper, base.en by default: about half a second a phrase), told to expect "Iris", "Canvas" and school words.
  Times and numbers are cleaned up ("6.10 to 6.40pm" -> "6:10 to 6:40 pm", "twenty-five" -> 25). SETTINGS > Voice
  picks Hearing (this computer or Google) and the model size; the model downloads by itself the first time. If it
  can't load, that phrase goes to Google. Diagnostics has a Hearing line.
- **Schedule questions read the real schedule**: "how is my schedule looking today?", "what do I have tomorrow?",
  "what does my day look like on Friday?" are answered directly (for today: what's still to come), never by the model.
- **Windows parity**: opening apps from the Start menu (Store apps too), the Windows voice list in SETTINGS, screen
  awareness on Windows, and Canvas agenda pictures made smaller on Windows.
- New tests: `tests/test_hearing.py`, `tests/test_day.py`, `tests/test_windows.py` (a fake PowerShell). The V0.8
  behaviour check still gives the same 472 results.

## What's new in V0.9.2

- **Canvas connection** (`Tools/canvas.py`): SETTINGS > Connections, "check Canvas", a morning check, agenda pages read
  as text or pictures, announcements, yes/no before each task. Read-only, token kept to your Canvas site.
- **Weekly briefing** (`Tools/briefing.py`): "what's my week look like?", and on Sunday evening by itself, after planning the week's goals (Physics self-study, Test prep...) into free time.
- New tests: `tests/test_canvas.py` (a fake Canvas: no network, no real token). The V0.8 behaviour check still gives
  the same 472 results.

## What's new in V0.9.1

- **Screen awareness** (`Tools/screen.py`): a SETTINGS > Screen switch, off by default. "What's on my screen?" and similar questions go straight to the vision model (about 15 to 20 seconds); other wordings can use the new `look_at_screen` tool. One picture of the main screen, shrunk to 1280 px, thinking off, short answers, "I can't tell" when unsure, never saved. Screen text marks the turn as outside content. Short notes of what she saw (dates, numbers, names) stay in the current conversation only, so follow-up questions about an earlier screen are answered from them, never saved. A gold SCREEN badge shows while it is on and pulses while Iris looks; each look is in the Log Book.
- **Free the model's memory** after 1, 5, 15, 30 or 60 minutes idle, or never (SETTINGS > Model & keys; sent to Ollama as `keep_alive` with every answer), plus a "Free it now" button.
- **Leaner app window:** the Chrome / Edge / Brave app window starts without extensions, sync, translate, background downloads or crash uploads.
- **Page icon and name:** the window and tab now show "Iris" with an eye icon. The Dock icon is still Chrome's until V1.0.
- README: steps for `OLLAMA_FLASH_ATTENTION` and `OLLAMA_KV_CACHE_TYPE` (Tuning > Using less memory).
- **Safer after outside content:** once a turn has read a web page, a file, script output or the screen, creating a file or running a script asks you first (the popup shows the file or script), and saying no ends the turn.
- **"When's my quiz?"** is answered straight from your tasks and schedule ("Bio quiz is due Fri Dec 4."), never by searching the web. If there's nothing like it, Iris says so and offers to add it.
- **Stopping a turn really stops it:** if you tap the eye (or type something new) while Iris is still thinking, that turn stops at its next step, runs no more tools and isn't remembered. Before, it kept running in the background next to the new question, its answer got lost and both were slow.
- New tests: `tests/test_screen.py`, `tests/test_permissions.py`, `tests/test_turns.py`. The V0.8 behaviour check still gives the same 472 results.

## What's new in V0.9

- **SETTINGS tab** (General, Voice, Quiet mode, Model & keys, Diagnostics). `Settings.py` stores only what you changed in `settings.json` and applies it at once: the persona, greetings, wake phrase, voice, model and web search key all read the current value when they need it. Wake.py notices a change too (no restart needed for a new wake phrase). Every value is checked before it is saved; a damaged `settings.json` falls back to the defaults.
- **Quiet mode**: the QUIET button, "quiet mode on/off" by voice or typed, and quiet hours per weekday. While quiet, nothing is spoken (replies, greetings, "searching..." lines, reminders, timers) and the microphone stays off; reminders and timers become silent notifications, also from Wake.py while the app is closed. Quiet starting while she is listening ends the listening.
- The DIAGNOSTICS button moved into SETTINGS; QUIET took its place under the eye.
- The web search key can be pasted in SETTINGS instead of editing `.env` (it is never shown back, and never written to the Log Book).
- `settings.json` is in `.gitignore` (it can hold your key).
- **Window modes** (`IRIS_WINDOW` in `.env` or `--app` / `--browser`): an app window in Chrome/Edge/Brave when pywebview's window doesn't appear. Closing it quits the app, like the native window.
- **Hearing fix:** an empty answer from Google's speech service is retried once and then becomes a plain message; it no longer crashes the listening loop.
- New test: `tests/test_settings.py`. The V0.8 behaviour check still gives the same 472 results.

## What's new in V0.8.2

- **New look:** the hologram eye replaces the ring orb and follows the app's real state. Cut-corner panels everywhere. The Control Center now shows TODAY, TASKS, TIMERS (live countdown) and CPU/MEM bars. The eye's movement inside a state is animated; it does not follow the microphone's volume yet.
- **A typed box** under the eye (it replaces the hidden `#dev` box).
- **Open apps and websites**, with saved link nicknames (`Tools/opener.py`). Handled directly, without the model, when the thing is an installed app, a saved link or a web address. Only `http(s)` addresses are opened, an app name can never be a path, and an address that came out of web/file/script content is only opened after you say yes.
- **Diagnostics** (`Diagnostics.py` and the DIAGNOSTICS button). This checks the setup on your computer; the tests in `tests/` check the code and are run before a release.
- **Live weather** (`Tools/weather.py`, tool `get_weather`): weather questions used to go to web search, which returned web pages about the town and a very slow, rambling answer. They are now answered directly from Open-Meteo.
- **Replies lose stray markdown** (`**bold**`, `###`, bullets, emoji) before they are shown and spoken.
- **`.env.example`** is now really in the project (the setup steps always referred to it).
- New package: `psutil` (optional). New tests: `tests/test_opener.py`, `tests/test_diagnostics.py`, `tests/test_weather.py`.
- Windows and Linux: opening apps is written but untested there, like the rest of the platform layer.

## What's new in V0.8.1

- **Renamed to Iris**, with a female voice (Serena, falling back to Kate or Samantha, then the system voice). The name lives in one place, `Config.py`: the persona, the window, notifications, the Log Book and the wake phrase ("Iris wake up") all follow it.
- **Tasks with deadlines**, with priority (what you say plus urgency as the due date comes closer), automatic planning before the due date, warnings before anything takes time from a task, progress and missed-session re-planning. See "Tasks with deadlines" above.
- **Restructure (no behaviour change):** the 1,400-line `Tools/schedule.py` became the `Schedule/` package (with notes and timers moved in), `Agent.py` was split into `Agent.py`, `ToolSchemas.py` and `QuickPaths.py`, and `paths.py` keeps code and personal data apart (groundwork for the V1.0 app). A test replays 472 V0.8 results and checks they are unchanged.
- **Plain-language tool errors:** a failed web search is retried once quietly (connection hiccups such as the earlier SSL error), then explained in plain words ("could not reach the search service"), and the model is told not to keep retrying.
- **"Sir" is one setting** (`Config.USER_ADDRESS`): reminders, notes and timers no longer have it written into them. A Settings switch for it comes in V1.0.
- **Wake.py** (was `Wake_Jarvis.py`) now really delivers reminders while the app is closed, as the README always said.
- **Tests** in `tests/` (`python tests/run_all.py`), and `requirements-dev.txt` for the packages they need. They are in `tests/`, not `Test/`, because `Test/` is the sandbox the assistant's file tools can read and write.

## What's new in V0.8

- **Memory is saved however a conversation ends (bug fix).** Before, the end-of-session summary only happened when you said "bye", so STOP, closing the window or a crash lost it. Now:
  - the conversation is written to `memory_data/session_current.json` after every turn;
  - it is summarized when you say bye, after 90 seconds in STANDBY (STOP, tapping the core, SHUT DOWN, or after a typed message), after 10 minutes of listening with nothing said, and when you close the app;
  - a conversation the app never got to save (force quit, crash, power cut) is summarized the next time Jarvis starts;
  - if the summary fails (for example Ollama is not running), the conversation is kept and tried again later;
  - the summary now covers the whole conversation, not just the last 10 turns.
- **Timers:** "set a 25 minute timer", "set a pasta timer for 10 minutes", "how much time is left?", "cancel the pasta timer", "cancel all timers". When one ends Jarvis says so and shows a notification (even in quiet hours). Timers survive a restart, and one that ended while the app was closed is reported when it opens.

## What's new in V0.7

- **Platform layer (`Tools/system.py`):** the macOS-only code (the `say` voice, notifications, the "is the app running?" check) now lives in one file. Windows and Linux versions are written, but they have **not been tested on a real machine yet**, so treat them as experimental. macOS behaves exactly as before.
- Nothing else changes for you. This release is groundwork for the later installer and a possible cloud/phone version.

## What's new in V0.6.2

- **REMINDERS tab and voice notes:** "remind me to ...", "don't let me forget ...", "cross off ...", "what do I need to remember?". Timed notes are announced when due (quiet hours respected). Notes live in `Schedule_data/notes.json`.
- **Place it for me:** "add 2 hours of test prep, one for math and one for chem, place it how you see fit" or "add a 1-hour session after my club called physics prep". Jarvis picks free times (`place_event`).
- **Clear a day:** "remove the homework and physics stuff and test prep on Monday and Tuesday" or "remove everything on Monday". Those goals stay off those days when the week is re-planned (`clear_day`).
- **Days off by voice, and a declined popup is no longer final:** "mark today and tomorrow as days off" works directly, and saying "do it" after pressing Deny asks again. Undoing one day of a range keeps the rest.
- Fix: the SCHEDULE tab icon was missing; the tab row now wraps on narrow windows.

## What's new in V0.6

- Wake word ("Jarvis wake up") with an always-on script, and a sphere wake-up animation
- Jarvis greets you and goes straight to listening
- Schedule system: events, protected time, conflict checks with free-time suggestions, goals, homework priority, days off, a week planner
- SCHEDULE tab: a Sunday-to-Saturday calendar with hours down the left side, live updates
- Spoken and silent reminders with quiet hours (`Tools/reminders.py`)
- Plain "add / rename / homework" requests are handled directly (more reliable than leaving it to the model), and Jarvis no longer claims it changed the schedule unless it did
- Fix: the Log Book is no longer hidden under the wake-up overlay

## What's new in V0.5

- Long-term memory (profile, retrievable memories, session summaries) and remember/recall/forget tools
- Short-term conversation history
- A personality in its own file, with a British macOS voice
- A clock: date/time in every prompt, plus `get_time` for other time zones
- Spoken "searching..." status, and an automatic fallback if the model forgets to call `web_search`
- Model upgraded from qwen2.5-coder:7b to qwen3.5:9b (configurable)
- The UI is now a single self-contained `index.html`
- MEMORY category in the Log Book, a Memory Bank tab, and a "wants to forget" popup
- Generalised permission code (`ask_permission`) so any tool can ask first

## Known limitations

- Check the model tag and tool support with `ollama show`.
- The first reply after a model switch is slow while Ollama loads it.
- With little data, the keyword fallback can miss paraphrases; install `nomic-embed-text`.
- Sleep, dinner and goals can't be changed by clicking in the SCHEDULE tab: edit `schedule.json`, or ask Iris for goals.
- The Mac app needs macOS 27 or newer and an Apple chip.
- The direct paths (reminders, timers, tasks...) understand English only; other phrasings go to the model.
- Task estimates are only as good as your guesses: report progress so the plan stays honest.
- Speech recognition (Google) sometimes mishears times; say "from 6:10 to 6:40 PM" in one go.
- The CALL button is still a placeholder.
- Screen awareness sees only the main screen, works on a Mac or a Windows PC (not Linux yet), and can misread small icons or text.
- Canvas agendas are read by a small model: it can misread a date. Check the date in each yes/no popup. Pages without "agenda" in their title aren't found automatically (paste the link instead). Grades aren't read. On a school network that checks https traffic, agenda pictures only download with the `truststore` package installed (it's in requirements.txt).
- Windows is a beta without an installer, and Linux is untested; macOS is the supported platform.

## Development notes

Check `git status` before every commit: `.env`, `logs/`, `memory_data/`, `Schedule_data/` and `models/` must not appear.

```bash
python tests/run_all.py
git add -A
git commit -m "V0.8.1: Schedule package, rename to Iris, tasks with deadlines"
git push
git tag -a v0.8.1 -m "Iris V0.8.1 - restructure, rename, tasks with deadlines"
git push origin v0.8.1
```

**Current version:** V0.8.1, Schedule package, rename to Iris, tasks with deadlines