"""Updates for the installed Mac app: is there a newer Iris on GitHub, and if you press UPDATE, get it and swap it in.

    check()          asks GitHub for the newest release's small info file (nothing about you is sent)
    install(...)     downloads the new Iris, checks it, and starts a helper that swaps the app once Iris has closed
    mark_started()   called when the window is up: tells the helper that the new version works

Why this is safe: every release has an info file (version, size, fingerprint of the .dmg) signed with a private key
that only Arnav has (packaging/release.py). Iris only accepts a file whose signature fits the public key packed
inside the app, that is newer than itself, and whose .dmg has exactly the signed fingerprint.
Your data is not part of the app (see paths.py), so none of this touches it. The old app is kept until the new one
has opened its window; if it doesn't, the old one is put back.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import Config
import paths

FEED = "https://github.com/Helloz33/Iris/releases/latest/download/"     # the newest release's files
PAGE = "https://github.com/Helloz33/Iris/releases/latest"
INFO_FILE, SIGNATURE_FILE, DMG_FILE = "iris-update.json", "iris-update.sig", "Iris-mac.dmg"
KEY_FILE = paths.ROOT / "assets" / "update_public_key.txt"
BUNDLE_ID = "com.helloz33.iris"
MAX_INFO = 20_000                    # bytes: the info file is tiny
MAX_DMG = 1_500_000_000
CHECK_HOURS = 24


class UpdateError(Exception):
    """Something the user should read, in plain words."""


# --- versions ----------------------------------------------------------------------------------
_VERSION = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-test(\d{1,4}))?$")


def version_key(version: str) -> tuple:
    """For comparing: 1.0.0-test3 < 1.0.0 < 1.0.1 < 1.1.0."""
    m = _VERSION.match(str(version))
    if not m:
        raise UpdateError("The update has a version number I don't understand.")
    return (*map(int, m.group(1, 2, 3)), int(m.group(4)) if m.group(4) else 100_000)


def label(version: str = "") -> str:
    """1.0.0 -> V1.0, 1.0.1 -> V1.0.1, 1.0.0-test3 -> V1.0 TEST 3."""
    a, b, c, test = _VERSION.match(version or Config.VERSION).groups()
    return f"V{a}.{b}" + (f".{c}" if c != "0" else "") + (f" TEST {test}" if test else "")


# --- the signature (RSA, PKCS#1 v1.5, SHA-256: what "openssl dgst -sha256 -sign" makes) ---------
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_EXPONENT = 65537


def public_key() -> int:
    """The number that belongs to Arnav's private key, or 0 if this copy of Iris has none."""
    try:
        return int(KEY_FILE.read_text(encoding="ascii").strip() or "0", 16)
    except (OSError, ValueError):
        return 0


def signature_ok(data: bytes, signature: bytes, key: int) -> bool:
    size = (key.bit_length() + 7) // 8
    if key.bit_length() < 2048 or len(signature) != size:
        return False
    number = int.from_bytes(signature, "big")
    if number >= key:
        return False
    digest = _SHA256_PREFIX + hashlib.sha256(data).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(number, _EXPONENT, key).to_bytes(size, "big") == expected


# --- getting things from GitHub ------------------------------------------------------------------
def _open(name: str):
    try:
        import truststore                       # the computer's own certificates (school networks need this)
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        context = None
    request = urllib.request.Request(FEED + name, headers={"User-Agent": "Iris"})
    return urllib.request.urlopen(request, timeout=20, context=context)


def _small(name: str) -> bytes:
    with _open(name) as reply:
        data = reply.read(MAX_INFO + 1)
    if len(data) > MAX_INFO:
        raise UpdateError("The update information looks wrong, so I ignored it.")
    return data


def read_info(data: bytes, signature: bytes) -> dict:
    """The signed info file -> {"version", "size", "sha256", "min_macos", "notes"}. Refuses anything unsigned."""
    if not signature_ok(data, signature, public_key()):
        raise UpdateError("The update isn't signed by Iris's maker, so I ignored it.")
    try:
        info = json.loads(data)
        version_key(info["version"])
        ok = (isinstance(info["size"], int) and 0 < info["size"] <= MAX_DMG
              and re.fullmatch(r"[0-9a-f]{64}", info["sha256"]))
        if not ok:
            raise ValueError
        return {"version": info["version"], "size": info["size"], "sha256": info["sha256"],
                "min_macos": str(info.get("min_macos", "")), "notes": str(info.get("notes", ""))[:600]}
    except (ValueError, KeyError, TypeError):
        raise UpdateError("The update information looks wrong, so I ignored it.") from None


def check() -> dict | None:
    """The newer version's info, or None if this is the newest. Raises UpdateError in plain words."""
    if not public_key():
        raise UpdateError("This copy of Iris can't check for updates (it has no update key).")
    try:
        info = read_info(_small(INFO_FILE), _small(SIGNATURE_FILE))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:                     # no release yet, or one without update files
            return None
        raise UpdateError("GitHub didn't answer properly. I'll try again later.") from None
    except (OSError, ValueError):
        raise UpdateError("I couldn't reach GitHub (no internet, or this network blocks it).") from None
    return info if version_key(info["version"]) > version_key(Config.VERSION) else None


