# Developing Clipper Gamepad

Looking for the downloads? See the [main README](README.md) or the [Releases page](https://github.com/duartebmarques/clipper-gamepad/releases).

For people who build or change the project from its [source repository](https://github.com/duartebmarques/clipper-gamepad). The downloads do not contain
these files.

- Both downloads, `SHA256SUMS` and the release notes come from one command:

      python3 release/release.py build 0.3.2

  It needs Node.js (for the Decky plugin) and python3. It checks a clean commit, runs the tests, and
  writes the output to `dist/0.3.2/`.
- The command-line script is `tools/gamepad.py` in the source repository; the Linux download holds it
  as `gamepad.py`, beside `layouts/`.
- The Decky plugin's build, tests and preview screenshots are in `decky/DEVELOPING.md`.
- Tests of the command-line tool: `python3 -m unittest discover -s tools -p 'test_*.py'`.
- Many tests skip without a device backup of the keyboard, which is not part of the public source
  ([repository](https://github.com/duartebmarques/clipper-gamepad)): at 0.3.0, 260 of 343 tool tests and 55 of 98 Decky tests skipped there.
  A pass with skips does not cover what was skipped.
- Release tests: `python3 -m unittest discover -s release/tests -p 'test_*.py'`.
- Problems and questions: the [Issues page](https://github.com/duartebmarques/clipper-gamepad/issues).
- Decision records: `docs/decisions.md`. Protocol notes: `docs/protocol.md`.
