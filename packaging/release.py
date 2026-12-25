"""Get a Mac release ready, so that people's Iris can update to it with the UPDATE button.

Once, ever:        python packaging/release.py --new-key
Every release:     1. set VERSION in Config.py      2. bash packaging/build_mac.sh
                   3. python packaging/release.py --notes "What's new, in a sentence or two"
                   4. on GitHub, make the Release and attach the three files it lists

--new-key makes the private key that signs updates (~/.iris-release/update_key.pem) and puts its public half in
assets/update_public_key.txt (safe to commit). KEEP A COPY of the private key somewhere safe, never in the repo:
without it nobody's Iris can update by itself again, and anyone who has it could sign a fake Iris.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OPENSSL = "/usr/bin/openssl"
KEY = Path(os.getenv("IRIS_RELEASE_KEY") or Path.home() / ".iris-release" / "update_key.pem")


def public_half(key: Path) -> str:
    out = subprocess.run([OPENSSL, "rsa", "-in", str(key), "-noout", "-modulus"], check=True, capture_output=True, text=True)
    return out.stdout.strip().removeprefix("Modulus=").lower()


def new_key(public_file: Path) -> None:
    if KEY.exists():
        sys.exit(f"There is already a key at {KEY}. Making a new one would stop updates for everyone who has Iris.")
    KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    old = os.umask(0o077)                                    # only you can read it
    try:
        subprocess.run([OPENSSL, "genrsa", "-out", str(KEY), "3072"], check=True, capture_output=True)
    finally:
        os.umask(old)
    public_file.write_text(public_half(KEY) + "\n", encoding="ascii")
    print(f"Made the private key: {KEY}\n  Copy it somewhere safe now (a USB stick or password manager). Never commit it.\n"
          f"Saved its public half in {public_file.relative_to(ROOT)}. Commit that one, then build the app again.")


def release(notes: str, dist: Path) -> list[Path]:
    import Updates
    if not KEY.exists():
        sys.exit("There is no key yet. Run once:  python packaging/release.py --new-key")
    app, dmg = dist / "Iris.app", dist / Updates.DMG_FILE
    plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    packed = (app / "Contents" / "Resources" / "assets" / "update_public_key.txt").read_text().strip()
    if packed != public_half(KEY):
        sys.exit("The built app has a different public key inside. Run  bash packaging/build_mac.sh  again.")
    import Config
    if plist["IrisVersion"] != Config.VERSION:
        sys.exit(f"The built app is {plist['IrisVersion']} but Config.py says {Config.VERSION}. Build it again.")
    data = dmg.read_bytes()
    info = {"version": plist["IrisVersion"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "min_macos": plist["LSMinimumSystemVersion"], "notes": notes}
    info_file, sig_file = dist / Updates.INFO_FILE, dist / Updates.SIGNATURE_FILE
    info_file.write_text(json.dumps(info, indent=1), encoding="utf-8")
    subprocess.run([OPENSSL, "dgst", "-sha256", "-sign", str(KEY), "-out", str(sig_file), str(info_file)], check=True)
    if not Updates.signature_ok(info_file.read_bytes(), sig_file.read_bytes(), int(packed, 16)):
        sys.exit("The signature didn't check out, so don't publish these files.")
    print(f"Ready: {Updates.label(info['version'])}. Attach these three files to the GitHub Release:")
    for f in (dmg, info_file, sig_file):
        print(f"  {f}")
    if "-test" in info["version"]:
        print("This is a TEST version: tick 'Set as a pre-release' so people's Iris doesn't offer it.")
    return [dmg, info_file, sig_file]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sign a Mac release for the UPDATE button.")
    parser.add_argument("--new-key", action="store_true", help="make the signing key (once, ever)")
    parser.add_argument("--notes", default="", help="what's new, shown next to the UPDATE button")
    args = parser.parse_args()
    if args.new_key:
        new_key(ROOT / "assets" / "update_public_key.txt")
    else:
        release(args.notes, ROOT / "dist")
