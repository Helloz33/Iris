"""Updates: only a signed, newer, undamaged version is accepted; the app is swapped only after Iris has closed, and
the old one comes back if the new one doesn't start.   Run:  python tests/test_updates.py"""
import hashlib, http.server, json, os, random, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import paths
paths.use_data_root(tempfile.mkdtemp())
import Config
import Updates as U

Config.VERSION = "1.0.0"

def refused(text, fn, *args):
    try:
        fn(*args)
    except U.UpdateError as exc:
        assert text in str(exc), exc
    else:
        raise AssertionError(f"should have been refused: {text}")

# Versions.
order = ["1.0.0-test2", "1.0.0-test10", "1.0.0", "1.0.1", "1.0.10", "1.1.0", "2.0.0"]
assert sorted(order[::-1], key=U.version_key) == order
assert [U.label(v) for v in ("1.0.0", "1.0.1", "1.0.0-test3")] == ["V1.0", "V1.0.1", "V1.0 TEST 3"]
refused("version number", U.version_key, "1.0; rm")
assert U.version_key("1.0.0")                           # Config's real version must be readable too:
import re
U.label(re.search(r'^VERSION = "(.+?)"', (ROOT / "Config.py").read_text(encoding="utf-8"), re.M).group(1))

# A throwaway key, made here.
rng = random.Random(7)
def prime(bits):
    while True:
        n = rng.getrandbits(bits) | (3 << (bits - 2)) | 1
        if all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23)) and all(pow(a, n - 1, n) == 1 for a in (2, 3, 5, 7)):
            return n
def make_key():
    p, q = prime(1024), prime(1024)
    return p * q, pow(65537, -1, (p - 1) * (q - 1))
key, private = make_key()
def sign(data, n=key, d=private):
    digest = U._SHA256_PREFIX + hashlib.sha256(data).digest()
    return pow(int.from_bytes(b"\x00\x01" + b"\xff" * (253 - len(digest)) + b"\x00" + digest, "big"), d, n).to_bytes(256, "big")

U.KEY_FILE = Path(tempfile.mkdtemp()) / "key.txt"
refused("no update key", U.check)                       # a copy without a key never updates
U.KEY_FILE.write_text(f"{key:x}\n")

# The signature.
assert U.signature_ok(b"hello", sign(b"hello"), key)
assert not U.signature_ok(b"hellO", sign(b"hello"), key)
assert not U.signature_ok(b"hello", b"", key) and not U.signature_ok(b"hello", bytes(256), key)
assert not U.signature_ok(b"hello", sign(b"hello"), 0) and not U.signature_ok(b"hello", b"\x01", 3)
other, other_private = make_key()
assert not U.signature_ok(b"hello", sign(b"hello", other, other_private), key)     # someone else's key

# A pretend GitHub.
served = {}
class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = served.get(self.path.lstrip("/"))
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")
    def log_message(self, *a): pass
site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=site.serve_forever, daemon=True).start()
U.FEED = f"http://127.0.0.1:{site.server_port}/"
def publish(version, dmg=b"new app" * 1000, **more):
    info = {"version": version, "size": len(dmg), "sha256": hashlib.sha256(dmg).hexdigest(), "min_macos": "11.0",
            "notes": "Faster.", **more}
    data = json.dumps(info).encode()
    served.update({U.INFO_FILE: data, U.SIGNATURE_FILE: sign(data), U.DMG_FILE: dmg})

assert U.check() is None                                # no release yet
publish("1.0.1")
info = U.check()
assert info["version"] == "1.0.1" and info["notes"] == "Faster."
for same_or_older in ("1.0.0", "0.9.4", "1.0.0-test9"):
    publish(same_or_older)
    assert U.check() is None
publish("1.0.1", sha256="../../x")
refused("looks wrong", U.check)
publish("1.0.1")
served[U.INFO_FILE] = served[U.INFO_FILE].replace(b"1.0.1", b"1.0.9")
refused("isn't signed", U.check)

