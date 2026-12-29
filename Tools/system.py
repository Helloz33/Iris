"""Everything that differs between macOS, Windows and Linux lives here, in one place.

The rest of the app calls these functions and never checks the operating system itself:

    speak(text, voice, on_start)   say it out loud (interruptible: on_start gets the process)
    notify(text)                   a silent desktop notification
    open_app(name) / open_url(url) open an app, or a web address in the normal browser
    app_running(script)            is "App.py" running right now?

    installed_apps() / installed_voices()   what can be opened / spoken with
    capture_screen(path) / shrink_image()   screen awareness and Canvas agenda pictures

macOS is the tested path. Windows: speaking, notifications and opening apps were tested on a real PC
(2026-12-06); the Start-menu app list, voice list, screen capture and picture shrinking were added 2026-12-07
and are covered by tests/test_windows.py (fake PowerShell) until they're tried on the PC. Linux is untested.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")
NAME = "macOS" if IS_MAC else "Windows" if IS_WIN else "Linux"

_PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)       # hide the PowerShell console on Windows


def _run(cmd: list[str], env: dict | None = None, wait: bool = True, timeout: int = 60):
    """Start a command. Returns the process (finished if wait=True) or None if it cannot start."""
    full_env = dict(os.environ, **(env or {}))
    try:
        proc = subprocess.Popen(cmd, env=full_env, creationflags=_NO_WINDOW if IS_WIN else 0,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        return None
    if wait:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
    return proc


# --- speaking ---------------------------------------------------------------------------
def _speech_command(text: str, voice: str) -> tuple[list[str], dict] | None:
    if IS_MAC:
        return (["say", "-v", voice, text] if voice else ["say", text]), {}
    if IS_WIN:
        script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "if ($env:IRIS_VOICE) { try { $s.SelectVoice($env:IRIS_VOICE) } catch {} }; "
                  "$s.Speak($env:IRIS_TEXT)")
        return _PS + [script], {"IRIS_TEXT": text, "IRIS_VOICE": voice or ""}
    for tool in ("espeak-ng", "espeak", "spd-say"):
        if _which(tool):
            return [tool, text], {}
    return None


def _which(tool: str) -> bool:
    from shutil import which
    return which(tool) is not None


def speak(text: str, voice: str = "", on_start=None) -> bool:
    """Speak and wait until it is done. on_start(process) is called as soon as speech begins, so the
    caller can interrupt it with process.terminate(). Returns False if this system cannot speak this
    way (the caller then falls back to pyttsx3)."""
    text = (text or "").strip()
    if not text:
        return True
    built = _speech_command(text, voice)
    if built is None:
        return False
    cmd, env = built
    proc = _run(cmd, env, wait=False)
    if proc is None:
        return False
    if on_start:
        on_start(proc)
    proc.wait()
    if IS_MAC and voice and proc.returncode and proc.returncode > 0:
        # That voice is not installed on this Mac: say it with the system default.
        retry = _run(["say", text], wait=False)
        if retry is not None:
            if on_start:
                on_start(retry)
            retry.wait()
    return True


# --- notifications -----------------------------------------------------------------------
def notify(text: str, title: str = "Iris") -> None:
    """A silent notification in the corner of the screen. Never raises."""
    try:
        if IS_MAC:
            script = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv)\nend run'
            _run(["osascript", "-e", script, text, title], timeout=10)
        elif IS_WIN:
            script = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
                      "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
                      "$n.Visible = $true; $n.ShowBalloonTip(6000, $env:IRIS_TITLE, $env:IRIS_TEXT, 'Info'); "
                      "Start-Sleep -Seconds 7; $n.Dispose()")
            _run(_PS + [script], {"IRIS_TEXT": text, "IRIS_TITLE": title}, wait=False)
        elif _which("notify-send"):
            _run(["notify-send", title, text], timeout=10)
    except Exception:
        pass


# --- opening apps and links --------------------------------------------------------------
def _ps_lines(script: str, env: dict | None = None, timeout: int = 20) -> list[str]:
    """Run a PowerShell script (Windows) and return its non-empty output lines ([] if it fails)."""
    try:
        out = subprocess.run(_PS + [script], capture_output=True, text=True, timeout=timeout,
                             env=dict(os.environ, **(env or {})), creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    return [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]


_APP_FOLDERS = ["/Applications", "/Applications/Utilities", "/System/Applications",
                "/System/Applications/Utilities", "/System/Library/CoreServices/Applications", "~/Applications"]
_apps: list[str] | None = None


_win_app_ids: dict[str, str] = {}      # Windows: app name -> its Start menu id (opens desktop and Store apps alike)


def installed_apps(refresh: bool = False) -> list[str]:
    """Names of the installed apps (macOS: the Applications folders; Windows: the Start menu; [] on Linux)."""
    global _apps
    if IS_WIN:
        if _apps is None or refresh:
            _win_app_ids.clear()
            for line in _ps_lines("Get-StartApps | ForEach-Object { $_.Name + \"`t\" + $_.AppID }", timeout=30):
                name, _, app_id = line.partition("\t")
                if name and app_id and not re.search(r"\b(uninstall|readme|help|documentation)\b", name, re.I):
                    _win_app_ids.setdefault(name.strip(), app_id.strip())
            _apps = sorted(_win_app_ids)
        return _apps
    if not IS_MAC:
        return []
    if _apps is None or refresh:
        names = set()
        for folder in _APP_FOLDERS:
            try:
                for entry in os.scandir(os.path.expanduser(folder)):
                    if entry.name.endswith(".app"):
                        names.add(entry.name[:-4])
            except OSError:
                continue
        _apps = sorted(names) + (["Finder"] if "Finder" not in names else [])
    return _apps


def open_app(name: str) -> bool:
    """Open (or switch to) an app by its name. The name is never a path and never an option."""
    name = (name or "").strip()
    if not name or name.startswith("-") or any(ch in name for ch in "/\\:\"'`$;|&<>"):
        return False
    if IS_MAC:
        proc = _run(["open", "-a", name], timeout=15)
    elif IS_WIN:
        if _apps is None:
            installed_apps()
        app_id = _win_app_ids.get(name)
        if app_id:       # the Start menu's own way to open it (works for Store apps like Spotify too)
            proc = _run(_PS + ["Start-Process -FilePath ('shell:AppsFolder\\' + $env:IRIS_APP_ID)"],
                        {"IRIS_APP_ID": app_id}, timeout=15)
        else:
            proc = _run(_PS + ["Start-Process -FilePath $env:IRIS_APP"], {"IRIS_APP": name}, timeout=15)
    else:
        from shutil import which
        exe = which(name) or which(name.lower().replace(" ", "-"))
        proc = _run([exe], wait=False) if exe else None
        return proc is not None
    return proc is not None and proc.returncode == 0


def open_url(url: str) -> bool:
    """Show a web address in the user's normal browser. Only http(s) addresses are opened."""
    if not str(url).lower().startswith(("http://", "https://")):
        return False
    try:
        import webbrowser
        return bool(webbrowser.open(url))
    except Exception:
        return False


