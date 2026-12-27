#!/usr/bin/env bash
# Build the desktop window. Needs decky/node_modules (decky/build.sh installs it), node, python3; for the AppImage also
# mksquashfs, curl and, the first time, the network.
# Usage: desktop/build.sh
#   desktop/out/AppDir/                             what the AppImage holds: Electron, and app/ with the repo's own tree
#   desktop/out/clipper-gamepad-<version>-x86_64.AppImage
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
OUT="$HERE/out"
APPDIR="$OUT/AppDir"
APP="$APPDIR/resources/app"

ELECTRON=45.8.2
ELECTRON_URL="https://github.com/electron/electron/releases/download/v$ELECTRON/electron-v$ELECTRON-linux-x64.zip"
ELECTRON_SHA=fac4e412c83c71d4fe78c098aba46486db84e76e7511bce28dfe914ee2c737a3
RUNTIME=20251108              # AppImage/type2-runtime: static, needs no libfuse2 on the system
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/$RUNTIME/runtime-x86_64"
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

fetch() {  # url sha256 -> the path of the checked file (kept between builds)
    local dir="${XDG_CACHE_HOME:-$HOME/.cache}/clipper-gamepad-build" file
    file="$dir/$2"
    mkdir -p "$dir"
    if ! sha256sum --status -c - <<<"$2  $file" 2>/dev/null; then
        curl -fsSL -o "$file.part" "$1"
        sha256sum --status -c - <<<"$2  $file.part" || { echo "desktop build: FAIL wrong checksum: $1" >&2; exit 1; }
        mv "$file.part" "$file"
    fi
    echo "$file"
}

[ -x "$ROOT/decky/node_modules/.bin/esbuild" ] || { echo "desktop build: FAIL run decky/build.sh first"; exit 1; }
python3 -m unittest discover -s "$HERE/tests" -p 'test_*.py'
rm -rf "$OUT"
mkdir -p "$APP"/{desktop,decky,tools,layouts,udev}

# The program's files, laid out as in the repo, so that decky/main.py and bridge.py find theirs as they do here.
NODE_PATH="$ROOT/decky/node_modules" "$ROOT/decky/node_modules/.bin/esbuild" "$HERE/page.tsx" --bundle --minify \
    --jsx=automatic --log-level=warning --alias:@decky/ui="$HERE/ui.tsx" --alias:@decky/api="$HERE/api.ts" \
    --define:process.env.NODE_ENV='"production"' --outfile="$APP/desktop/page.js"
cp "$HERE"/{index.html,main.js,preload.js,bridge.py} "$APP/desktop/"
cp "$ROOT/decky/main.py" "$APP/decky/"
cp "$ROOT"/tools/{gamepad,bragi_proto,osplat,osplat_linux}.py "$APP/tools/"
cp "$ROOT"/layouts/*.json "$APP/layouts/"
cp "$ROOT/udev/70-clipper.rules" "$APP/udev/"
cp "$ROOT/LICENSE" "$APP/"
VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$ROOT/decky/package.json")"
echo "{\"name\": \"clipper-gamepad\", \"version\": \"$VERSION\", \"main\": \"desktop/main.js\"}" > "$APP/package.json"

electron="$(fetch "$ELECTRON_URL" "$ELECTRON_SHA")"
runtime="$(fetch "$RUNTIME_URL" "$RUNTIME_SHA")"
python3 -m zipfile -e "$electron" "$APPDIR"
find "$APPDIR/locales" -type f ! -name en-US.pak -delete
rm "$APPDIR/resources/default_app.asar" "$APPDIR/chrome-sandbox"     # the latter works only when owned by root
chmod 755 "$APPDIR/electron" "$APPDIR/chrome_crashpad_handler"       # zipfile drops the modes
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
# Electron's sandbox needs a user namespace; some distributions forbid it (Ubuntu's AppArmor setting), and Electron then
# refuses to start. The page is this program's own file and loads nothing else, so there it runs without the sandbox.
here="$(dirname "$(readlink -f "$0")")"
if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null)" = 1 ] || ! unshare -Ur true 2>/dev/null
then set -- --no-sandbox "$@"; fi
exec "$here/electron" "$@"
EOF
chmod 755 "$APPDIR/AppRun"
cat > "$APPDIR/clipper-gamepad.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Clipper Gamepad
Comment=Analog gamepad mode for the Corsair Clipper Pro Mini 60 HE keyboard
Exec=AppRun
Icon=clipper-gamepad
Categories=Utility;
X-AppImage-Version=$VERSION
EOF
cp "$HERE/icon.svg" "$APPDIR/clipper-gamepad.svg"
ln -s clipper-gamepad.svg "$APPDIR/.DirIcon"

# An AppImage is the runtime with the packed AppDir behind it. Fixed times and owners: same commit, same bytes.
stamp="${SOURCE_DATE_EPOCH:-0}"
image="$OUT/clipper-gamepad-$VERSION-x86_64.AppImage"
env -u SOURCE_DATE_EPOCH mksquashfs "$APPDIR" "$OUT/app.squashfs" -noappend -all-root -no-xattrs -comp zstd \
    -Xcompression-level 19 -mkfs-time "$stamp" -all-time "$stamp" -quiet -no-progress
cat "$runtime" "$OUT/app.squashfs" > "$image"
rm "$OUT/app.squashfs"
chmod 755 "$image"
echo "desktop build: OK $image"