# The download has to be exactly what was signed.
publish("1.0.1")
seen = []
assert U.download(info, seen.append).read_bytes() == served[U.DMG_FILE] and seen[-1] == 100
for bad in (b"evil ap" * 1000, b"short", served[U.DMG_FILE] + b"x"):
    served[U.DMG_FILE] = bad
    refused("Nothing was changed", U.download, info)
    assert not (U.folder() / U.DMG_FILE).exists()
site.shutdown(); site.server_close()
refused("couldn't reach GitHub", U.check)

# Run from the source: no swapping, a pointer to GitHub instead.
assert U.app_bundle() is None and "GitHub" in U.cannot_install(info)
real = U.app_bundle
U.app_bundle = lambda: Path("/Volumes/Iris/Iris.app")
assert "Applications" in U.cannot_install(info)
home = Path(tempfile.mkdtemp())
U.app_bundle = lambda: home / "Iris.app"
U.platform = type("P", (), {"mac_ver": staticmethod(lambda: ("27.2.1", "", ""))})
assert U.cannot_install(info) == "" and "macOS 28.0" in U.cannot_install({**info, "min_macos": "28.0"})
U.app_bundle = real

# The helper, with pretend apps (small scripts) in a folder with a space in its name.
if not sys.platform.startswith("win"):
    U.HELPER = U.HELPER.replace('open -n --env "IRIS_DATA_DIR=$DATA" "$APP"', '{ "$APP/Contents/MacOS/Iris" & }') \
                       .replace('open -n "$APP"', '{ "$APP/Contents/MacOS/Iris" & }').replace("-ge 20", "-ge 2")
    def fake_app(path, body):
        (path / "Contents" / "MacOS").mkdir(parents=True)
        exe = path / "Contents" / "MacOS" / "Iris"
        exe.write_text("#!/bin/bash\n" + body)
        exe.chmod(0o755)
    def swap(new_body, wait_close="20", iris_seconds="1", locked=False):
        base = Path(tempfile.mkdtemp()) / "My Apps"
        app, new = base / "Iris.app", (U.folder() if locked else base) / ".Iris-new.app"
        fake_app(app, f"echo old >> '{base}/ran'\n")
        fake_app(new, new_body.replace("BASE", str(base)))
        (base / "ran").write_text("")
        U.folder().mkdir(exist_ok=True)
        for f in ("started", "failed", "pending"):
            (U.folder() / f).unlink(missing_ok=True)
        if locked:                                       # like /Applications for someone who isn't an administrator
            base.chmod(0o555)
            assert U._swap_inside(app)
        iris = subprocess.Popen(["sleep", iris_seconds])
        threading.Thread(target=iris.wait, daemon=True).start()
        os.environ["WAIT_CLOSE"] = wait_close
        pid, U.os.getpid = os.getpid, lambda: iris.pid
        try:
            U.start_helper(app, new, "1.0.1")
        finally:
            U.os.getpid = pid
        return base, app, iris
    def until(what, seconds=15):
        end = time.time() + seconds
        while not what():
            assert time.time() < end, (U.folder() / "swap.log").read_text()
            time.sleep(0.05)
    only = lambda base: sorted(p.name for p in base.iterdir()) == ["Iris.app", "ran"]

    good = f"echo new >> 'BASE/ran'\necho 1.0.1 > '{U.folder()}/started'\nsleep 1\n"
    base, app, iris = swap(good)
    assert (base / "ran").read_text() == ""             # nothing happens while Iris is still open
    until(lambda: only(base) and (base / "ran").read_text() == "new\n")
    assert "echo new" in (app / "Contents/MacOS/Iris").read_text() and not (U.folder() / "failed").exists()
    Config.VERSION = "1.0.1"
    assert "Updated to V1.0.1" in U.mark_started() and U.mark_started() == ""      # said once
    Config.VERSION = "1.0.0"

    base, app, iris = swap("exit 1\n")                  # the new one crashes: the old one is back, and running
    until(lambda: only(base) and (base / "ran").read_text() == "old\n")
    assert "didn't start" in U.mark_started() and U.mark_started() == ""

    base, app, iris = swap(good, wait_close="2", iris_seconds="4")      # Iris doesn't close: nothing is swapped
    until(lambda: (U.folder() / "failed").exists() and only(base))
    assert "echo old" in (app / "Contents/MacOS/Iris").read_text() and "too long to close" in U.mark_started()

    # The same in a folder this account can't change: only the inside of Iris.app is swapped, and put back on a crash.
    if os.getuid():
        clean = lambda: not list(U.folder().glob("old-contents")) and not list(U.folder().glob(".Iris-new.app"))
        base, app, iris = swap(good, locked=True)
        until(lambda: clean() and only(base) and (base / "ran").read_text() == "new\n")
        assert "echo new" in (app / "Contents/MacOS/Iris").read_text() and not (U.folder() / "failed").exists()
        base.chmod(0o755)
        base, app, iris = swap("exit 1\n", locked=True)
        until(lambda: clean() and only(base) and (base / "ran").read_text() == "old\n")
        assert "echo old" in (app / "Contents/MacOS/Iris").read_text() and "didn't start" in U.mark_started()
        # The app isn't this account's either: say what to do instead.
        U.app_bundle = lambda: app
        assert U.cannot_install(info) == ""
        app.chmod(0o555)
        assert "inside your home folder" in U.cannot_install(info)
        app.chmod(0o755); base.chmod(0o755)
        U.app_bundle = real

