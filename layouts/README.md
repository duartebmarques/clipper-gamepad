# Layouts

Downloads: see the [main README](../README.md).

A layout is a JSON object that maps keyboard keys to gamepad controls:

```json
{"w": "rt", "s": "lt", "a": "ls_left", "d": "ls_right"}
```

- Keys: `a`-`z`, `0`-`9`, `enter esc backspace tab space minus equal lbracket rbracket backslash
  semicolon apostrophe grave comma period slash capslock menu lctrl lshift lalt lwin rctrl rshift ralt`.
- Controls (`back` is the button Steam calls Select): `a b x y back start lb rb lt rt dpad_left dpad_right dpad_up dpad_down ls_click rs_click
  ls_left ls_right ls_up ls_down rs_left rs_right rs_up rs_down guide`.
- Keyboard keys: a key may instead send a keyboard key, written `key:<name>` (any key name above,
  or `up down left right`), e.g. `"b": "key:a"`. Keys sending the same keyboard key share one file.
- Keyboard shortcuts: a key may send one modifier and one other key together, written `keys:<modifier>+<key>` with
  exactly these two names (modifiers: `lctrl lshift lalt lwin rctrl rshift ralt`), e.g. `"lalt": "keys:lctrl+2"`.
  It is on/off, not analog. Seen on the keyboard (22 December 2026, one recorded run): left Alt sent Ctrl and 2 with it.
  Whether Steam opens Quick Access on it is not yet tested.
- Triggers (`lt`, `rt`) and stick directions (`ls_*`, `rs_*`) are analog: how far the key is pressed
  sets the value. Buttons and the d-pad are on/off.
- Several keys may drive the same control (they share one file); a key may appear only once. At most 49 keys.
- Applying a layout merges: keys not in it keep their existing assignments, and assignments are per
  profile. In gamepad mode, a key without a gamepad function keeps typing on a profile without a layout.
  On the two layout profiles, `setup` switches such keys off (see docs/decisions.md).
- Actuation: keys mapped to analog controls (`lt`, `rt`, `ls_*`, `rs_*`) get an actuation point of 0.2 mm
  when the layout is applied, because the analog value starts at the actuation point; `restore` puts the
  file back. A distance you set for such a key later, in other software, is kept by `setup`.
- For developers: a change of `standard.json` or `racing.json` needs a matching entry in `EARLIER` in `gamepad.py`, so
  that a keyboard already set up gets the change on the same profiles.
- `python3 gamepad.py keys` prints both lists. Unknown names are refused.

Two layouts ship; the decisions behind them are in docs/decisions.md. They are the same except W and S. `setup` applies both.

| Keys | Standard | Racing |
|---|---|---|
| W, S | left stick up, down | right trigger (throttle), left trigger (brake) |
| A, D | left stick left, right | same |
| I J K L | right stick up, left, down, right | same |
| Caps Lock, ; | left trigger, right trigger | same |
| Space or Enter, Backspace | A, B | same |
| R, F, C | Y, X, B | same |
| Q, O | left, right bumper | same |
| X, M | left, right stick click | same |
| Tab, Esc | Select, Start | same |
| right Shift, right Alt, Menu, right Ctrl | d-pad up, left, down, right | same |
| left Win | Guide (Steam button) | same |
| left Alt | the keyboard shortcut left Ctrl + 2, for Steam's Quick Access menu in Gaming Mode (sent on the keyboard in one recorded run; Steam's reaction not yet tested) | same |

On these two profiles, `setup` switches off every key without a gamepad function, so it does nothing there unless you
assigned it yourself. In one recorded run (22 December 2026) Z, T and E sent nothing; the other switched-off keys were
not recorded. Ten keys are analog (W A S D I J K L, Caps Lock, ;).
