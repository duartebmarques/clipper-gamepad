# Protocol notes (Clipper Pro Mini 60 HE, 1b1c:2b31, firmware 2.0.70)

Looking for the downloads? See the main README.md.

Our own summary of what the tool relies on. Tags: observed = seen on the device; inferred = not
confirmed; derived = follows from what was observed. Multi-byte numbers are little-endian.

## How this was learned
- Message formats and property names came from reading the JavaScript of Corsair's Web Hub (its browser
  configurator), read in code on 12 December 2026. Corsair's code is not reproduced here.
- Everything marked observed was checked on the keyboard by sending requests and reading replies, on
  12 December 2026 and earlier, with one keyboard and firmware 2.0.70.
- Gamepad mode and the gamepad control codes were not named in the Web Hub code we read; they were
  found by testing on the keyboard.

## Interfaces and framing (observed)
- Commands go to the vendor HID interface with usage page 0xFF42, usage 1 (USB interface 2);
  notifications arrive on usage page 0xFF42, usage 2 (interface 3).
- A request is 64 bytes: `[device 00][01][session id][command][data...]`, zero-padded. On Linux
  hidraw it is written with a leading report id `00` (65 bytes).
- A reply is `[device][error][session id][command][status][data...]`. error 0x0f = no or expired
  session. status 0 = success; 1 bad argument, 3 invalid state, 4 command unsupported,
  5 property unsupported.

## Session (observed)
- Start: command 0x1B, data `01 r0 r1 r2 r3 00` (4 random bytes, sent with session id 0). The reply
  echoes the random bytes at 5..8; byte 9 is the session id to use from then on.
- Stop: command 0x1B, data `02 00 00 00 00 <sid>`. A ping is command 0x12 without data.

## Properties (observed)
- GET = command 0x02 with property id (2 bytes); the value starts at reply byte 5.
- SET = command 0x01 with property id (2 bytes) and a 4-byte value.
- 0x0003 operating mode: 1 = self operated, 2 = host controlled (used around writes).
  Other values switch to bootloader modes: never set them.
- 0x006e active profile index (0-based). Setting it changes the reported index but does not load
  the profile; use Fn+Q..T instead.
- 0x011a gamepad mode: 0 = off (USB 1b1c:2b31). 1 = on: an XInput controller (re-enumerates as 1b1c:2b53), keys
  without a gamepad assignment go silent. 9 = on as XInput with the other keys typing (the tool's setting; observed on
  the one keyboard on 2026-12-22, see docs/decisions.md, record 17). 2 and 10 keep 2b31 with a plain HID gamepad; not used. At 10 with Web Hub closed, a gamepad with sticks and buttons was
  seen on a profile; with Web Hub open the keyboard served no profile (seen once; cause not known). The bit meanings are read in firmware 2.0.70
  (agent/research/firmware-2.0.70.md): bit 2 and bit 3 decide whether keys with / without a gamepad assignment keep
  their normal output; this matches the observed values 1 and 9 [inf for the bits as such].
  It is global, not per profile, and persists across replugging. Profile files do not carry it.

## Game Mode (Fn+G) and polling rate
The keyboard's own Game Mode, not Steam's. All of these are keyboard-wide properties, not part of a profile [derived].
"Name" below: what the property is, from the getter or setter in Web Hub's code (read in code); what it does is tagged.

| id | name | what is known (firmware 2.0.70, one keyboard) |
|---|---|---|
| 0x00e1 | Game Mode on | read 0 with Game Mode off [observed]; Web Hub writes it together with 0x00ef (read in code) |
| 0x00fa | Game Mode actuation override | 1 = factory. At 1 the gamepad layouts respond badly while Game Mode is on, at 0 they work, also at 8000 Hz [observed]. That Game Mode then uses its own press depth instead of each profile's [inferred]. The tool writes it |
| 0x00ec | Game Mode rapid-trigger override | Game Mode's remembered Rapid Trigger state [derived]: it read 0 after Fn+Tab in Game Mode; written 1 with Game Mode off, Fn+G then lit Tab; written 0 with Game Mode on, Tab went unlit at once [observed]. The tool writes it |
| 0x00e3 | Game Mode lighting override | read 1; with it off the lighting is left alone [observed]. Not touched by the tool |
| 0x00eb | Game Mode Win-lock override | read 1; with it off the Win key is left alone [observed]. Not touched |
| 0x00e5 | Game Mode USB polling rate | read 7 [observed]; used only when 0x00ef is on [inferred]. Not touched |
| 0x00ef | Game Mode polling-rate override | read 1 [observed]. Not touched |
| 0x0001 | USB polling rate | enum 1 = 125 Hz to 7 = 8000 Hz. Keyboard-wide and covers the gamepad interface: all five interfaces changed bInterval together [observed]. Not touched |

- 0x00fa and 0x00ec: GET returns one byte; SET is accepted in self-operated mode with gamepad mode on, without a
  reconnect [observed]. Which values the tool writes and when: docs/decisions.md, record 21.
