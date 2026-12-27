# Decisions

Looking for the downloads? See the main README.md.

Each record: status, context, decision, options considered, consequences, and what would reopen it.
Newer records are added at the end; a replaced record is marked superseded, not deleted.
## 1. Release 1 ships two downloads: Steam Deck plugin and Linux command line
- Status: accepted (owner decision, 2026-12-12); extended by record 23 (a third download, 2026-12-26)
- Context: the project was a Decky plugin only. The user wants the Decky plugin to be one option, and
  the tool to work on Linux without Decky.
- Decision: release 1 has `clipper-gamepad-decky-<version>.zip` (prebuilt, no Node.js needed for the
  user) and `clipper-gamepad-linux-<version>.tar.gz` (the command-line tool, python3 standard library
  only), with `SHA256SUMS` and release notes. One command, `release/release.py build <version>`, makes
  them all from a clean checkout.
- Options considered: Decky plugin only (rejected: not what the user asked for); Decky plus Linux
  command line (chosen); the same plus Windows in release 1 (rejected: no test yet, zero priority).
- Consequences: the README starts with a "choose your setup" table. The Decky zip is no longer built
  by the user.
- Reopen when: the Decky plugin is submitted to the Decky store (the user has not decided; later if
  simple), or a Windows package is added.

## 2. Windows is not in release 1; if it comes later it stays Python
- Status: accepted (owner decision, 2026-12-12)
- Context: Windows needs a feasibility test on a real Windows machine. Only a virtual machine exists.
- Decision: the public text says "Windows is not supported yet" and claims nothing more. No Windows
  code is in release 1. A later Windows package is a zip that runs the same Python code, with no .exe.
- Options considered: Windows in release 1 (rejected: untested, and it would hold back the other two
  downloads); a single .exe (rejected by the user: Python zip instead).
- Consequences: the public title and wording say "Linux and Steam Deck" until a Windows test passes.
- Reopen when: a test on a real Windows PC with the keyboard passes (with and without the Corsair
  software running).

