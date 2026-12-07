"""The Windows side of the platform layer, run on any computer with PowerShell replaced by a fake:
the voice list, the installed-apps list (Start menu), opening an app by its Start menu id, and the screen capture
and picture shrinking commands. Run:  python tests/test_windows.py"""
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
from Tools import system, opener

system.IS_WIN, system.IS_MAC = True, False
ran = []

START_APPS = ("Spotify\tSpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify\n"
              "Google Chrome\tChrome\n"
              "Uninstall Steam\tC:\\Program Files (x86)\\Steam\\uninstall.exe\n"
              "Discord\tcom.squirrel.Discord.Discord\n")
VOICES = "Microsoft David Desktop\nMicrosoft Zira Desktop\n"


def fake_ps(cmd, **kw):
    script = cmd[-1]
    ran.append((script, kw.get("env") or {}))
    out = START_APPS if "Get-StartApps" in script else VOICES if "GetInstalledVoices" in script else ""
    if "CopyFromScreen" in script or "DrawImage" in script:
        Path(kw["env"]["IRIS_OUT"]).write_bytes(b"PNG")
    return SimpleNamespace(returncode=0, stdout=out)


class FakePopen:
    def __init__(self, cmd, env=None, **kw):
        fake_ps(cmd, env=env)
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def communicate(self, timeout=None):
        return "", ""


system.subprocess.run = fake_ps
system.subprocess.Popen = FakePopen

# Voices: the installed ones; the preferred one if it's there, else the next preference.
assert system.installed_voices() == ["Microsoft David Desktop", "Microsoft Zira Desktop"]
assert system.pick_voice(["Microsoft Hazel Desktop", "Microsoft Zira Desktop"]) == "Microsoft Zira Desktop"
assert system.pick_voice(["Microsoft Hazel Desktop"]) == ""                    # none installed: Windows' default

# Apps: from the Start menu, without uninstallers.
assert system.installed_apps(refresh=True) == ["Discord", "Google Chrome", "Spotify"]
assert opener.find_app("spotify") == "Spotify" and opener.find_app("chrome") == "Google Chrome"
assert opener.find_app("steam") == ""                                         # only its uninstaller is listed

# Opening: by its Start menu id (works for Store apps), never by building a command out of the name.
ran.clear()
assert system.open_app("Spotify")
script, env = ran[-1]
assert "shell:AppsFolder" in script and env["IRIS_APP_ID"] == "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"
assert "Spotify" not in script                                                # the id only travels in env
assert not system.open_app("Spotify; Remove-Item C:\\")                       # odd characters: refused

# Screen and picture shrinking: PowerShell's drawing classes, file names only in env.
out = Path(tempfile.mkdtemp()) / "screen.png"
assert system.can_capture_screen() and system.capture_screen(str(out)) and out.read_bytes() == b"PNG"
script, env = ran[-1]
assert "CopyFromScreen" in script and "SetProcessDPIAware" in script and env["IRIS_OUT"] == str(out)
small = out.with_name("small.png")
assert system.shrink_image(str(out), 1280, str(small)) and small.exists()
assert ran[-1][1]["IRIS_SIDE"] == "1280"

print("PASS windows")
