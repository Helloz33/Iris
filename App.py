"""Launch the assistant as a desktop app.   Run:  python App.py

Which window it opens in (IRIS_WINDOW in .env, or a flag):
  native   (default)  its own window, through pywebview
  app      --app      a Chrome / Edge / Brave "app window": its own window without tabs or address bar.
                      Use this when the native window does not appear (after the macOS 27.2.1 update
                      pywebview's window flashed and vanished).
  browser  --browser  a normal tab in your default browser
In every mode, closing the window (or SHUT DOWN) ends the app.

The installed app (Iris.app) has no Python program inside it, so when Iris runs one of your .py files it starts
itself with --run-python FILE ... (see run_script and Tools/python_runner.py).
"""
from __future__ import annotations

import sys


def run_script(argv: list[str]) -> None:
    """Run one .py file the way "python file.py args" would, and nothing else of Iris."""
    import runpy
    sys.argv = argv
    runpy.run_path(argv[0], run_name="__main__")


if __name__ == "__main__":
    # In the installed app, Python's own helper processes start Iris's program again. This lets them do their job
    # and stop here, instead of opening a second Iris. (Does nothing when run from the source.)
    import multiprocessing
    multiprocessing.freeze_support()

if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--run-python":
    run_script(sys.argv[2:])          # before Iris's own (slow) imports
    sys.exit(0)

import os
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser

import uvicorn

import Agent
import Config
import Server as server
import paths

URL = f"http://127.0.0.1:{server.PORT}"
FULLSCREEN = False   # set True for a wallpaper-style full-screen window
WINDOW_MODES = ("native", "app", "browser")
VANISHED_SECONDS = 3   # a native window that closes sooner than this never really opened

# Chromium browsers that can open an app window, in order of preference
_MAC_BROWSERS = ["Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"]
_WIN_BROWSERS = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                 r"BraveSoftware\Brave-Browser\Application\brave.exe"]


def wait_until_up(timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(URL, timeout=1)
            return True
        except Exception:
            time.sleep(0.2)
    return False


def bring_to_front() -> None:
    """Called once the window exists; makes the app the active one, so it
    still appears when it was started in the background (wake word)."""
    try:
        from AppKit import NSApplication
        from PyObjCTools import AppHelper

        AppHelper.callAfter(
            lambda: NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        )
    except Exception:
        pass


def window_mode(argv: list[str] | None = None) -> str:
    """--native / --app / --browser on the command line win; otherwise IRIS_WINDOW from .env."""
    for arg in (sys.argv[1:] if argv is None else argv):
        if arg.lstrip("-") in WINDOW_MODES:
            return arg.lstrip("-")
    mode = (os.getenv("IRIS_WINDOW") or "native").strip().lower()
    return mode if mode in WINDOW_MODES else "native"


def find_app_browser() -> str:
    """The program file of an installed Chromium browser, or "" if there is none."""
    if sys.platform == "darwin":
        for name in _MAC_BROWSERS:
            for root in ("/Applications", os.path.expanduser("~/Applications")):
                exe = os.path.join(root, f"{name}.app", "Contents", "MacOS", name)
                if os.path.exists(exe):
                    return exe
        return ""
    if sys.platform.startswith("win"):
        for base in filter(None, (os.getenv("PROGRAMFILES"), os.getenv("PROGRAMFILES(X86)"), os.getenv("LOCALAPPDATA"))):
            for rel in _WIN_BROWSERS:
                exe = os.path.join(base, rel)
                if os.path.exists(exe):
                    return exe
        return ""
    found = (shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"))
    return next((p for p in found if p), "")


def app_window_command(exe: str) -> list[str]:
    """Open URL as an app window in its own browser profile. Its own profile means its own
    process, so we can tell when its window is closed, and it never touches your normal tabs."""
    profile = paths.DATA_ROOT / ".window"
    cmd = [exe, f"--app={URL}", f"--user-data-dir={profile}", "--window-size=1440,900",
           "--no-first-run", "--no-default-browser-check",
           # Lean: this window only ever shows Iris's own page, so it needs no extensions, sync, translate,
           # background downloads or crash uploads. (One --disable-features flag: a second would replace it.)
           "--disable-extensions", "--disable-sync", "--disable-default-apps", "--disable-background-networking",
           "--disable-component-update", "--disable-component-extensions-with-background-pages",
           "--disable-breakpad", "--no-pings", "--metrics-recording-only",
           "--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication,"
           "InterestFeedContentSuggestions,CalculateNativeWinOcclusion"]
    if FULLSCREEN:
        cmd.append("--start-fullscreen")
    return cmd


def open_native() -> bool:
    """pywebview's own window (with Iris's icon in the Dock). Blocks until it is closed. False if pywebview fails
    to start, or its window vanishes at once (it did on macOS 27.2.1 with older libraries)."""
    started = time.monotonic()
    try:
        import webview  # pip install pywebview

        webview.create_window(
            Config.NAME, URL, width=1440, height=900,
            fullscreen=FULLSCREEN, background_color="#05070b",
        )
        webview.start(bring_to_front)   # blocks until the window is closed
        if time.monotonic() - started < VANISHED_SECONDS:
            print("The native window closed right away.")
            return False
        return True
    except Exception as exc:
        print(f"Native window unavailable ({exc}).")
        return False


def open_app_window() -> bool:
    """A Chrome/Edge/Brave app window. Blocks until it is closed. False if there is no such browser."""
    exe = find_app_browser()
    if not exe:
        print("No Chrome, Edge or Brave found for an app window.")
        return False
    try:
        proc = subprocess.Popen(app_window_command(exe), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        print(f"The app window could not open ({exc}).")
        return False
    print(f"Opened in an app window ({os.path.basename(exe)}). Close it, or press SHUT DOWN, to quit.")
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
    return True


def open_browser_tab() -> None:
    webbrowser.open(URL)
    print("Opened in your browser. Press Ctrl+C here (or SHUT DOWN in the page) to quit.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def main() -> None:
    Agent.SANDBOX.mkdir(parents=True, exist_ok=True)

    try:
        urllib.request.urlopen(URL, timeout=1)
        print(f"{Config.NAME} is already running ({URL}). Close the other window, or the Terminal tab "
              "running it (Ctrl+C), then start it again.")
        return
    except Exception:
        pass                             # nothing on the port yet: good

    if not Agent.check_ollama():
        # Still open the window: the first-start setup and SETTINGS > Diagnostics show how to fix it.
        print("Starting anyway: the window shows how to fix this (setup, or SETTINGS > Diagnostics).")

    config = uvicorn.Config(server.app, host="127.0.0.1", port=server.PORT, log_level="warning")
    threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()

    if not wait_until_up():
        print(f"Error: the server did not start. Is port {server.PORT} already in use?")
        return
    print(f"{Config.NAME} UI running at {URL}")

    mode = window_mode()
    opened = (mode == "native" and open_native()) or (mode in ("native", "app") and open_app_window())
    if not opened:
        open_browser_tab()

    server.session.stop()


if __name__ == "__main__":
    main()
