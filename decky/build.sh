#!/usr/bin/env bash
# Build decky/out/clipper-gamepad.zip in Decky Loader's install-from-zip layout:
#   clipper-gamepad/{plugin.json,package.json,dist/index.js,main.py,py_modules/,layouts/,LICENSE,README.md}
# Needs node (with npx) and python3. Usage: decky/build.sh [--skip-install]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
NAME=clipper-gamepad
cd "$HERE"

if ! command -v npx >/dev/null; then
    NODE_BIN="$(dirname "$(readlink -f "$(command -v node)")")"     # e.g. ~/.local/bin/node -> its bin/
    export PATH="$NODE_BIN:$PATH"
fi
command -v npx >/dev/null || { echo "build: FAIL npx not found (install Node.js)"; exit 1; }

# The protocol code lives once, in tools/; the plugin ships a copy.
rm -rf py_modules && mkdir py_modules
cp "$ROOT/tools/gamepad.py" "$ROOT/tools/bragi_proto.py" "$ROOT"/tools/osplat*.py py_modules/

[ "${1:-}" = "--skip-install" ] || npx -y pnpm@9 install --frozen-lockfile
npx -y pnpm@9 run typecheck
npx -y pnpm@9 run build

python3 -m unittest discover -s "$HERE/tests" -p 'test_*.py'
node --test "$HERE/tests/model.test.ts"

STAGE="$HERE/out/$NAME"
rm -rf "$HERE/out" && mkdir -p "$STAGE/dist"
cp plugin.json package.json main.py LICENSE README.md "$STAGE/"
cp dist/index.js "$STAGE/dist/"
cp -r py_modules "$STAGE/"
mkdir "$STAGE/layouts" && cp "$ROOT"/layouts/*.json "$STAGE/layouts/"
find "$STAGE" -name __pycache__ -prune -exec rm -rf {} +
(cd "$HERE/out" && python3 -m zipfile -c "$NAME.zip" "$NAME/")

# The zip must import on its own (no repo tools/ next to it): load main.py from the staged copy.
DECKY_PLUGIN_SETTINGS_DIR="$(mktemp -d)" python3 -I -c '
import sys, types, logging, importlib.util
sys.modules["decky"] = types.SimpleNamespace(logger=logging.getLogger("x"))
spec = importlib.util.spec_from_file_location("m", sys.argv[1]); m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert m.gamepad.__file__.startswith(sys.argv[2]), m.gamepad.__file__
names = [e["name"] for e in m.list_layouts_sync()["layouts"]]
assert "racing" in names, names
print("build: staged main.py imports", m.gamepad.__file__, "layouts", names)
' "$STAGE/main.py" "$STAGE/py_modules/"
echo "build: OK $HERE/out/$NAME.zip"
