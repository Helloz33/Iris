"""Where everything lives. Code and personal data are kept apart, so an update (or a packaged app,
whose code folder is read-only) never touches your schedule, memories or logs.

    ROOT          the project folder (the code)
    SANDBOX       Test/ in the data folder: the only folder the assistant's file tools may use
    DATA_ROOT     where personal data lives: your own folder for apps, outside the code, so the installed
                  app (whose code folder is read-only) can write and an update never touches it:
                      macOS    ~/Library/Application Support/Iris
                      Windows  %APPDATA%\\Iris
                      Linux    ~/.local/share/Iris
                  Set IRIS_DATA_DIR to use another folder.
    MEMORY_DIR    long-term memory         (DATA_ROOT/memory_data)
    SCHEDULE_DIR  schedule, notes, timers  (DATA_ROOT/Schedule_data)
    LOG_DIR       the Log Book             (DATA_ROOT/logs)

    move_old_data()  moves data from where it used to live (the project folder, before V1.0) to DATA_ROOT,
                     once, at startup (Config.load_saved calls it)

Read these through the module (paths.SCHEDULE_DIR), not with "from paths import ...", so that
use_data_root() (used by the tests) is seen everywhere.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

DATA_ROOT: Path
SANDBOX: Path
MEMORY_DIR: Path
SCHEDULE_DIR: Path
LOG_DIR: Path


def use_data_root(folder) -> None:
    """Point every data folder at a new place (the tests use a temporary folder)."""
    global DATA_ROOT, SANDBOX, MEMORY_DIR, SCHEDULE_DIR, LOG_DIR
    DATA_ROOT = Path(folder).expanduser().resolve()
    SANDBOX = DATA_ROOT / "Test"
    MEMORY_DIR = DATA_ROOT / "memory_data"
    SCHEDULE_DIR = DATA_ROOT / "Schedule_data"
    LOG_DIR = DATA_ROOT / "logs"




def user_data_folder() -> Path:
    """This computer's usual place for an app's own data."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Iris"
    if sys.platform.startswith("win"):
        return Path(os.getenv("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "Iris"
    return Path(os.getenv("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "Iris"


# What used to live in the project folder (before V1.0). Keys are not here: .env stays where it is.
OLD_DATA = ("memory_data", "Schedule_data", "logs", "settings.json", ".window")


def move_old_data() -> list[str]:
    """Move data left in the project folder to DATA_ROOT. Only for the normal data folder (never in the tests or
    with IRIS_DATA_DIR), and never over something already there. -> the names that were moved."""
    if os.getenv("IRIS_DATA_DIR") or DATA_ROOT != user_data_folder().resolve() or DATA_ROOT == ROOT:
        return []
    moved = []
    for name in OLD_DATA:
        old, new = ROOT / name, DATA_ROOT / name
        if not old.exists() or new.exists():
            continue
        try:
            DATA_ROOT.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), str(new))
            moved.append(name)
        except OSError as exc:
            print(f"[data] could not move {name} to {DATA_ROOT}: {exc}")
    # The file sandbox: copied, not moved (the project's Test/ holds an example that belongs to the code).
    old_box = ROOT / "Test"
    if old_box.is_dir() and not SANDBOX.exists():
        try:
            shutil.copytree(old_box, SANDBOX)
            moved.append("Test (copied)")
        except OSError as exc:
            print(f"[data] could not copy Test to {SANDBOX}: {exc}")
    if moved:
        print(f"[data] moved {', '.join(moved)} to {DATA_ROOT}")
    return moved


use_data_root(os.getenv("IRIS_DATA_DIR") or user_data_folder())
