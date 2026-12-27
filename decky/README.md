# Clipper Gamepad: Steam Deck plugin

Analog gamepad mode for the Corsair Clipper Pro Mini 60 HE. One press puts two analog gamepad layouts, **Standard**
and **Racing**, on two profiles of the keyboard (triggers and sticks follow how far you press a key). On those two
profiles only the gamepad keys do anything. **The other profiles keep typing as before** (only the keyboard's own Game Mode changes, see below):
switch with Fn+Q to Fn+T.

The setup also switches off two settings of the keyboard's own Game Mode (Fn+G; not Steam's Gaming Mode): its own press
depth (actuation) and its Rapid Trigger. This counts for every profile (on typing profiles expected, not checked).
Putting the keyboard back restores them. If you turn Rapid Trigger on again with Fn+Tab while the keyboard's own Game Mode is on, press the setup button again. With that Game Mode off the setup does not change Rapid Trigger: press Fn+Tab to switch it off.
Keep Rapid Trigger off on a gamepad profile: with it on, releasing an analog key jumps straight to off. The Tab key is
lit while it is on (seen in the keyboard's own Game Mode).

Not affiliated with Corsair. Free, MIT licence (see LICENSE); it uses no network.

**Tested on one keyboard and one firmware only** (see [What was tested](#what-was-tested)). Use at your own risk: writing
device configuration can always go wrong.

## Install

The plugin zip is on the [Releases page](https://github.com/duartebmarques/clipper-gamepad/releases).

1. In Decky Loader, open Settings > General and turn on Developer mode.
2. Open Settings > Developer > Install Plugin from ZIP File and choose `clipper-gamepad-decky-0.4.0.zip`.
3. In Steam's Gaming Mode, open Quick Access, then **Clipper Gamepad**. No terminal and no Node.js are needed.

## Use

The panel shows a picture of both layouts and a line saying where they will go: the first two of profiles 2 to 5 that
carry none of your own key settings (key assignments, switched-off keys, changed actuation; lighting does not count;
profile 1 is never proposed), or after a put-back the ones they were on.

Set up with an earlier version? Press **Set up the gamepad profiles** again.

1. Press **Set up the gamepad profiles**. It does the rest, including backups, showing "Step k of n". Gamepad mode is
   then on.
2. Switch with the keyboard's own keys, no program running: Fn+Q, Fn+W, Fn+E, Fn+R, Fn+T are profiles 1 to 5. Type on
   profiles 1 to 5 as usual, except the two gamepad profiles, where only the gamepad keys do anything. Switching
   away from a gamepad profile with Fn+Q to Fn+T has not been checked on the keyboard yet.

Once the setup is on, **Use Corsair Web Hub** appears below the main button. It turns gamepad mode off so that Corsair's
Web Hub page (open it in a Chromium-based browser) finds the keyboard, and the panel shows what it did. While gamepad
mode is off, the two gamepad profiles are not meant to type: type on one of your other profiles (Fn+Q to Fn+T). When
you are done with Web Hub, close it and press the main button again to switch gamepad mode on.

To choose other profiles, press **Change** (Racing may be "none"), then **Use these**, then the button. Once the setup
is on, that button reads **Move the layouts** and moves them at once. To undo,
press **Put the keyboard back as it was** and confirm with **Put it back**: the changed profiles go back to how they
were, the two settings of the keyboard's own Game Mode (Fn+G) are restored, and gamepad mode turns off. Backups stay in `~/.local/share/clipper-gamepad/`. If the setup was interrupted, the
panel says so and the same buttons finish it or undo it.
To uninstall, first put the keyboard back as it was, then remove Clipper Gamepad from Decky's plugin list.

A profile the plugin cannot change safely is left as it is and named. If the keyboard is not found, check the USB
cable; if another program is using it, close that program. When a button fails,
the message says what is known about the keyboard, for example whether gamepad mode is on.

The layouts differ only on W and S: left stick up and down in Standard, throttle and brake in Racing. Both have the
d-pad on right Shift, right Alt, Menu and right Ctrl, and Guide on the left Win key. Left Alt sends Ctrl+2, which is
meant to open Steam's Quick Access menu in Gaming Mode (not yet tested in Steam). Tab is labelled Select.

## What was tested

Tested on one keyboard (Clipper Pro Mini 60 HE, USB `1b1c:2b31`, firmware 2.0.70). Other keyboards and firmware
versions are untested. Dates are 2026.

Seen on the keyboard:

- 22 December: gamepad mode on and off; a plain profile typed T, G, B and 1 with the mode on, before the setup;
  profiles 1, 2 and 5 with a typing setup from an earlier test version still type; Fn+Q to Fn+T switch profiles.
- 22 December, after `setup`: Caps Lock and ; act as analog triggers; Q, O, X and M as bumpers and stick clicks; left
  Alt sent Ctrl and 2. In one recorded run Z, T and E sent nothing on the Standard profile, and Fn+1 gave F1.
- 22 December: Corsair's Web Hub worked with gamepad mode off, and setting the mode on again from the command line
  brought the layouts back.
- 23 December, the keyboard's own Game Mode (Fn+G): with its press-depth setting on the gamepad layouts responded badly,
  with it off they worked; with Rapid Trigger on, releasing an analog key jumped straight to off. `setup` from the
  command line switched both settings off. Only the part of `reset` that restores these two settings was run on the
  keyboard, and it restored them; the whole `reset` was not run.
- The author reports that the d-pad keys work in a game. This is the author's report, not a recorded run.
- 12 to 13 December, with an earlier test layout: W and S gave triggers and A and D a stick; the author played a racing
  game with an earlier one-profile test version from the Steam panel; the two-layout setup ran once from the panel's
  button.

Not yet seen with this build: the panel inside Steam, including the **Use Corsair Web Hub** button and the way back
from it; `reset`; whether Steam opens Quick Access on left Alt; Guide (left Win); and the buttons A, B, X, Y, Start and
Select. The sticks on the Xbox-style interface: the owner reports that they work and move smoothly (23 December, in
use; no recording was made).

## What it writes to your keyboard

- Gamepad mode: on (the keys without a gamepad function keep typing on the other profiles) or off.
- The keyboard's own Game Mode (Fn+G): its press-depth and Rapid Trigger settings are switched off, and restored to
  what was found when you put the keyboard back. They count for every profile.
- Per layout profile it changes: that profile's profile file, its key-mapping file, and its actuation file (the keys
  that become triggers and stick directions get 0.2 mm, so the whole key travel is used). The keys without a gamepad
  function on that profile are switched off. Your own key assignments on the profile stay. Other profiles are not
  changed.
- Its own files: ids 28100 to 28149 (the gamepad layouts) and 31000 to 31127 (the typing setup that an earlier test version
  gave some profiles). It never sends commands for firmware, calibration, factory reset or the bootloader.
- Before changing a profile it saves a backup on this computer, and it records each write so that a cut-off one can be
  finished or undone by pressing the button again.

## Limits

- Rapid Trigger (Fn+Tab) on: releasing an analog key jumps straight to off. Keep it off on a gamepad profile
  (the Tab key is lit while it is on, seen in the keyboard's own Game Mode).
- With gamepad mode on, not checked: the Fn brightness and lighting keys, FlashTap, the other firmware Fn
  functions, and right Shift as a plain Shift. The Fn media keys were seen working on a profile with a typing setup from
  an earlier test version; not checked with this version.
- Fn+Q to Fn+T and the other Fn combinations on the switched-off keys of a gamepad profile are not yet checked on the
  keyboard.
- Without a backup, **Put the keyboard back as it was** makes a layout profile type again; its analog distances stay at
  0.2 mm, and the panel says so (tested against a simulated keyboard only).
- Do not use another program that talks to the keyboard while the plugin writes: two writes failed that way.
- The way writes survive an interruption was tested only against a simulated keyboard.
- Corsair's Web Hub does not find the keyboard while gamepad mode is on (read in its code: no entry for that mode's USB
  id). Use the **Use Corsair Web Hub** button; the plugin keeps changes made there to a profile (tested only against a
  simulated keyboard). Press the main button again after saving a profile there.
- Gamepad mode stayed on after the keyboard was replugged (12 and 22 December); after a restart: not tested.
- Use at your own risk.

Why it exists: the author wanted this keyboard to drive a racing game on a Steam Deck. The README of the Linux command-line
download has the full account. Problems and reports from other keyboards are welcome on the [Issues page](https://github.com/duartebmarques/clipper-gamepad/issues).
Source and downloads: https://github.com/duartebmarques/clipper-gamepad