- Rapid Trigger on makes an analog key's release jump straight to off instead of following the key [observed].
- The G key stays red in Game Mode. No switch for it was found (0x007e to 0x0081 tried, no effect) [observed].

## Files (observed)
- Read: open (0x0D, `00 <id>`), describe (0x09, `00`; length = 4 bytes at reply byte 7), read
  (0x08, `00`; 59 data bytes from reply byte 5) until the length is reached, unbind (0x05, `01 00`).
- Write: open (or create with 0x0B `<id>` if the open fails, then open), begin (0x06, `00 <len 4B>`
  + first 55 bytes), continue (0x07, `00` + next 59 bytes), unbind. Writing replaces the file.
- Delete: 0x0C `<id>`. A failing open means the file does not exist.
- File 15 = profiles list: `[2B header][2B count][count x 2B profile file id]`.
- A profile file holds file ids: assignment map at offset 6, key-mapping file at offset 14 (and
  others, e.g. the lighting list at offset 12 and actuation); bytes 2..5 are a change cookie (the time of the change).

## Key assignments (observed)
- Assignments are per profile. Only the Fn+Q..T profile keys load another profile.
- Remap file: `6e 07 | type | 00 00 | 00 00 00 | code (2B)`; type 5 = gamepad control (code LE16);
  type 1 = keyboard key: bytes 8-9 are `01 <HID usage>` (a count, then the usage), for example
  `6e 07 01 00 00 00 00 00 01 04` = a; the user's file 28046 = `... 01 52` = Up (observed). The type 1
  files the tool writes for one key have exactly this form, with count 1. Modifier keys are written as HID usage
  0xE0-0xE6 (LCtrl 0xE0, LShift 0xE1, LAlt 0xE2, Win 0xE3, RCtrl 0xE4, RShift 0xE5, RAlt 0xE6); Web Hub turns
  its own key codes 105-111 into these (read in its code); that the keyboard sends them as modifiers was
  observed for left Shift, left Ctrl, left Alt and right Alt with a recorder, 2026-12-13. Right Shift as a
  plain modifier was not seen.
