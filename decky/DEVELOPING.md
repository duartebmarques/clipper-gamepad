# Developing the Decky plugin

Looking for the downloads? See the [main README](../README.md) or the [Releases page](https://github.com/duartebmarques/clipper-gamepad/releases).

For people who build or change the plugin from the [source repository](https://github.com/duartebmarques/clipper-gamepad). This file is not in the plugin
zip; the zip's README is `decky/README.md`.

## Layout
- `main.py`: the backend (Python). It wraps `tools/gamepad.py` and `tools/bragi_proto.py`; every
  packet still goes through the whitelist in `tools/bragi_proto.py`.
- `src/`: the Quick Access panel (TypeScript). `src/model.ts` holds the panel logic that the tests check.
- `plugin.json`, `package.json`, `rollup.config.js`, `tsconfig.json`: the Decky plugin template files.

## Build
Needs Node.js (npx) and python3.

    decky/build.sh

It copies `tools/gamepad.py` and `tools/bragi_proto.py` into `decky/py_modules/`, installs the
JavaScript dependencies, type-checks and bundles `src/`, runs the tests and writes
`decky/out/clipper-gamepad.zip`. The zip gets `decky/README.md` (as its README), `LICENSE`,
`plugin.json`, `package.json`, `dist/`, `main.py`, `layouts/` and `py_modules/`; this file is not in it.

The release build (`python3 release/release.py build <version>`) runs the same checks from a clean
commit and writes the zip next to the two Linux downloads.

The Linux desktop window (`desktop/`) uses `src/` and `main.py` as they are: a change here changes the window too.

## Tests
    python3 -m unittest discover -s decky/tests -p 'test_*.py'   # backend, device mocked
    node --test decky/tests/model.test.ts                          # panel logic
    (cd decky && npx -y pnpm@9 run typecheck)

    decky/preview/shots.sh [OUTDIR]   # panel screenshots and click checks, headless Chrome

`decky/preview/` renders the real panel code with stand-in components (`desktop/ui.tsx`, shared with the Linux desktop
window) and a fake backend, so it looks only roughly like Steam. It also takes screenshots of the window's page. The screenshots are written to the folder given as the argument.

Many tests skip without a device backup of the keyboard, which is not part of the public source
([repository](https://github.com/duartebmarques/clipper-gamepad)): at 0.3.0, 260 of 343 tool tests and 55 of 98 Decky tests skipped there.
A pass with skips does not cover what was skipped.

## Install a development build
Decky Loader: Settings > General (Developer mode on) > Settings > Developer > Install Plugin from ZIP
File > pick the built `decky/out/clipper-gamepad.zip`. The backend runs as the Deck's user account,
which already has access to the keyboard's hidraw nodes; no root flag is used.