def open_file(path) -> bool:
    """Show a file Iris made in the program this computer uses for it."""
    try:
        if IS_WIN:
            os.startfile(str(path))
            return True
        proc = _run(["open" if IS_MAC else "xdg-open", str(path)])
        return proc is not None and proc.returncode == 0
    except Exception:
        return False


# --- is the app running? -----------------------------------------------------------------
def app_running(script: str = "App.py") -> bool:
    try:
        if IS_WIN:
            query = ("(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + script.replace("'", "") +
                     "*' -and $_.ProcessId -ne $PID }).Count")
            out = subprocess.run(_PS + [query], capture_output=True, text=True, timeout=15,
                                 creationflags=_NO_WINDOW).stdout.strip()
            return out.isdigit() and int(out) > 0
        return subprocess.run(["pgrep", "-f", script], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return False

# --- choosing a voice ----------------------------------------------------------------------
def installed_voices() -> list[str]:
    """Names of the installed voices ([] on Linux or if it cannot tell)."""
    if IS_WIN:
        return _ps_lines("Add-Type -AssemblyName System.Speech; "
                         "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | "
                         "Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name }")
    if not IS_MAC:
        return []
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names = []
    for line in out.splitlines():
        # "Serena (Premium)    en_GB    # Hello! My name is Serena." -> "Serena (Premium)"
        name = line.split("#")[0].rsplit(None, 1)[0].strip() if "#" in line else ""
        if name:
            names.append(name)
    return names


def pick_voice(preferences: list[str]) -> str:
    """The first preferred voice that is installed. "" means: use the system's default voice.
    If the voices can't be listed on Windows, the first preference is returned (an unknown name falls back to
    the default voice)."""
    voices = installed_voices()
    if IS_WIN and not voices:
        return preferences[0] if preferences else ""
    have = {v.lower(): v for v in voices}
    for wanted in preferences:
        if wanted.lower() in have:
            return have[wanted.lower()]
    return ""


# --- pictures: the screen, and making big pictures smaller ---------------------------------------
_WIN_CAPTURE = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace Iris -Name Dpi -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
[void][Iris.Dpi]::SetProcessDPIAware()
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
$bmp.Save($env:IRIS_OUT, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
"""

_WIN_SHRINK = r"""
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile($env:IRIS_IN)
$side = [int]$env:IRIS_SIDE
$scale = [Math]::Min(1.0, $side / [Math]::Max($img.Width, $img.Height))
$w = [int]($img.Width * $scale); $h = [int]($img.Height * $scale)
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($img, 0, 0, $w, $h)
$bmp.Save($env:IRIS_OUT, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose(); $img.Dispose()
"""


def can_capture_screen() -> bool:
    return IS_MAC or IS_WIN


def capture_screen(out_path: str) -> bool:
    """Save a PNG of the main screen to out_path. False if it couldn't."""
    if IS_MAC:
        cmd, env = ["screencapture", "-x", "-m", "-t", "png", out_path], {}
    elif IS_WIN:
        cmd, env = _PS + [_WIN_CAPTURE], {"IRIS_OUT": out_path}
    else:
        return False
    proc = _run(cmd, env, timeout=20)
    return bool(proc and proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0)


def shrink_image(in_path: str, side: int, out_path: str) -> bool:
    """Save a PNG copy of a picture at most `side` px on its longest side. False if this system can't."""
    if IS_MAC:
        cmd, env = ["sips", "-s", "format", "png", "-Z", str(side), in_path, "--out", out_path], {}
    elif IS_WIN:
        cmd, env = _PS + [_WIN_SHRINK], {"IRIS_IN": in_path, "IRIS_SIDE": str(side), "IRIS_OUT": out_path}
    else:
        return False
    proc = _run(cmd, env, timeout=20)
    return bool(proc and proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0)