# --- can this copy replace itself? -----------------------------------------------------------------
def app_bundle() -> Path | None:
    """.../Iris.app when this is the installed Mac app, else None (run from the source, or Windows)."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    app = Path(sys.executable).resolve().parents[2]
    return app if app.suffix == ".app" else None


def _swap_inside(app: Path) -> bool:
    """True when this account can't change the folder Iris is in (not an administrator, /Applications), but the app
    itself is its own: then only what's inside Iris.app is swapped."""
    if os.access(app.parent, os.W_OK):
        return False
    try:
        return (os.access(app, os.W_OK) and os.access(app / "Contents", os.W_OK)
                and app.stat().st_dev == paths.DATA_ROOT.stat().st_dev)       # same disk: a move, never half a copy
    except OSError:
        return False


def cannot_install(info: dict) -> str:
    """Why the UPDATE button can't do it by itself ("" = it can)."""
    app = app_bundle()
    if app is None:
        return "This copy runs from the source code, so get the new version from GitHub."
    if str(app).startswith("/Volumes/") or "/AppTranslocation/" in str(app):
        return "Move Iris to your Applications folder first, then update."
    if not os.access(app.parent, os.W_OK) and not _swap_inside(app):
        return ("This Mac account can't change this copy of Iris. Copy Iris into the Applications folder inside your home "
                "folder and open her from there: then she can update herself.")
    try:
        need = [int(n) for n in info["min_macos"].split(".")]
        if need > [int(n) for n in platform.mac_ver()[0].split(".")]:
            return f"The new version needs macOS {info['min_macos']} or newer."
    except ValueError:
        pass
    return ""


# --- download and check ----------------------------------------------------------------------------
def folder() -> Path:
    return paths.DATA_ROOT / "update"