- Type 1 with two keys (a layout's `keys:lctrl+2`, left Alt on both layouts since 2026-12-22): the count is 2 and both
  usages follow, the modifier first: `6e 07 01 00 00 00 00 00 02 e0 1f` = left Ctrl + 2 (11 bytes). Seen on the keyboard
  (22 December 2026, one recorded run): both keys arrived from left Alt. Whether the keyboard releases both at each use
  beyond that run is not checked, and whether Steam opens its Quick Access menu on it is untested.
- Type 1 assignments type in gamepad mode (observed with a recorder, 2026-12-13): with the mode on, a key
  with its normal function sends nothing, while a key with a type 1 assignment sends the key. An
  assignment file is shared by id: any number of keys, in one profile or in several, may name the same remap
  file (observed: two keys in one profile, and one set of files used by four profiles). The tool keeps
  those it shares in 31000-31127, one per key code.
- Assignment map (version 3): `75 00 00 00`, then per key `[key index][n]` followed by n actions of
  10 bytes `[flag 2B][remap file id 2B][options 4B][delay 2B]`. Options 0x41 = act on press, stop
  on release. Flag 0 = the key's own press; flag 1 (FN) = the action when Fn is held. A typing profile's
  map is 4 + 61 x 2 + 86 x 10 = 986 bytes (a plain entry per key, plus the 25 Fn entries).
- FN-flag entries (observed, 2026-12-13): an action with flag 1 and a type 1 file sends its key when Fn is
  held with that key, also in gamepad mode (F1 and F5 first, then F1-F12, Delete, Page Up and Down and the
  four arrows with a recorder). The key-mapping byte of such a key has bit 1 (the FN function) cleared, as
  Web Hub's writer does (read in its code); bit 0 is cleared by the plain assignment.
- Switched-off keys (2026-12-22, docs/decisions.md record 17): on the two layout profiles `setup` clears bit 0 of each key-mapping
  byte of a key with no gamepad function (not the Fn key, not keys without a keyboard code), leaving bit 1 (Fn) as
  it is. Seen on the keyboard (22 December 2026, one recorded run): Z, T and E, with bit 0 clear and no assignment, sent nothing at value 9.
- Key-mapping file: 2 header bytes, then one byte per key index; bit 0 = the key's normal function.
  An assigned key has bit 0 cleared. 0 = no such key.
- Key index = HID usage id for the main block (a-z 4-29, 1-9 and 0 30-39, enter 40, esc 41,
  backspace 42, tab 43, space 44, ... capslock 57).
- Write order of a change, in host-controlled mode (since 8e2ee62; run only against a stand-in keyboard,
  not on the real keyboard): new files and the new map first, then the profile file with the new map id (the
  pointer, read back), then the key-mapping file, the actuation file, then a new cookie in the profile file,
  then the deletes of files nothing names any more. Before the first write the tool keeps a record of the
  run on the computer; it deletes it after the last readback.

## Gamepad control codes (observed with the Linux xpad driver)

| code | control | code | control |
|---|---|---|---|
| 0 | A | 13 | d-pad down |
| 1 | B | 14 | left stick click |
| 2 | X | 15 | right stick click |
| 3 | Y | 16 | left stick left (analog) |
| 4 | Back | 17 | left stick right (analog) |
| 5 | Start | 18 | left stick up (analog) |
| 6 | LB | 19 | left stick down (analog) |
| 7 | RB | 20 | right stick left (analog) |
| 8 | left trigger (analog 0-255) | 21 | right stick right (analog) |
| 9 | right trigger (analog 0-255) | 22 | right stick up (analog) |
| 10 | d-pad left | 23 | right stick down (analog) |
| 11 | d-pad right | 24 | Guide |
| 12 | d-pad up | 25-27 | no output |

Key depth drives the analog value smoothly from the actuation point to full press.
The analog output starts at the key's primary actuation point (profile file offset 24 names that
file: 3 header bytes (byte 2 = the entry count in the files seen), then `[key index][flags][distance in 0.1 mm]` per key;
the keyboard's own default lists 68 keys, Web Hub writes 62 when a distance is changed there (27 December 2026);
observed 2026-12-13: 2.0 mm wasted the first half of the travel, 0.2 mm used all of it, by the user's
account of a test on W, A, S and D; a pad log cannot show the depth). The allowed range is 0.2-3.8 mm (inferred from our notes, not tested). 
`apply` writes 0.2 mm (byte value 2) for the keys mapped to analog controls and
changes no other byte; `restore` writes the backed-up file back (restore run only on a simulated keyboard
so far). The two properties next to gamepad mode, 0x011c and 0x0120 (both 45), were set to 0, 45 and 90
with no effect on where the output starts (the user's observation); what they do is not known, and the
tool does not write them.

## Fn layer in gamepad mode (observed 2026-12-13, one keyboard)
- The Fn profile keys (Fn+Q..T) still switch the profile with the mode on, and property 0x006e follows.
- Fn combinations that send a key come from the keyboard's firmware; Corsair's manual lists them (F1-F12 on
  Fn+1..=, Delete on Fn+Backspace, Insert, Scroll Lock, Print Screen, Home, End, Page Up, Page Down, the
  backtick, four arrows on Fn+Right Alt, Menu, Right Shift, Right Ctrl). Five rows were read only in
  search snippets (Page Down, the four arrows) and then seen working through the tool's FN-flag entries.
- Consumer keys (mute, volume) kept working on a typing profile (recorder).
- Not confirmed in gamepad mode: right Shift as a plain modifier, the brightness keys (Fn+N, Fn+M), the
  lighting keys, and the firmware functions (Rapid Trigger, FlashTap, actuation changes).
- No Fn lock, double-tap or toggle was found in the manual (pages were truncated; not proof).

## File ids the tool uses
- 28100-28149: `apply` layouts. 31000-31127: `typing` (shared keyboard-key files and one map per typing
  profile). Outside them the tool rewrites only a chosen profile's profile file, key-mapping file and (with
  `apply`) actuation file; putting a profile back also writes its original assignment map where that differs. Of the
  profile file it sets bytes 2-7 only (cookie, map id), also when it puts a backup back (since 2026-12-22; run only
  against a stand-in keyboard); one an interrupted write cut off comes from the backup, with the present lighting list id.
  The files a profile's lighting names (list id at offset 12: `69 6c`, count LE16, then `[flags][0][effect file id]` per
  layer) are never written or deleted, whatever their id. Web Hub allocates the lowest free id from 28000 upward (read in its code), so a
  high range is reached last.
- Without the tool's data folder (backup and record files), a profile that carries a layout is still recognised from the
  keyboard. `setup` sets its analog keys to 0.2 mm whatever they are at, after the profile is saved as found, so
  `reset` can return the distances of that copy (docs/decisions.md, record 24). `reset` of an earlier test
  version's typing setup (31000-31127) without a backup takes those files off and makes the profile type again (see
  docs/decisions.md, record 18).

## Web Hub and gamepad mode (read in code 2026-12-13; device 2026-12-22)
- Web Hub's device list has no entry for 1b1c:2b53 (the keyboard in gamepad mode): turn the mode off first
  (`gamepad.py webhub`, or the panel's button).
- Its writer sets key-mapping bytes to its own values; after using it, run `setup` again.
- Observed 2026-12-22 on the one keyboard: with the mode off (value 0) Web Hub works as normal, and `setup` after `webhub` switched the mode on again (seen from the command line). The user reported on
  2026-12-13 that it was "no longer usable" while the setup was active; the 2026-12-22 tests were with the mode off.

## Not found
- Type 4 (internal function) remap codes known to us are only DPI cycle and profile cycle; none
  toggles gamepad mode.
