"""Diagnostics: every check reports ok / warn / fail with a fix, one broken check never stops
the rest, damaged data is caught, and the report has no home-folder path in it.
Run:  python tests/test_diagnostics.py"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
root = Path(tempfile.mkdtemp())
paths.use_data_root(root)
import Diagnostics as D

# Data: fine when empty, fine with valid files, caught when a file is damaged.
assert D.check_data()["status"] == "ok"
paths.SCHEDULE_DIR.mkdir(parents=True, exist_ok=True)
(paths.SCHEDULE_DIR / "schedule.json").write_text('{"events": []}')
assert D.check_data()["status"] == "ok"
(paths.SCHEDULE_DIR / "notes.json").write_text('{"notes": [')
bad = D.check_data()
assert bad["status"] == "fail" and "notes.json" in bad["detail"] and bad["fix"]
(paths.SCHEDULE_DIR / "notes.json").unlink()

assert D.check_disk()["status"] in ("ok", "warn")
assert D.check_microphone(mic_busy=True)["status"] == "ok"

# Run everything with the slow / machine-specific checks replaced.
ok = lambda cid, name: (lambda *a: D._result(cid, name, "ok", "fine"))
D.check_ollama = lambda: D._result("ollama", "Ollama", "fail", "Not reachable.", "Open Ollama.")
D.check_model = D.check_reply = D.check_embeddings = lambda: (_ for _ in ()).throw(AssertionError("should be skipped"))
D.check_microphone = lambda busy=False: (_ for _ in ()).throw(RuntimeError("boom"))   # a crashing check
D.check_voice, D.check_internet = ok("voice", "Voice"), ok("net", "Internet")
D.check_hearing = ok("hearing", "Hearing")          # never the real model in tests
seen = []
results = D.run(on_result=seen.append)
assert [r["name"] for r in results] == D.CHECK_NAMES and seen == results
by = {r["id"]: r for r in results}
assert by["ollama"]["status"] == "fail"
assert all(by[k]["status"] == "fail" and "Skipped" in by[k]["detail"] for k in ("model", "reply", "embed"))
assert by["mic"]["status"] == "warn" and "boom" in by["mic"]["detail"]
assert by["data"]["status"] == "ok" and by["voice"]["status"] == "ok"

text = D.report(results, "V-test")
assert "[FAIL] Ollama" in text and "Fix: Open Ollama." in text and str(Path.home()) not in text
print("PASS diagnostics")
