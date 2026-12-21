#!/bin/bash
# Builds dist/Iris.app and dist/Iris-mac.dmg. Needs: brew install portaudio, and internet the first time.
#   bash packaging/build_mac.sh [python to build with]
# The app only runs on the macOS version its Python was built for, or newer.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${1:-python3}"
[ -x build/venv/bin/python ] || "$PY" -m venv build/venv
build/venv/bin/python -m pip install -q -r requirements.txt pyinstaller
build/venv/bin/python -m PyInstaller --noconfirm --distpath dist --workpath build/work packaging/Iris.spec

# Safety: stop if anything personal ended up inside.
if find dist/Iris.app \( -name ".env" -o -name "settings.json" -o -name "schedule.json" -o -name "memories.jsonl" \
        -o -name "profile.md" \) | grep .; then
    echo "STOPPED: personal files are inside the app."; exit 1
fi

STAGE="$(mktemp -d)"
cp -R dist/Iris.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -ov -volname Iris -srcfolder "$STAGE" -format UDZO dist/Iris-mac.dmg
echo "Done: dist/Iris.app and dist/Iris-mac.dmg"
