"""V1.0: data lives in the user's own app-data folder (moved once from the project folder), and keys live in
Keychain / Credential Manager, not settings.json. Only temporary folders and an in-memory password store are
used: never the real Keychain, never the real project folder. Run:  python tests/test_data_move.py"""
import json, os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("IRIS_DATA_DIR", None)
import paths

# --- the normal data folder: outside the code -----------------------------------------------------
home = str(Path.home())
folder = str(paths.user_data_folder())
assert folder.startswith(home) and folder.endswith("Iris") and not folder.startswith(str(paths.ROOT))

# --- moving data from the old place (the project folder) ------------------------------------------
old_root, new_root = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()) / "Iris"
(old_root / "memory_data").mkdir()
(old_root / "memory_data" / "memories.jsonl").write_text('{"text": "likes physics"}\n')
(old_root / "Schedule_data").mkdir()
(old_root / "Schedule_data" / "schedule.json").write_text("{}")
(old_root / "settings.json").write_text(json.dumps({"name": "Echo"}))
(old_root / "Test").mkdir()                                    # the file sandbox: copied (the example stays)
(old_root / "Test" / "calculator.py").write_text("print(1 + 1)")
real_root, real_folder = paths.ROOT, paths.user_data_folder
paths.ROOT, paths.user_data_folder = old_root, lambda: new_root
paths.use_data_root(new_root)

assert sorted(paths.move_old_data()) == ["Schedule_data", "Test (copied)", "memory_data", "settings.json"]
assert (new_root / "memory_data" / "memories.jsonl").read_text() == '{"text": "likes physics"}\n'
assert not (old_root / "memory_data").exists() and (old_root / "Test" / "calculator.py").exists()
assert (new_root / "Test" / "calculator.py").read_text() == "print(1 + 1)" and paths.SANDBOX == new_root.resolve() / "Test"
assert paths.move_old_data() == []                             # only once

# Never over data that's already in the new folder.
(old_root / "logs").mkdir()
(old_root / "settings.json").write_text(json.dumps({"name": "Old"}))
assert paths.move_old_data() == ["logs"]
assert json.loads((new_root / "settings.json").read_text()) == {"name": "Echo"}   # kept, not replaced

# Not with IRIS_DATA_DIR, and not when the data folder is somewhere else (like the tests' folders).
(old_root / "memory_data").mkdir()
os.environ["IRIS_DATA_DIR"] = str(new_root)
assert paths.move_old_data() == []
del os.environ["IRIS_DATA_DIR"]
paths.use_data_root(tempfile.mkdtemp())
assert paths.move_old_data() == []
paths.ROOT, paths.user_data_folder = real_root, real_folder

# --- keys: in the password store, never in settings.json ------------------------------------------
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
import Secrets, Settings
Settings.reset_cache()
assert Secrets.available() and Secrets._store() is Secrets._test_store       # tests: never the real Keychain

TOKEN = "1234~abcdefghijklmnopqrstuvwxyzABCDEF"
assert Settings.save({"canvas_token": TOKEN, "name": "Nova"})[0]
stored = json.loads((root / "settings.json").read_text())
assert stored == {"name": "Nova"}, stored                                     # the token is not in the file
assert Secrets.get("canvas_token") == TOKEN and Settings.current()["canvas_token"] == TOKEN
view = Settings.view(with_options=False)
assert view["canvas"] == {"token_saved": True, "ends": "CDEF"} and TOKEN not in json.dumps(view)
assert Settings.save({"canvas_token": ""})[0] and Secrets.get("canvas_token") == ""

# An older settings.json with keys in it: moved to the store the first time it's read.
(root / "settings.json").write_text(json.dumps({"tavily_key": "tvly-oldkey12345", "voice": "Daniel"}))
Settings.reset_cache()
assert Settings.current()["tavily_key"] == "tvly-oldkey12345"
assert json.loads((root / "settings.json").read_text()) == {"voice": "Daniel"}
assert Secrets.get("tavily_key") == "tvly-oldkey12345"
assert os.environ.get("TAVILY_API_KEY") == "tvly-oldkey12345"                # web search uses it

# No password store on this computer: keys stay in settings.json as before, nothing breaks.
real_store = Secrets._store
Secrets._store = lambda: None
Settings.reset_cache()
assert not Secrets.available()
assert Settings.save({"canvas_token": TOKEN})[0]
assert json.loads((root / "settings.json").read_text())["canvas_token"] == TOKEN
assert Settings.current()["canvas_token"] == TOKEN and Settings.view(with_options=False)["keys_in"] == "settings.json"
Secrets._store = real_store
Settings.reset_cache()
assert Settings.current()["canvas_token"] == TOKEN          # the store is back: the file's key is moved into it
assert "canvas_token" not in json.loads((root / "settings.json").read_text())
assert Secrets.get("canvas_token") == TOKEN
os.environ.pop("TAVILY_API_KEY", None)

print("PASS data move and keys")