def download(info: dict, progress=lambda percent: None) -> Path:
    """Get the .dmg and compare it with the signed size and fingerprint."""
    folder().mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder()).free < info["size"] * 8:       # the .dmg, the unpacked app, the old app
        raise UpdateError("There isn't enough free space on this Mac for the update.")
    target = folder() / DMG_FILE
    digest, got, shown = hashlib.sha256(), 0, -1
    try:
        with _open(DMG_FILE) as reply, open(target, "wb") as out:
            while chunk := reply.read(1 << 18):
                got += len(chunk)
                if got > info["size"]:
                    break
                digest.update(chunk)
                out.write(chunk)
                if (percent := got * 100 // info["size"]) != shown:
                    shown = percent
                    progress(percent)
    except (OSError, ValueError):
        target.unlink(missing_ok=True)
        raise UpdateError("The download stopped. Nothing was changed; try again.") from None
    if got != info["size"] or digest.hexdigest() != info["sha256"]:
        target.unlink(missing_ok=True)
        raise UpdateError("The download doesn't match what was signed, so I threw it away. Nothing was changed.")
    return target


def _run(*command: str) -> None:
    subprocess.run(command, check=True, capture_output=True, timeout=300)


def _attach(dmg: Path, mount: str) -> None:
    """Open the .dmg. Apple is phasing hdiutil out, so if it's missing or fails, use its newer replacement."""
    try:
        _run("/usr/bin/hdiutil", "attach", str(dmg), "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", mount)
    except (OSError, subprocess.SubprocessError):
        _run("/usr/sbin/diskutil", "image", "attach", "--readOnly", "--nobrowse", "--mountPoint", mount, str(dmg))


def _detach(mount: str) -> None:
    for command in (["/usr/bin/hdiutil", "detach", mount, "-force"], ["/usr/sbin/diskutil", "eject", mount]):
        try:
            if subprocess.run(command, capture_output=True, timeout=60).returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass


def unpack(dmg: Path, info: dict, app: Path) -> Path:
    """Copy the new app out of the .dmg to a hidden folder next to the old one (or to the update folder, when that
    folder can't be changed), and look at it once more."""
    new = (folder() if _swap_inside(app) else app.parent) / f".{app.stem}-new.app"
    shutil.rmtree(new, ignore_errors=True)
    mount = tempfile.mkdtemp(prefix="iris-update-")
    try:
        _attach(dmg, mount)
        try:
            _run("/usr/bin/ditto", os.path.join(mount, "Iris.app"), str(new))
        finally:
            _detach(mount)
        _run("/usr/bin/codesign", "--verify", "--deep", "--strict", str(new))      # nothing damaged or missing
        plist = plistlib.loads((new / "Contents" / "Info.plist").read_bytes())
        if plist.get("CFBundleIdentifier") != BUNDLE_ID or plist.get("IrisVersion") != info["version"]:
            raise UpdateError("The download isn't the version it says it is. Nothing was changed.")
    except UpdateError:
        shutil.rmtree(new, ignore_errors=True)
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(new, ignore_errors=True)
        raise UpdateError("The new version couldn't be unpacked. Nothing was changed.") from None
    finally:
        try:
            os.rmdir(mount)
        except OSError:
            pass
    return new


# --- the swap ---------------------------------------------------------------------------------------
# Runs by itself after Iris has closed. $1 app  $2 new app  $3 Iris's process  $4 update folder  $5 new version
# $6 the data folder, if IRIS_DATA_DIR is set.
HELPER = r"""#!/bin/bash
APP="$1"; NEW="$2"; PID="$3"; DIR="$4"; VERSION="$5"; DATA="$6"
# Next to the old app: swap the whole app. In the update folder (Iris's own folder is locked): swap what's inside it.
if [ "$(dirname "$NEW")" = "$(dirname "$APP")" ]; then
    HERE="$APP"; NEXT="$NEW"; OLD="$(dirname "$APP")/.$(basename "$APP" .app)-old.app"
else
    HERE="$APP/Contents"; NEXT="$NEW/Contents"; OLD="$DIR/old-contents"
fi
running() { ps -axww -o pid=,command= | awk -v exe="$APP/Contents/MacOS/" '{p=$1; sub(/^ *[0-9]+ /,""); if (index($0,exe)==1) print p}'; }
start() { if [ -n "$DATA" ]; then open -n --env "IRIS_DATA_DIR=$DATA" "$APP"; else open -n "$APP"; fi; }
fail() { rm -f "$DIR/pending"; echo "$1" > "$DIR/failed"; }

for _ in $(seq 1 "${WAIT_CLOSE:-240}"); do kill -0 "$PID" 2>/dev/null || break; sleep 0.5; done
if kill -0 "$PID" 2>/dev/null; then fail "closing"; rm -rf "$NEW"; exit 1; fi

rm -rf "$OLD"; rm -f "$DIR/started" "$DIR/failed"
if ! mv "$HERE" "$OLD"; then fail "swap"; rm -rf "$NEW"; start; exit 1; fi
if ! mv "$NEXT" "$HERE"; then mv "$OLD" "$HERE"; fail "swap"; rm -rf "$NEW"; start; exit 1; fi
touch "$APP"
echo "$VERSION" > "$DIR/pending"
start

# Wait for its window. A password box (Keychain) can hold it up, so while it runs it gets 10 minutes;
# if it isn't running for 20 seconds in a row, it crashed.
gone=0
for _ in $(seq 1 600); do
    if [ "$(cat "$DIR/started" 2>/dev/null)" = "$VERSION" ]; then rm -rf "$OLD" "$NEW"; exit 0; fi
    if [ -n "$(running)" ]; then gone=0; else gone=$((gone+1)); fi
    [ "$gone" -ge 20 ] && break
    sleep 1
done
for p in $(running); do kill -9 "$p"; done
sleep 1
mv "$HERE" "$NEXT" && mv "$OLD" "$HERE"
touch "$APP"
fail "start"
rm -rf "$NEW"
start
exit 1
"""


def start_helper(app: Path, new: Path, version: str) -> None:
    script = folder() / "swap.sh"
    script.write_text(HELPER, encoding="utf-8")
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "WAIT_CLOSE") if k in os.environ}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    with open(folder() / "swap.log", "w") as log:
        subprocess.Popen(["/bin/bash", str(script), str(app), str(new), str(os.getpid()), str(folder()), version,
                          os.getenv("IRIS_DATA_DIR", "")],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, env=env, cwd="/")


_busy = threading.Lock()


def install(info: dict, report=lambda phase, percent: None) -> None:
    """Download, check, and hand over to the helper. After this returns, Iris must close."""
    reason = cannot_install(info)
    if reason:
        raise UpdateError(reason)
    if not _busy.acquire(blocking=False):
        raise UpdateError("The update is already running.")
    try:
        report("downloading", 0)
        dmg = download(info, lambda percent: report("downloading", percent))
        report("installing", 100)
        app = app_bundle()
        try:
            new = unpack(dmg, info, app)
        finally:
            dmg.unlink(missing_ok=True)          # unpacked, or no use
        start_helper(app, new, info["version"])
    except OSError as exc:
        raise UpdateError(f"The update couldn't be saved ({exc.strerror or exc}). Nothing was changed.") from None
    finally:
        _busy.release()


_FAILED = {"closing": "Iris took too long to close, so the update was cancelled. Please try it again.",
           "swap": "macOS didn't let Iris replace herself, so nothing was changed. You can allow it in System Settings > "
                   "Privacy & Security > App Management, or drag the new version over by hand.",
           "start": "The new version didn't start, so your old one was put back. Your data wasn't touched."}


def mark_started() -> str:
    """The window is up. Tells a waiting helper so, and returns a line for the user after an update ("" = none)."""
    try:
        if not folder().is_dir():
            return ""
        pending, failed = folder() / "pending", folder() / "failed"
        line = ""
        if pending.exists():
            if pending.read_text().strip() == Config.VERSION:
                (folder() / "started").write_text(Config.VERSION)
                line = f"Updated to {label()}. Your settings and schedule are as you left them."
                pending.unlink()
        elif failed.exists():
            line = _FAILED.get(failed.read_text().strip(), _FAILED["start"])
            failed.unlink()
        return line
    except OSError:
        return ""
