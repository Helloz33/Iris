"""The installed app (Iris.app): running your .py files without a separate Python, and which window opens.
Run:  python tests/test_packed.py"""
import os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import paths
paths.use_data_root(tempfile.mkdtemp())
from Tools import python_runner

# Which program runs a script.
assert python_runner._python_command() == [sys.executable, "-I"]
sys.frozen = True
assert python_runner._python_command() == [sys.executable, "--run-python"]
import Diagnostics
assert Diagnostics._mic_app() == "Iris"             # the app to allow in the Microphone list
del sys.frozen

# App.py --run-python really runs the file (arguments, output, exit code, errors) and doesn't start Iris.
box = Path(tempfile.mkdtemp())
(box / "ok.py").write_text("import sys\nif __name__ == '__main__':\n    print('hi', sys.argv[1:])\n    sys.exit(3)\n")
(box / "bad.py").write_text("print('before')\n1 / 0\n")
def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "App.py"), "--run-python", *map(str, args)],
                          capture_output=True, text=True, timeout=30, cwd=box)
r = run(box / "ok.py", "a", "b c")
assert r.returncode == 3 and r.stdout.strip() == "hi ['a', 'b c']", r
r = run(box / "bad.py")
assert r.returncode == 1 and "before" in r.stdout and "ZeroDivisionError" in r.stderr, r

# Its own window (so the Dock shows Iris's logo) is the default; IRIS_WINDOW and the flags still win.
os.environ["IRIS_WINDOW"] = ""
import App
assert App.window_mode([]) == "native" and App.window_mode(["--browser"]) == "browser"
os.environ["IRIS_WINDOW"] = "app"
assert App.window_mode([]) == "app"

# A native window that vanishes at once counts as not opened (main() then tries the Chrome window).
import types
clock = {"now": 100.0}
App.time = types.SimpleNamespace(monotonic=lambda: clock["now"])
def fake_webview(open_for):
    return types.SimpleNamespace(create_window=lambda *a, **k: None,
                                 start=lambda f: clock.update(now=clock["now"] + open_for))
sys.modules["webview"] = fake_webview(0.4)
assert App.open_native() is False
sys.modules["webview"] = fake_webview(60)
assert App.open_native() is True
print("PASS packed")