## 3. Operating-system calls live behind one platform layer
- Status: accepted (the project's design review, 2026-12-12)
- Context: the tool reached the system (keyboard files, desktop entries, data folder) directly through
  Linux paths.
- Decision: all system calls go through `tools/osplat.py` and the per-system module
  (`tools/osplat_linux.py`). On a system without a module the tool prints one line,
  "not supported on this system yet". Only the keyboard transport in `tools/bragi_proto.py` writes to
  the keyboard.
- Options considered: a separate script per system (rejected: the device safety whitelist would be
  copied), keeping the Linux calls in the tool (rejected: blocks a later Windows module).
- Consequences: a second system needs one new module and no change to the device protocol code.
- Reopen when: a second system is implemented, or the device writer changes.

## 4. Public wording: "Linux and Steam Deck", with the limits stated
- Status: accepted (owner decision, 2026-12-12)
- Decision: public text says "Linux and Steam Deck", "not affiliated with Corsair", "tested on one
  keyboard and one firmware", and invites issues. The title no longer says "on Linux". No claim goes
  beyond what was run.
- Consequences: every download's text names the limit, and says which steps ran on the real keyboard.
  The Decky plugin is described as not yet run inside Steam on a Steam Deck.
- Reopen when: more keyboards or firmware versions are tested, or Windows passes.

## 5. Plain failure lines on the command line
- Status: accepted (the project's product review, 2026-12-12)
- Decision: every command prints one line, `gamepad: OK ...` or `gamepad: FAIL <reason>`, and exits 0
  or 1. Three common causes have plain reasons: "keyboard not found", "the keyboard is busy with
  another program; try again", and "cannot open the keyboard (permission denied)", which names the udev
  rule. `--version` prints the version. Other errors print the exception type and message.
- Options considered: stack traces for every error (rejected: unreadable for a newcomer).
- Consequences: a test pins each line; the Decky panel maps the busy case to the same text.
- Reopen when: a new common failure needs its own line.

## 6. Gaming layout on profile 2, typing on profile 1
- Status: accepted; reopened and extended 2026-12-13 (see record 11, which supersedes the consequence below)
- Context: gamepad mode is global, but assignments are per profile and the profile is chosen with Fn+Q..T.
- Decision: profile 1 stays clean for typing; the racing layout lives on profile 2.
- Consequences: with gamepad mode on, profile 1 sends no typing either; turn the mode off to type.
  (Reopened: the user found this unusable, because it makes profile switching useless for writing. Record 11
  gives the other profiles their own typing setup, so the mode can stay on. The layout still lives on one
  profile, 2 by default.)
- Reopen when: a way to switch the mode from the keyboard is found.

## 7. Merge, do not overwrite
- Note (2026-12-13): the rule stays; `setup` runs it behind the one button, so the panel has no Apply button (record 14).
- Status: accepted
- Decision: `apply` keeps the profile's existing assignments for keys outside the layout and writes a
  new map in the tool's own file range. The user's files are never overwritten. A backup is required
  first, and `restore` undoes it.
- Options considered: replacing the whole profile map (rejected: destroys the user's other remaps).
- Consequences: a backup is a precondition of `apply`; the panel disables Apply until one exists.
- Reopen when: the file format of the profile changes.

## 8. File ids 28100-28149 and 31000-31127 belong to the tool
- Status: accepted; reopened 2026-12-13 and widened with the second range (record 11; design step S3, whose
  evidence is the typing runs on profiles 1, 3, 4 and 5 on 2026-12-13); the actuation file part is record 12
- Decision: the tool creates and deletes files only in these id ranges: 28100-28149 for `apply`
  layouts, 31000-31127 for `typing` (keyboard-key remap files shared by every typing profile, one per
  key code, and one assignment map per typing profile; a shared file is deleted only when no profile
  names it any more). Outside them, it rewrites
  exactly three existing files of the chosen profile (all in 28000-28099): its profile file and its
  key-mapping file, so that the profile points at the tool's assignment files, and its primary
  actuation file (the id at profile offset 24), only when the layout maps a key to an analog control:
  those keys' distance bytes become 0.2 mm, because the analog value starts at the actuation point;
  every other byte stays. Each is allowed by name for that one operation and verified after writing;
  `apply` needs a backup holding all three, and `restore` writes their backed-up contents back.
  A missing actuation file or key is skipped and named, never created. Nothing else on the
  keyboard can be written.
- Consequences: both ranges are fixed in the code; the README names what `apply` and `restore`
  rewrite.
- Reopen when: the range is needed for something else.

## 9. No keyboard-only toggle for gamepad mode
- Status: accepted (open to revisit); reopened 2026-12-13: still true, but no longer needed for the main
  use (record 11)
- Note (2026-12-22): stale in one point. The Decky panel has no mode switch (its buttons are Set up, Change, Use
  Corsair Web Hub and Put back). The mode is set to value 9 by `setup` or `on`, and `webhub` switches it off for
  Web Hub (record 17). Still true: no keyboard-only switch was found.
- Context: profile properties do not carry the gamepad-mode property, and the only internal functions
  known (type 4) are DPI cycle and profile cycle. Setting the active-profile property does not load
  a profile.
- Decision: the mode is switched only by software: `on`, `off`, `toggle`, or the desktop shortcut or
  the Decky switch.
- Consequences: a desktop or Steam shortcut is needed for quick switching of the mode. Since 2026-12-13
  the intended setup leaves the mode on and switches between typing and gamepad with the Fn profile keys
  alone, so quick switching of the mode is rarely needed. `off` stays the recovery path (it is one setting
  and touches no profile) and the first step before Corsair's Web Hub.
- Reopen when: a keyboard-only way to switch the mode is found (no double-tap Fn toggle or Fn lock was found
  in Corsair's manual, from pages that were truncated, so that is not proof).

## 10. Public texts tell the whole story, including what was seen of Corsair's software
- Status: accepted (owner decision, 2026-12-12)
- Context: the public texts said nothing about Corsair's own software or how the mode was found. The
  owner wants them completely honest about why the project exists and how it works.
- Decision: the front page, the release notes and the Steam Deck plugin's README say what the owner
  wanted, what was tried with Corsair's iCUE and Web Hub and what was seen, how the mode was found, and
  what the tool writes to the keyboard. Each claim about Corsair's software or the firmware is stated only
  as far as it was observed: seen on the keyboard or software (with the date), read in Web Hub's code,
  or not known. Where the notes do not say, the texts say so. "Hidden" is accepted wording. The texts say
  plainly that the project is free (MIT) and uses no network, and keep "not affiliated with Corsair".
  No blame is placed on Corsair.
- Options considered: keep the earlier silence (rejected by the owner); a neutral name for the mode with
  no account of the tests (rejected: not complete).
- Consequences: each new claim about Corsair's software needs a dated basis before it is written. The
  account is kept to what the tests showed; when a test is repeated on another keyboard or firmware, the
  texts change with it.
- Reopen when: the owner changes the ruling, or a claim in the texts is shown to be wrong.

## 11. Gamepad mode stays on; typing profiles get explicit keyboard assignments
- Note (2026-12-13): the decision stays; its user-facing steps (run `typing`, then turn the mode on) are replaced by `setup` (record 14).
- Note (2026-12-22): in part superseded by record 17. `setup` no longer writes the typing setup: gamepad mode 9 keeps
  the other keys typing without it. A typing setup already on a profile stays until `reset`.
- Status: accepted (owner ruling, 2026-12-13, taken in the project's design); evidence below; the full setup
  has not yet been seen in one session
- Context: gamepad mode mutes the normal function of every key on every profile (the user, 2026-12-13: the
  mode was applying on the whole keyboard, so writing needed the mode off). An explicit keyboard assignment
  (remap type 1) does type in gamepad mode (observed with an event recorder, 2026-12-13, profile 3: letters,
  Shift and Ctrl chords, Caps Lock, up to 9 keys held at once). The Fn profile keys keep working in gamepad
  mode (observed: status followed the switch from profile 2 back to 3).
- Decision: the mode stays on. One profile carries the gamepad layout (`apply`); every other profile gets
  `gamepad.py typing`: each of its keys (61 on the tested keyboard) is assigned its own key, plus the 25
  factory Fn combinations that send keys (F1-F12, Delete, Insert, Home, End, Page Up and Down, Print Screen,
  Scroll Lock, the backtick, four arrows; from Corsair's manual, then seen working on the device), because
  assigning a key clears its built-in Fn bit. Without `--profile` it covers every profile that has no gamepad layout. The tool makes
  a backup of each profile itself, keeps the user's own assignments (theirs win), shares one file per key
  across all typing profiles (range 31000-31127, record 8), and `restore --profile N` undoes it. Firmware
  functions (profile keys, Rapid Trigger, FlashTap, brightness, media) are not assigned.
- Options considered: a program that follows the active profile and turns the mode on and off (rejected as the
  main way: it needs a program running, and each flip re-enumerates the USB device; kept as a fallback in the
  design); a keyboard-only switch of the mode (none found, record 9); one backup-less profile rewrite
  (rejected: record 7).
- Consequences: the keyboard shows an Xbox-style controller all the time; Steam sees it all the time (its
  effect on the player order next to the Deck's own controls was not tested). A typing profile holds a
  986-byte assignment map and 86 shared files. Corsair's Web Hub does not know the keyboard in gamepad mode and
  rewrites key-mapping bytes: turn the mode off before using it, and run `typing` and `apply` again
  afterwards (README, "Corsair's Web Hub"). Open: right Shift as a plain modifier and the brightness and
  lighting Fn keys were not confirmed in gamepad mode; five of the 25 Fn rows were first read only in
  search snippets of the manual, but Delete, Page Down and the four arrows were then seen working; typing on
  profile 1 after the final setup was not recorded; the user reported that Web Hub "is no longer usable"
  while the setup is active (cause not examined); two writes failed when a second program polled the
  keyboard (so a write must not run next to another program).
- Reopen when: a keyboard-only way to switch the mode is found, a firmware update or Web Hub clears the
  assignments, the typing setup breaks a key or Fn function on another keyboard or firmware, or Steam
  trouble from the permanent controller shows up.

## 12. The analog value starts at the key's actuation point, so `apply` sets it to 0.2 mm
- Status: accepted (owner decision, 2026-12-13); `restore` of this file not yet run on the device
- Context: with the racing layout, the output started halfway down the keys (the user's report). The tool
  sets no deadzone. Two unnamed properties next to gamepad mode (0x011c, 0x0120, both 45) were tried at 0, 45
  and 90 (observed): they do not set where the output starts. Setting the keys' primary actuation point (the
  file at profile offset 24) from 2.0 mm to 0.2 mm for W, A, S and D made the output use the whole travel
  (the user: "that did the trick", 2026-12-13; the pad log cannot show the key depth).
- Decision: `apply` sets 0.2 mm for the keys mapped to analog controls (triggers and stick directions) in the
  profile's actuation file, changing only those distance bytes. The file is backed up with the profile and
  `restore` writes it back. A missing actuation file, a file shared with another profile, an unknown format
  or a key the file does not list is skipped and named, never created.
- Options considered: setting the two properties (rejected: no effect seen); a per-profile sensitivity curve
  file (format unknown, not tried); leaving it to the user's Steam settings (rejected: the dead zone is on the
  keyboard).
- Consequences: record 8 lists the file among those rewritten. With gamepad mode off, those keys keep 0.2 mm
  until `restore`, and what they send then has not been looked at. Not tested: whether a profile reload is
  needed, values between 0.2 and 2.0 mm, the reset-distance and Rapid Trigger files.
- Reopen when: a different actuation value suits a game better, or a keyboard-side curve is understood.

## 13. Writes survive interruptions: a marker, a fixed write order, unknown is not absent
- Note (2026-12-13): the decision stays; the user's repair steps (run the named command again, `restore`, `clear-interrupted`, the panel's Keep) are replaced by running `setup` or `reset` again (record 14).
- Status: accepted (design from the typing review, 2026-12-13); the new write order has run only against a
  stand-in keyboard, not on the real keyboard
- Context: `apply`, `typing` and `restore` write many files. A review found that a run cut off half-way (cable,
  killed process, another program such as Web Hub talking to the keyboard) could leave a profile pointing at a
  half-written map, and that a rerun could take that state as the "clean" backup or delete files another
  profile still names.
- Decision: (1) Before the first write the tool writes a marker file `pending-<profile file>.json` in
  `~/.local/share/clipper-gamepad/` and deletes it after the last readback. While it exists, `backup` is
  refused and the other commands use the backup the marker names, never a new one. (2) Write order: new files
  and the new map under free ids, the profile file's pointer (read back), the key-mapping file, the actuation
  file, a new change cookie, then deletes; so after a cut-off the profile points at whole files, except a
  keymap or actuation file that may be cut off, which is named. (3) A read with no clean answer is "unknown",
  never "does not exist": nothing is deleted or allocated on an unknown, and the command stops with a plain
  line. (4) A backup is used only when every file it lists is present and the profile's files are in it, else
  the next complete backup from before the tool's changes; with none, the command is refused and
  `clear-interrupted --profile N` keeps the profile as it is (deletes only the marker). (5) Before the first
  write: a busy check (other processes holding the keyboard's interface, other sessions' packets for 0.3 s,
  host-controlled mode not left by this tool) and a refusal if so, with nothing written. Host mode left on
  after a failure is recorded (`hostmode-left.json`) and put back first by the next run.
- Note (2026-12-22, built in the backend step of agent/review/typing-flag-backend-4.md, tested on the fake keyboard): `unfinished-run.json` in the data folder
  is written by `setup` and `reset` after their checks and before their first write, and deleted when the command
  finishes. It names which of the two began to write. `status` then reports the run as interrupted; the next `setup`
  finishes it, the next `reset` puts the keyboard back as it was (both named in the output and the panel). Without the
  data folder, the tool still recognises its own layouts on a profile, from the keyboard itself, and keeps such a profile
  without a copy from before (the backend's proposal; not confirmed by the owner); see record 18 for what `reset` can then undo.
- Options considered: no marker, rely on read-back (rejected: a rerun cannot tell its own half-done state
  from a clean one); one backup taken at any time (rejected: it would hold the tool's files); a lock between
  programs (not possible: Web Hub is not ours).
- Consequences: `status` prints `interrupted: ...`; the Decky panel shows a warning with one thing to press and
  cannot run `clear-interrupted` (command line only). A program run by another user that sends nothing during
  the checks is not seen before writing. Tested only against `tools/test_faults.py`'s fake keyboard (every step
  interrupted in several ways, then a rerun and a restore give the profile back byte for byte); assumed there, not
  observed: that the keyboard commits a short write and what status a missing file returns. Not run on the real keyboard.
- Reopen when: the keyboard shows other behaviour on a cut-off write, or a missing-file status is recorded
  that differs from the assumption.

## 14. One pick, one button: `setup` and `reset` are the way
- Note (2026-12-22): the "typing setup" on the other profiles, and the mode's on/off step built on it, are superseded
  by record 17. `setup` now switches the mode on as value 9 and writes no typing setup.
- Status: accepted (owner ruling, 2026-12-13); supersedes the user-facing parts of records 7, 11 and 13 and the
  panel and README steps built on them (guide steps, per-profile Back up, Apply, Restore, Keep, "Make the other
  profiles type")
- Context: the owner (2026-12-13): "The idea with the plugin is to be as simple and straightforward as possible.
  ... The user simply picks the profile to turn into a gamepad, and after picking the profile and clicking one
  button, automatically the plugin sets that profile as gamepad and guarantees all other profiles still
  work/type the same (any needed backups and conversions are automatic and transparent/invisible to user)."
  The panel and texts had grown into a multi-step journey.
- Decision: the user picks a profile and presses one button (panel: **Make profile N the gamepad**; command
  line: `gamepad.py setup --profile N`). That one action makes the profile the gamepad, gives every other
  profile the typing setup and switches gamepad mode on; backups and conversions are made by themselves. One
  small second action puts everything back (**Put the keyboard back as it was**; `gamepad.py reset`). Both can
  be run again at any time. Nothing else is shown up front, and the public texts describe only these.
- Options considered: keep the step-by-step panel with a guide (rejected by the owner: over-engineered); one
  button with no way back (rejected: the texts promise a way back).
- Consequences: the safety machinery of records 7, 8, 12 and 13 (backup first, own file ranges, write order,
  markers, unknown is not absent) stays, behind the action, unchanged in rule. The single-step commands
  (`backup`, `apply`, `typing`, `restore`, `on`, `off`, `clear-interrupted`) stay in the terminal, no longer the
  documented way. Cases the panel cannot let the user resolve end in a plain sentence naming `setup` or
  `reset`. `reset` keeps the backup folders. Device test status (13 December 2026): `setup` was run on the real keyboard from the command line, on a keyboard set up earlier that day with one profile put back to its original first. It completed, and typing on two typing profiles (letters, both Shift keys), the analog values on the gamepad profile and the Fn switch between them were recorded. Not yet run on a real keyboard: `reset`, `setup` on a keyboard that was never set up, and the plugin's button. The panel has not been seen inside Steam in this form.
- Reopen when: a device test shows `setup` or `reset` leaving a profile different from what the tests expect,
  or the owner wants options back.

## 15. Two layouts, Standard and Racing, on the first two profiles free of the user's own key settings
- Status: accepted (owner's requests and corrections of 2026-12-13; design agent/research/design-layouts.md); the
  keys of LT, RB and L3 are superseded by record 16; supersedes record 6's default profile (2) and record 14's pick of one profile
- Note (2026-12-22, decided: explained to the owner with a concrete case, who answered "Ok"): after `setup --racing none`,
  a plain `setup` keeps Racing off; it names the free profile, and `setup --racing M` (or the panel's Change) adds it.
  The owner's choice of none stays until the owner changes it.
- Context: the owner played Wreckfest with the racing layout and asked for a standard controller layout beside it,
  for a critical look at the old racing layout (its d-pad on 1-2-3-4 was a line, not a cross), and for the tool to
  find the profiles itself: "automatically detect the first two profile slots without any kind of key
  customizations ... (with option to manually change)"; and: "Actuation does count as key customization though."
- Decision: two shipped layouts that share one map and differ in two keys. Standard: W A S D left stick, I J K L
  right stick, left Shift LT and ; RT (under the pinkies, which stay on the keys while both sticks are held),
  Space and Enter A, Backspace B, R / F / C Y / X / B (stacked under the left index), Q / E LB / RB, left Ctrl / M
  L3 / R3, Tab / Esc Back / Start, left Win Guide, right Shift / right Alt / Menu / right Ctrl the d-pad (a real
  cross, the arrows printed on those keycaps). Racing: the same with W = RT (throttle) and S = LT (brake).
  Every other key sends nothing on these profiles (a resting hand hits nothing). Their files share content, so
  both fit the tool's 50 layout ids (record 8) with 27. `setup` puts Standard on the first profile of 2 to 5 that
  carries none of the user's own key settings and Racing on the next one; `setup --standard N --racing M|none`
  chooses instead, and that choice is kept until `reset`. (Since 27 December 2026 a setup after a `reset` first proposes
  the profiles the layouts were on: record 24.)
- What counts as the user's own key settings, judged from the profile as it was before this tool changed it (the
  newest backup from before, the one `reset` writes back; else the profile as it is): any assignment; a key whose
  normal function is switched off; any actuation, reset or rapid-trigger setting that differs from the keyboard's
  default (primary 2.0 mm, secondary 3.0 mm, resets 1.9 and 2.9 mm, rapid trigger off on every key). A file the
  tool cannot read or understand counts as the user's (never overwritten by error). Lighting never counts.
- Why not profile 1: the keyboard starts on it and new users type there; making it a gamepad would stop their
  typing at once. It is never proposed; it can still be chosen.
- Options considered: PC habits (R = X reload, face buttons spread) — rejected: no shape to learn; a face diamond
  right of the I J K L cross with triggers on E and U — rejected: the index fingers leave the sticks to fire; fixed
  profiles 2 and 3, or 3 and 4 — rejected by the owner (other users' profiles differ).
- Consequences: `--profile` of `setup` is gone (before 1.0). On the owner's keyboard the proposal is profiles 3
  and 4; profile 2 (the owner's own arrows) goes back to its original and types. Device tests D1 to D8 of the
  design are open (the Menu and right-hand keys as gamepad sources, shared files on two profiles, Win as Steam's
  Guide button, two keys on one trigger).
- Reopen when: a device test fails (fallbacks in the design: per-profile files, Win unbound, one key per trigger),
  or the owner answers the design's open questions otherwise.

## 16. The two hands mirror each other: LT on Caps Lock, RB on O, L3 on X
- Status: accepted (2026-12-21; the owner left the choice to better judgment after these questions); changes three keys of
  record 15, in both layouts
- Context: the owner on the layout of record 15: "why are those the choices for L3 and R3? Review each choice, think
  if they actually feel intuitive with some logic justification." and "why LT and RT not on same line/height either?
  Shouldn't you strive for some paralelism for better intuition?" LT on left Shift was a row below RT on ;. RB on E was
  under the left hand, on a controller it is under the right. L3 on left Ctrl needed the little finger that holds LT.
- Decision: each hand holds what it holds on a controller, at the same place around its stick keys. LT moves from left
  Shift to Caps Lock, RB from E to O, L3 from left Ctrl to X. So the triggers are on the home row, each just outside
  its stick keys (Caps Lock, ;); the bumpers on the row above, beside the up key (Q left of W, O right of I); the
  stick clicks on the row below the sticks (X under S, M under J and K). Left Shift, left Ctrl and E send nothing.
  Everything else stays, in Racing also W = RT and S = LT beside the Caps Lock and ; triggers.
- Options considered: L3 on left Alt (proposed first: a thumb key) — dropped: right Alt is the d-pad, so R3 could not mirror it; RB
  on both E and O — rejected: one bumper key per hand keeps the map and its picture clear.
- Consequences: Caps Lock is analog at 0.2 mm on the two layout profiles, left Shift is no longer. A keyboard already
  set up gets the change by pressing the setup button (or `setup`) again; the three old keys go back to their own
  actuation distance (simulated keyboard only). RB takes a finger off the right stick keys, as LB on Q does on the left.
  A profile that carries an earlier version's layout stays that layout's profile (2026-12-22), also when the user
  changed something on it since: an actuation distance and an assignment on a key outside the new layout are kept; a
  layout key the user gave another action refuses the press and the status asks for another profile. Racing is never
  replaced by Standard for want of a free profile. "Set up" means that a press writes nothing (simulated keyboard only).
  Not yet run on the real keyboard: Caps Lock as a gamepad key (analog, and without switching capitals) is untested.
- Reopen when: Caps Lock does not work as an analog key or still switches capitals on the real keyboard, or play shows
  that RB on O disturbs the right stick.

## 17. Gamepad mode is value 9: other keys keep typing; the layout profiles switch the rest off; Web Hub is a button
- Status: accepted (the user, 2026-12-22: "Proceed", and the wish that keys without a gamepad function do nothing on the
  two layout profiles); amends records 9, 11 and 14. Device tests T0 to T5 of agent/tasks/typing-flag.md passed on the
  one keyboard; the silent keys were seen in one recorded run after `setup` (22 December 2026).
- Note (2026-12-22): the message after `setup` on the way back from Web Hub says only that gamepad mode is on again and
  that the layouts are where they were; it no longer says that a profile moved when none did.
- Context: gamepad mode silenced every key without a gamepad assignment, so each other profile had to be rewritten with
  the typing setup (record 11). The firmware's property 0x011a takes flag bits above the mode (read in firmware 2.0.70,
  agent/research/firmware-2.0.70.md: bit 2 and bit 3 are the meaning inferred from the code, not seen). Corsair's Web
  Hub lists only the normal USB id 1b1c:2b31.
- Decision: gamepad mode is set by writing 0x011a = 9 (an Xbox-style controller; keys without a gamepad assignment keep
  their normal output). Profiles without a layout are not written. On the two layout profiles every key without a
  gamepad function is switched off (its key-mapping bit 0 is cleared; the Fn key and keys with no keyboard code are
  not touched; `reset` puts them back; the user's own assignments stay). Web Hub: `gamepad.py webhub` and the panel's
  "Use Corsair Web Hub" button switch the mode off; `setup` or `on` switches it on again. No separate mode switch in the
  panel.
- Options considered: the typing setup on each other profile (record 11: a rewrite of every profile, and Web Hub needs
  the mode off anyway); value 2 or 10 (a plain HID gamepad that keeps the normal USB id, so Web Hub would list it:
  rejected, see below); a Web Hub switch beside the main button (rejected: one button, record 14).
- Observed (2026-12-22, one keyboard): value 9 read back; profiles 1, 2 and 5 with their typing setup still on
  type, with Shift, Fn and the user's own keys; the plain profile 3 typed T, G, B and 1 with the mode on; Fn+Q to Fn+T switch profiles; T and G type after an unplug and replug;
  value 0 to 9 directly is accepted (USB id 1b1c:2b53). With the mode off Web Hub works (T4). Value 10: a complete HID
  gamepad on profile 3 (sticks, buttons); with Web Hub closed it served its profile (a clean test); with Web Hub open it served no profile (seen once; cause not known). Value 2 and 10 are not used.
- Consequences: `setup` writes only the two layout profiles and the switched-off keys on them; a typing setup from an
  earlier build stays until `reset`. Keys without a gamepad function type on every other profile; on the two layout
  profiles they are meant to do nothing. Seen after the setup run of 22 December 2026 (one recorded run): Z, T and E sent
  nothing on the Standard profile, Fn+1 gave F1, and Caps Lock and ; are analog triggers. Not yet run on the keyboard: the Fn+Q..T switch on a layout profile,
  the other Fn combinations on switched-off keys (the code leaves them alone; they were seen working only on profiles
  with the typing setup), and `reset` after it. Steam's reaction to the XInput controller was not tested with value 9.
- Reopen when: a switched-off key or an Fn combination on a layout profile still types or does not switch on the
  keyboard; Web Hub is found to list the gamepad mode's USB id; Steam trouble comes from the controller.

## 18. A layout profile with no backup is made to type again, and the message says so
- Status: accepted (the coordinator's decision on the reviewer's medium finding of 2026-12-22; built in 5be1de5 and 68eddb3, tested on the fake keyboard only)
- Context: `reset`, or a setup that takes a layout off a profile, could leave the profile's keys silent with no backup to restore from (agent/review/typing-flag-reviewer.md). A silent state could also be saved as the profile's original.
- Decision: such a profile gets its keys without an assignment of the user's switched on again, this tool's own files are removed, and the user's own assignments stay. A silent state is never kept as an original. Its analog distances cannot be restored (the original is unknown), so they stay at 0.2 mm, and the message says so. `reset` reports normal typing only when every profile types; otherwise it names the profiles that do not, or that could not be checked.
- Options considered: refuse the reset (rejected: the keyboard would stay silent with no way back, record 14); keep the silent state (rejected).
- Consequences: a message names what `reset` can and cannot undo. Not run on the keyboard: `reset` with this build.
- Changed 2026-12-27: what the next note says about the distances of analog keys no longer holds (record 24).
- Note (2026-12-22, backend 48fbfb1; tested on the fake keyboard only): without the tool's data folder, a layout profile's
  distances the user set are kept: a distance that is neither 0.2 mm nor the keyboard's default stays as it is. A
  distance that is at the default counts as lost, so it is written again, but the profile is saved as found first and
  `reset` returns it. `reset` of an earlier test version's typing setup (ids 31000-31127) without the data folder takes
  those files off and makes the profile type again, as above; the message says what is not exactly as before (the
  typing setup is taken off, the keys have their own functions again, and the user's own assignments stay). A second `reset` has nothing left to do. When nothing could be
  put back, the reason is named before the typing sentence.
- Reopen when: a reset on the keyboard leaves a layout profile silent, or the user needs the original analog distances back.

## 19. Left Alt sends Ctrl+2 on both layouts: a key for Steam's Quick Access menu
- Status: accepted (the user, 2026-12-22, asked for a single key that opens Quick Access); the Steam side is untested.
- Context: the layouts had no key for Steam's Quick Access menu in Gaming Mode. Ctrl+2 is assumed to be Steam's shortcut for it [inf, not checked in Steam].
- Decision: left Alt sends the two-key shortcut left Ctrl + 2 on both layouts: a type 1 remap with two key codes, one file shared by both layout profiles (`6e 07 01 00 00 00 00 00 02 e0 1f`). It is not analog. The picture labels it "Quick", and Tab is labelled "Select" (internal name `back`). A keyboard set up earlier is upgraded on the same profiles (EARLIER in `gamepad.py`).
- Options considered: a second Guide key (rejected: Guide is on the left Win key); a two-key form not seen on the keyboard before (chosen: the format is a count, then the codes; a count of 2 was seen working on 22 December 2026).
- Consequences: one recorded run showed both keys arriving from left Alt. Not seen: whether Steam opens Quick Access on it in Gaming Mode.
- Reopen when: Steam does not open Quick Access on Ctrl+2; then the key's shortcut in the layout file changes.

## 20. The tool never writes or deletes a lighting file; a put-back sets only a profile's cookie and map id
- Status: accepted (the coordinator's rule of 2026-12-22 for lighting, after the backend's review; extends record 8)
- Context: a profile's lighting list file (named at offset 12 of the profile file) can name effect files outside the tool's ranges, made on the keyboard by the user. Before this build a put-back could write back an old lighting id or an old profile name, and a setup could delete effect files inside the tool's ranges.
- Decision: a lighting list file and every lighting effect file are never written or deleted by this tool, whatever their id. A put-back sets only a profile file's cookie and map id; the lighting id, the name and the other fields stay as on the keyboard. If the old map id is now a lighting file, the profile is left as it is and named.
- Options considered: put the whole backed-up profile file back (rejected: it brings back an old lighting id and name); skip lighting only in `reset` (rejected: `restore` and `setup` had the same problem).
- Consequences: `restore` no longer brings back an old profile name or other profile fields this tool does not set. The firmware can blend several lighting layers on one profile (read in code); this tool does not use or check them and leaves them alone. Tested on the fake keyboard only.
- Reopen when: a lighting list file with an id inside the tool's ranges breaks the reads of `chain` or `tool_refs` (open, not tested), or the tool needs to change lighting.

## 21. Setup switches off the keyboard's own Game Mode press depth and Rapid Trigger; reset puts them back
- Status: accepted (the user, 2026-12-23, on the proposal that setup switch these off by itself: "yes, makes sense to
  consider that for the one-button setup automation", then "Proceed autonomously"; the details are the coordinator's).
  Extends record 14. "Game Mode" here is the keyboard's own (Fn+G), not Steam's Gaming Mode.
- Context: seen by the user on the one keyboard (firmware 2.0.70, 23 December 2026): with property 0x00fa on (the factory
  value) the gamepad layouts respond badly while Game Mode is on; with it off they work, also at an 8000 Hz polling rate.
  With Rapid Trigger on (Fn+Tab, or through Game Mode) releasing an analog key jumps straight to off instead of following
  the key. Game Mode keeps its own Rapid Trigger state (0x00ec): writing 1 lit Tab on entering Game Mode, writing 0
  unlit it at once. Inferred from Web Hub's code, not seen: that 0x00fa makes Game Mode apply its own press depth in
  place of each profile's.
- Decision: `setup` (and the panel's button) writes 0 to 0x00fa and 0x00ec where they are 1. It records the values it
  found in `game-mode.json` in the data folder before the first write, never replaces a recorded value, and `reset`
  ("Put the keyboard back as it was") writes them back and removes the record. A keyboard that is set up but has either
  at 1 reads "needs the button again". A failure to read or write them does not fail the setup: it is named. Nothing new
  to choose.
- Options considered: leave both to the user and only describe them (not chosen: the user agreed that the one button
  should do it); switch off Game Mode's lighting override (0x00e3) or Win-lock override (0x00eb), or set polling rates
  (not done: they are not part of the fault; the tool does not touch them).
- Consequences: both are keyboard-wide settings, so setup switches them off for every profile; that Game Mode on a
  typing profile then does not apply its own press depth either is expected, not checked (only gamepad profiles were
  tried). `reset` restores them. Rapid Trigger can be turned on again by hand (Fn+Tab), which also undoes the setup's
  write; the next setup switches it off again. The tool does not write any profile's Rapid Trigger setting, so it
  should stay off on a gamepad profile. Seen on the keyboard (23 December, from the command line): from 1 and 1, `setup`
  left both at 0 and a second setup changed nothing; the put-back step, run on its own, returned both to 1. The whole
  `reset` command around that step was run only against a simulated keyboard.
- Reopen when: the gamepad layouts still respond badly in Game Mode after setup, a firmware version treats these settings
  differently, or the user wants Game Mode's own press depth back on typing profiles while the setup is on.

## 22. A failure message says what is known about the keyboard
- Status: accepted (the coordinator's decision, 2026-12-23, after the user asked to look into the Web Hub button's
  message); extends record 5.
- Context: found by review and tests on a simulated keyboard: the panel could say "not switched" or "Nothing was
  written." although gamepad mode had been switched off or writes had been sent, and every failed session start was
  called busy.
- Decision: after a failed switch the mode is read back and the message says it, or that it could not be confirmed; a
  switch that landed counts as done. "Nothing was written" is said only when no write was sent. Another program is
  blamed only when one is found; otherwise the keyboard "does not answer". `setup` and `reset` look for another program
  before they switch the mode.
- Options considered: keep the fixed failure sentences (rejected: they can be false).
- Consequences: one more read after a failure and one more check before the switch. Tested on a simulated keyboard
  only. A setup that loses the keyboard between two profiles may still word this less exactly.
- Reopen when: a message is seen to disagree with the keyboard.

## 23. Linux desktops get a window: one AppImage with the Decky panel's own screen
- Status: accepted (the user, 2026-12-26: one click opens the same screen as the Decky plugin, by sharing its components;
  no local server; one AppImage of about 100 MB accepted). The details are the coordinator's. Extends record 1.
- Context: Linux without Decky had only the command line; the earlier design had left a Linux window out.
- Decision: a third download, `clipper-gamepad-<version>-x86_64.AppImage`. Electron shows the panel's own component
  (`decky/src/index.tsx`); a small bridge runs the plugin's own backend (`decky/main.py`) with the system's python3
  and talks to the page over stdin and stdout. No server, no network. Closing the window never cuts a write off; there
  is one backend for the program's life; a minimized window does not read the keyboard. The command-line archive stays.
- Options considered: a local server (rejected by the user: over-engineering for a simple tool); a second screen made for
  the desktop (rejected: the user wants the same components); Electron in one AppImage (chosen by the user).
- Consequences: a change to the panel or its backend changes both, and the texts they share must be true in both. The
  file is large, x86_64 only, and a downloaded copy must be allowed to run once. Where the system forbids user namespaces,
  Electron runs without its sandbox; the page loads only the program's own files. A window that is covered but not
  minimized still reads the keyboard every 2 seconds. Seen on one Steam Deck, off screen, with reads of the real keyboard;
  then on its desktop with the real keyboard (27 December, the user's run): the window opened, Use Corsair Web Hub worked from it,
  and its setup switched gamepad mode on again with the layouts in place. Not yet seen: a first setup or a put-back written
  from the window, the real password window, the plugin's panel in Steam at this version, another computer or distribution.
- Added 2026-12-27 (the coordinator's design; the user's rules of 2026-12-26 hold):
  - Allow access: when the user may not open the keyboard, the window asks for the system's password through `pkexec`
    and installs the access rule; the terminal command with a Copy button stays as the fallback. Tested only with a
    stand-in password window.
  - Once set up, the panel's Change button reads "Move the layouts" and moves at once; Change stays for other profiles.
  - A wide window shows the whole keyboard picture; a narrow one keeps the two halves.
  - A failure stays on screen until it is settled, and is told again after the window is reopened.
  - Consequence: the window now asks the system for a password. A refused request changed nothing in the stand-in test.
- Reopen when: the window does not start on a common distribution, the panel needs a Decky component that the stand-ins
  lack, or another architecture or Windows is wanted.

## 24. Setup always sets the analog keys' press distance; a put-back gives them a sensible one and its places are remembered
- Status: accepted (the user's rule of 2026-12-27 in agent/RULES.md; the details are the coordinator's). Replaces the
  part of record 18's note that kept a distance the user had set on an analog key.
- Context: the user changed the sensitivity of the layout profiles in Web Hub to 1.0 mm. Web Hub rewrote the actuation
  file with 62 keys instead of 68, and nine of the ten analog keys were at 1.0 mm. The setup took that for the user's
  wish and left it, and the put-back refused both profiles. The user: setting the sticks to 0.2 mm is part of its job.
- Decision: `setup` brings every key that a layout uses for a stick or trigger to 0.2 mm, whatever other software set; status
  asks for the button while one is elsewhere. The other keys keep the user's distance. A distance on an analog key alone
  never moves a layout and is never a reason to refuse. A put-back works with an actuation file of another key count; an
  analog key at 0.2 mm gets the one distance all other keys of the profile have now, when no other key had that one
  before the setup, else its original one; an analog key at another distance stays. A put-back records where the layouts
  were (`layouts-before-reset.json` in the data folder), and a setup without a choice proposes those profiles, unless
  they have own key settings other than distances; a finished setup or a new choice removes the record. Profile 1 is
  still never proposed.
- Options considered: keep a distance the user set on an analog key (record 18; rejected by the user); after a put-back
  take the first free profiles again (rejected: the user's 1.0 mm made them count as taken); keep the user's choice file
  over a reset (rejected: a reset ends the choice, and a proposal is still checked against the profile).
- Consequences: a user who wants a deeper stick start cannot have it through `setup`. Tested on a simulated keyboard only,
  with the user's own files among others.
- 0.1 mm was tried on the keyboard on 27 December 2026 and flickered at rest, so 0.2 mm stays.
- Reopen when: users ask for their own distance on the sticks.
