"""The first-start setup: when it shows, school times (setup + SETTINGS > School), the model suggestion for a
computer, downloading a model (Ollama replaced), and the file sandbox living in the data folder.
Temporary data folder, no network, no real Ollama. Run:  python tests/test_setup.py"""
import json, sys, tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
import Settings, Setup
from Schedule import school

# --- when the setup shows --------------------------------------------------------------------------
Settings.reset_cache()
assert Settings.needs_setup()                                         # brand new: no settings yet
assert Settings.save({"setup_done": True})[0] and not Settings.needs_setup()
(root / "settings.json").unlink()
Settings.reset_cache()
(root / "settings.json").write_text(json.dumps({"home_place": "Baden, PA"}))   # someone who used Iris before
Settings.reset_cache()
assert not Settings.needs_setup()
assert "needs_setup" in Settings.view(with_options=False)

# --- school times: saved in the schedule, through the same SAVE as other settings -------------------
assert school.school_times() is None
ok, error, _ = Settings.save({"school": {"days": ["mo", "TU", "we", "TH", "FR"], "start": "7:30", "end": "14:15"}})
assert ok, error
assert school.school_times() == {"days": ["MO", "TU", "WE", "TH", "FR"], "start": "07:30", "end": "14:15"}
assert "school" not in json.loads((root / "settings.json").read_text())       # not in settings.json
ev = next(e for e in json.loads((paths.SCHEDULE_DIR / "schedule.json").read_text())["events"] if e["id"] == "school")
assert ev["kind"] == "fixed" and ev["school"] and ev["title"] == "School"
assert Settings.view(with_options=False)["school"]["start"] == "07:30"
# Changing it keeps one School event; bad times are refused; no days removes it.
assert Settings.save({"school": {"days": ["MO", "WE"], "start": "08:00", "end": "15:00"}})[0]
events = json.loads((paths.SCHEDULE_DIR / "schedule.json").read_text())["events"]
assert [e["id"] for e in events].count("school") == 1 and school.school_times()["days"] == ["MO", "WE"]
for bad in [{"days": ["MO"], "start": "9am", "end": "15:00"}, {"days": ["MO"], "start": "15:00", "end": "08:00"}, "MO"]:
    assert not Settings.save({"school": bad})[0], bad
assert school.school_times()["start"] == "08:00"                              # unchanged by the bad ones
assert Settings.save({"school": {"days": [], "start": "", "end": ""}})[0] and school.school_times() is None

# --- the model suggestion ---------------------------------------------------------------------------
pick = lambda **m: Setup.recommend({"ram_gb": 16, "vram_gb": 0.0, "system": "win32", **m})["model"]
assert pick(vram_gb=8.0) == "qwen3.5:9b"                                      # Arnav's PC (RX 7600)
assert pick(vram_gb=16.0) == "gemma4:12b"                                     # his friend's 16 GB card
assert pick(vram_gb=6.0) == "qwen3.5:4b"
assert pick(vram_gb=0.0) == "qwen3.5:4b" and pick(vram_gb=0.0, ram_gb=32) == "qwen3.5:9b"   # no graphics card
mac = lambda ram: Setup.recommend({"ram_gb": ram, "vram_gb": 0.0, "system": "darwin"})["model"]
assert mac(8) == "qwen3.5:4b" and mac(16) == "qwen3.5:9b" and mac(24) == "gemma4:12b"
r = Setup.recommend({"ram_gb": 16, "vram_gb": 8.0, "system": "win32"})
assert "8 GB" in r["why"] and {o["model"] for o in r["others"]} == {"qwen3.5:4b", "gemma4:12b"}

# --- downloading a model (Ollama replaced) ----------------------------------------------------------
import ollama
seen = []


def fake_pull(model, stream=False):
    assert stream and model == "qwen3.5:4b"
    yield SimpleNamespace(status="pulling manifest", total=None, completed=None)
    for done in (0, 50, 100):
        yield SimpleNamespace(status="pulling", total=100, completed=done)
    yield SimpleNamespace(status="success", total=None, completed=None)


ollama.pull = fake_pull
ok, text = Setup.pull("qwen3.5:4b", lambda pct, st: seen.append(pct))
assert ok and "ready" in text and [p for p in seen if p is not None] == [0, 50, 100]
assert Setup.pull("rm -rf /", None)[0] is False                               # only real model names


def broken(model, stream=False):
    raise RuntimeError("pull model manifest: file does not exist")
    yield


ollama.pull = broken
ok, text = Setup.pull("nosuchmodel:1b")
assert not ok and "doesn't know" in text

# --- the file sandbox lives in the data folder --------------------------------------------------------
assert paths.SANDBOX == paths.DATA_ROOT / "Test"

print("PASS setup")
