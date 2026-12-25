# PyInstaller recipe for the Mac app. Run it through build_mac.sh.
# Personal data and keys are never packed: only the code, ui/index.html and the icon.
import re
import sysconfig
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
IRIS_VERSION = re.search(r'^VERSION = "(.+?)"', (ROOT / "Config.py").read_text(), re.M).group(1)
VERSION = IRIS_VERSION.split("-")[0]          # macOS wants plain numbers here; Updates.py reads IrisVersion

datas, binaries, hidden = [(str(ROOT / "ui" / "index.html"), "ui"),
                           (str(ROOT / "assets" / "update_public_key.txt"), "assets")], [], []
for package in ("faster_whisper", "keyring", "pyttsx3", "webview"):   # they load parts of themselves by name
    d, b, h = collect_all(package)
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
hidden += collect_submodules("uvicorn")

a = Analysis([str(ROOT / "App.py")], pathex=[str(ROOT)], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "freezegun", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Iris", console=False)
folder = COLLECT(exe, a.binaries, a.datas, name="Iris")
app = BUNDLE(folder, name="Iris.app", icon=str(ROOT / "assets" / "Iris.icns"), bundle_identifier="com.helloz33.iris",
             version=VERSION, info_plist={
                 "IrisVersion": IRIS_VERSION,
                 "NSMicrophoneUsageDescription": "Iris listens when you talk to her.",
                 "NSAppleEventsUsageDescription": "Iris opens apps and shows notifications when you ask.",
                 "NSHighResolutionCapable": True,
                 # An older macOS then says the app needs a newer version, instead of crashing.
                 "LSMinimumSystemVersion": str(sysconfig.get_config_var("MACOSX_DEPLOYMENT_TARGET")),
             })