# Opening the .dmg: when Apple's old tool is gone or fails, the newer one is used (and only then).
import subprocess
_real_run, _real_sub, used = U._run, U.subprocess.run, []
def old_tool(problem):
    def run(*command):
        used.append(command[0])
        if problem and command[0].endswith("hdiutil"):
            raise problem
    return run
for problem, tools in [(None, 1), (FileNotFoundError("hdiutil"), 2), (subprocess.CalledProcessError(1, "hdiutil"), 2)]:
    used.clear()
    U._run = old_tool(problem)
    U._attach(Path("x.dmg"), "/tmp/m")
    assert used == ["/usr/bin/hdiutil", "/usr/sbin/diskutil"][:tools], used
def no_old_tool(command, **kw):
    used.append(command[0])
    if command[0].endswith("hdiutil"):
        raise FileNotFoundError(command[0])
    return subprocess.CompletedProcess(command, 0)
used.clear()
U.subprocess.run = no_old_tool
try:
    U._detach("/tmp/m")
finally:
    U._run, U.subprocess.run = _real_run, _real_sub
assert used == ["/usr/bin/hdiutil", "/usr/sbin/diskutil"], used

# The app around it: messages to the page, and no closing when the update fails.
import Server as S
events, closed = [], []
S.hub.emit = events.append
S.close_app = lambda: closed.append(1)
S.session.stop = lambda: None
U.check = lambda: info
S.check_updates()
assert events[0]["phase"] == "available" and events[0]["version"] == "V1.0.1" and "V1.0.1 is out" in events[1]["text"]
n = len(events); S.check_updates()
assert not [e for e in events[n:] if e["type"] == "toast"]          # the same news isn't repeated
def fail(*a): raise U.UpdateError("The download stopped.")
U.install = fail
S.install_update()
assert not closed and S.update_view()["text"] == "The download stopped." and S.update_view()["phase"] == "available"
S.check_updates()                                        # the daily check doesn't wipe the error off the screen
assert S.update_view()["text"] == "The download stopped."
U.install = lambda info, report: report("downloading", 40)
S.install_update()
assert closed and any(e.get("percent") == 40 for e in events)
S._update.update(phase="none", info=None)
S.install_update()
assert len(closed) == 1                                  # nothing to install: nothing happens
print("PASS updates")
