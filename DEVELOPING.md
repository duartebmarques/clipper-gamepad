# Developing Clipper Gamepad

Looking for the downloads? See the [main README](README.md) or the [Releases page](https://github.com/duartebmarques/clipper-gamepad/releases).

For people who build or change the project from its [source repository](https://github.com/duartebmarques/clipper-gamepad). The downloads do not contain
these files.

- All three downloads, `SHA256SUMS` and the release notes come from one command:

      python3 release/release.py build 0.4.0

  It needs Node.js, python3, `mksquashfs` (squashfs-tools), curl and, the first time, the network. It checks a clean commit, runs the tests, and
  writes the output to `dist/0.4.0/`.
- The command-line script is `tools/gamepad.py` in the source repository; the command-line download holds it
  as `gamepad.py`, beside `layouts/`.
- The Decky plugin's build, tests and preview screenshots are in `decky/DEVELOPING.md`.
- The Linux desktop window is in `desktop/`: `main.js` (Electron, one window), `bridge.py` (runs the plugin's backend,
  `decky/main.py`, over stdin and stdout; no server), and `ui.tsx`, `api.ts`, `page.tsx` (stand-ins for Decky's
  components around the panel itself, `decky/src/index.tsx`). A change to the panel or its backend reaches both by building.
  Allow access runs `pkexec` (`desktop/bridge.py`, `ALLOW`); its tests use a stand-in password window, not the system's.
- Build the window: `decky/build.sh` once, then `desktop/build.sh`. It runs the bridge tests and writes
  `desktop/out/clipper-gamepad-<version>-x86_64.AppImage`; Electron and the AppImage runtime are pinned by checksum.
- Test the built window off screen, without a keyboard: `node desktop/tests/window.mjs` (needs strace, kwin_wayland and
  dbus-run-session).
- Tests of the command-line tool: `python3 -m unittest discover -s tools -p 'test_*.py'`.
- Many tests skip without a device backup of the keyboard, which is not part of the public source
  ([repository](https://github.com/duartebmarques/clipper-gamepad)): at 0.3.0, 260 of 343 tool tests and 55 of 98 Decky tests skipped there.
  A pass with skips does not cover what was skipped.
- Release tests: `python3 -m unittest discover -s release/tests -p 'test_*.py'`.
- Problems and questions: the [Issues page](https://github.com/duartebmarques/clipper-gamepad/issues).
- Decision records: `docs/decisions.md`. Protocol notes: `docs/protocol.md`.
