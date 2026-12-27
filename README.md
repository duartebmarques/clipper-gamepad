# Clipper Gamepad

Analog gamepad mode for the Corsair Clipper Pro Mini 60 HE, for Linux and the Steam Deck.

One press (or one command) puts two analog gamepad layouts, **Standard** and **Racing**, on two profiles of the
keyboard. The keyboard then acts as an Xbox-style controller on those two profiles: its triggers and sticks follow how
far a key is pressed. On those two profiles only the gamepad keys do anything; their other keys are switched off.
**Every other profile still types as before** (only the keyboard's own Game Mode changes, see below). Switch profiles with the keyboard's own Fn+Q, Fn+W, Fn+E, Fn+R and
Fn+T (profiles 1 to 5), with no program running. Backups and conversions happen by themselves.

The setup also switches off two settings of the keyboard's own Game Mode (Fn+G; not Steam's Gaming Mode): its own press
depth (actuation) and its Rapid Trigger, because with them on the gamepad profiles respond badly. This counts for every
profile; on typing profiles that is expected from how the settings work, not checked. Putting the keyboard back restores
them. If you turn Rapid Trigger on again with Fn+Tab while the keyboard's own Game Mode is on, press the setup button (or run `setup`) again. With that Game Mode off the setup does not change Rapid Trigger: press Fn+Tab to switch it off. Keep Rapid Trigger
off on a gamepad profile: with it on, releasing an analog key jumps straight to off instead of following the key. The
Tab key is lit while it is on (seen in the keyboard's own Game Mode).

Free (MIT licence), no network, not affiliated with Corsair. Windows is not supported yet.

**Tested on one keyboard and one firmware only** (Clipper Pro Mini 60 HE, USB `1b1c:2b31`, firmware 2.0.70). See
[What was tested](#what-was-tested) before you rely on it. Use at your own risk: writing device configuration can
always go wrong.

## Choose your download

Download from the [Releases page](https://github.com/duartebmarques/clipper-gamepad/releases).

| You have | Download |
|---|---|
| A Steam Deck with Decky Loader | `clipper-gamepad-decky-0.4.0.zip` (the zip holds its own README) |
| A Linux PC, a laptop, or a Steam Deck in Desktop Mode | `clipper-gamepad-0.4.0-x86_64.AppImage` (a window, no terminal) |
| The same, and you prefer a terminal | `clipper-gamepad-linux-0.4.0.tar.gz` (command line, below) |

Steam Deck: in Decky Loader turn on Developer mode (Settings > General), then Settings > Developer > Install
Plugin from ZIP File. In Steam's Gaming Mode, open Quick Access, choose **Clipper Gamepad** and press
**Set up the gamepad profiles**. Other profiles keep typing; the panel says where the two layouts go. Switching away from a gamepad profile with
Fn+Q to Fn+T has not been checked on the keyboard yet. Set up with an earlier version? Press
**Set up the gamepad profiles** again.

## Linux desktop window

One file, about 110 MB, for 64-bit Intel or AMD computers (x86_64). It needs Python 3 on the system; if that is missing,
the window says so.

1. Download `clipper-gamepad-0.4.0-x86_64.AppImage`.
2. Allow it to run, once: right-click the file, open its properties and tick the box that allows executing it (the
   wording differs between desktops).
3. Open it. The window shows the same screen as the Steam Deck plugin: press **Set up the gamepad profiles**.
   **Put the keyboard back as it was** undoes it.

**Seen** (27 December, one Steam Deck's desktop, the real keyboard): the window opened and works, and Use Corsair Web Hub
from it worked. Its setup switched gamepad mode on again with the layouts already in place. **Not yet tried:** a first
setup that writes the layouts from the window, Put the keyboard back from it, the real password window, this version's
panel in Steam, and any computer or distribution other than one Steam Deck. See [What was tested](#what-was-tested).

If your user may not open the keyboard, the window shows **Allow access**. Your system then asks for a password once and
installs a small rule for this keyboard; if the window says so, unplug and replug the keyboard. If that does not work, the
window shows the one command that gives the access, with a **Copy** button: run it once in a terminal, then unplug and
replug the keyboard. Allow access was tried only with a stand-in for the system's password window, not the real one.

Once the setup is on, **Change** reads **Move the layouts** and moves them at once. A wide window shows the whole keyboard
picture; a narrow one shows its two halves. A failure stays on the screen until it is settled, and it is shown again
after the window is reopened.

You can close the window during a change: the change finishes first, and opening the file again meanwhile shows the same
window. While the window is open it reads the keyboard every 2 seconds; minimized, it leaves the keyboard alone. Minimize
or close it before you connect Corsair's Web Hub.

To remove it: press **Put the keyboard back as it was**, then delete the file. Backups and a log stay in
`~/.local/share/clipper-gamepad/`. If you allowed access (or ran the access command), also run
`sudo rm /etc/udev/rules.d/70-clipper.rules`.

## Linux command line

Python 3 is all you need; there is no driver to install.

```
tar xzf clipper-gamepad-linux-0.4.0.tar.gz
cd clipper-gamepad-linux-0.4.0
python3 gamepad.py setup
```

`setup` puts Standard and Racing on the first two of profiles 2 to 5 that carry none of your own key settings (key
assignments, switched-off keys, changed actuation; lighting does not count; profile 1 is never proposed), or, after a
`reset`, on the profiles they were on. It switches the keys without a gamepad function off on those two profiles, and
switches gamepad mode on. It also switches off the
press-depth and Rapid Trigger settings of the keyboard's own Game Mode (Fn+G) if they are on; if you set up with an
earlier version, run `setup` (or press the panel's button) again. To choose other profiles, run
`setup --standard N --racing M` (M may be `none`). From `setup --help`: "The backups it needs are made by itself. Run
it again at any time: when all is so it changes nothing, after an interruption it finishes. A profile it cannot change
safely is left as it is and named."

With `--racing none`, Racing stays off until you choose a profile for it. A later plain `setup` does not add it by
itself; it names the free profile instead (`setup --racing M` adds it). The author agreed to this rule after it was
explained; it was tested against a simulated keyboard only.

`python3 gamepad.py reset` undoes it. From `reset --help`: "Put every profile this tool changed back as it was
before (from the backups setup made), delete this tool's files on the keyboard, put the settings of the keyboard's own
Game Mode (Fn+G) back as setup found them, and switch gamepad mode off.
A gamepad profile without a backup is made to type again instead, and named.
Safe to run again. The backups stay in the tool's data folder."
The panel's **Put the keyboard back as it was** does the same, so the two settings of the keyboard's own Game Mode
(Fn+G) are back as before the setup.

`python3 gamepad.py status` shows where the layouts are, where `setup` would put them, which profiles carry your
own key settings, and whether the keyboard is set up. Each command's `--help` explains it.

The tool keeps its data in `~/.local/share/clipper-gamepad/`: the backups, and for an interrupted run a record file
`unfinished-run.json` (written when `setup` or `reset` begins to write, deleted when it finishes). If a run was
interrupted, `status` says so and the next `setup` or `reset` finishes or undoes it. `reset` leaves a record there of the
profiles the layouts were on (`layouts-before-reset.json`), which the next finished `setup` deletes. Without the data folder the tool
still recognises a profile that carries one of its layouts, from the keyboard itself; `reset` then has no backup and
makes that profile type again (see [Known limits](#known-limits)).

If a command prints `cannot open the keyboard (permission denied)`, a one-time setup is needed. Install the
udev rule from the download, replug the keyboard, and run again:

```
sudo cp udev/70-clipper.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```

Other failures print one `gamepad: FAIL ...` line: `keyboard not found` (plug it in, check the cable), or
`the keyboard is busy with another program; try again` (close the other program: another terminal, the Decky
panel, a Web Hub browser tab; never run two commands at once), or `the keyboard does not answer; unplug and replug
it, then try again`. When a command fails part-way, the line says what is known about gamepad mode and whether the
keyboard may be only partly changed. If a cut-off run leaves the keyboard in its writing
mode, the command says so: unplug and replug the keyboard, then run again.

Separate steps, for the terminal only (`setup` and `reset` run them): `backup --profile N`, `apply LAYOUT
--profile N`, `typing [--profile N]`, `on`, `off`, `toggle`, `webhub`, `restore --profile N`, `clear-interrupted --profile N`,
`install-shortcuts`, `uninstall-shortcuts`, `keys`. `on` sets gamepad mode on, in which the keys without a gamepad
function keep typing on every profile without a layout. `typing` is only needed for a profile that was given it by an
earlier test version. After an interrupted run, `status` adds `interrupted: ...` and `setup` finishes it. Backups are in
`~/.local/share/clipper-gamepad/backup-<time>/`.

To remove everything: `python3 gamepad.py reset`; if you installed the shortcut, `uninstall-shortcuts`; if you
installed the udev rule, `sudo rm /etc/udev/rules.d/70-clipper.rules` then `sudo udevadm control --reload`;
delete the unpacked folder, and `~/.local/share/clipper-gamepad/` if you want the backups gone.

## The two layouts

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
| left Alt | the keyboard shortcut left Ctrl + 2, meant for Steam's Quick Access menu in Gaming Mode (the picture labels it "Quick") | same |

The picture labels Tab "Select" (the gamepad control is `back`, which Steam calls Select). "Quick" is Steam's Quick Access
menu (the `...` button on the Deck): whether Steam opens that menu from left Alt is not yet tested.

The layouts differ only on W and S. Each hand holds what it holds on a controller, in the same place around its stick
keys: the bumper above, the trigger beside them for the little finger, the stick click below. W A S D, I J K L, Caps
Lock and ; are analog. On the two layout profiles every other key does nothing, unless you assigned it yourself.
Writing your own layout: [layouts/README.md](layouts/README.md).

## Corsair's Web Hub

Corsair's Web Hub (its configuration page, in a Chromium-based browser) does not find the keyboard while gamepad mode is
on: its device list has no entry for the gamepad-mode USB id `1b1c:2b53` (read in its code). To use it, run
`python3 gamepad.py webhub`; the **Use Corsair Web Hub** button of the Decky panel and of the desktop window does the same step. That turns gamepad
mode off. When you are done with Web Hub, close it and run `python3 gamepad.py setup` (or press the panel's main
button) to switch gamepad mode on again. Web Hub with gamepad mode off worked on the one keyboard (22 December 2026),
and the way back with `setup` was seen from the command line. The panel's Web Hub button inside Steam has not been
tested.

The tool keeps changes you make in Web Hub to a profile, with one exception: `setup` always sets the actuation of a
layout's analog keys (sticks and triggers) to 0.2 mm, whatever you set there. The profile's other keys keep yours
(tested only against a simulated keyboard). Web Hub's writer resets key-mapping data (read in its code), so run `setup`
again after saving a profile there.

## What was tested

Tested on one keyboard (Clipper Pro Mini 60 HE, USB `1b1c:2b31`, firmware 2.0.70). Other keyboards and firmware
versions are untested. Dates are 2026.

The Linux desktop window (26 and 27 December) was run by the author on one Steam Deck's desktop, with the real keyboard
(27 December): it opened, read the keyboard's status, and Use Corsair Web Hub from it worked; its setup switched gamepad
mode on again with the layouts already in place. Before that it was run off screen, with a simulated keyboard and reads
of the real one. Closing it during a change, minimizing it, Move the layouts, the wide picture, failures staying on the
screen, and the Copy button were tested with a stand-in for the keyboard. Allow access was tested with a stand-in for the
system's password window. Not yet seen: a first setup written from the window, Put the keyboard back from it, the real
password window, this version's panel in Steam, and any other computer or distribution.

Seen on the keyboard, with the command line or the Steam Deck plugin:

- 22 December, with gamepad mode on and before the setup: the mode came on and off; a plain profile typed T, G, B and 1;
  after an unplug and replug the mode stayed on and T and G still typed; Fn+Q to Fn+T switched profiles; profiles 1, 2
  and 5, which carry a typing setup from an earlier test version of this tool, still type, with Shift, Fn and their own
  keys.
- 22 December, after `setup` from the command line: Caps Lock and ; act as analog triggers; Q, O, X and M as bumpers and
  stick clicks; left Alt sent Ctrl and 2. In one recorded run Z, T and E sent nothing on the Standard profile, and Fn+1
  gave F1.
- 22 December, with gamepad mode off, Corsair's Web Hub worked; `webhub` and then `setup` switched the mode off and on
  again from the command line.
- 23 December, the keyboard's own Game Mode (Fn+G): with its press-depth setting on (the factory value) the gamepad
  layouts responded badly, with it off they worked, also at 8000 Hz. With Rapid Trigger on, releasing an analog key jumped
  straight to off. `setup` from the command line switched both settings off. Only the part of `reset` that restores
  these two settings was run on the keyboard, and it restored them; the whole `reset` was not run.
- The author reports that the d-pad keys work in a game. This is the author's report, not a recorded run; the game and
  the build were not noted.
- 12 to 13 December, with an earlier test layout: W and S gave triggers and A and D a stick; the author played a racing
  game with an earlier one-profile test version from the Steam panel; the two-layout setup ran once from the panel's
  button.

The sticks on the Xbox-style interface: the owner reports that they work and move smoothly (23 December, in use; no
recording was made).

Not yet seen with this build: Guide (left Win); the buttons A, B, X, Y, Start and Select; Quick Access from left Alt;
`reset`; the panel inside Steam, including its Web Hub button; and a first setup or a put-back from the Linux desktop window.

## Known limits

- Rapid Trigger (Fn+Tab) on: releasing an analog key jumps straight to off instead of following the key. Keep it off on
  a gamepad profile. The Tab key is lit while it is on (seen in the keyboard's own Game Mode (Fn+G)). The setup switches it
  off only for that mode; if you turn it on again there with Fn+Tab, press the setup button (or run `setup`) again.
- The two settings the setup switches off count for every profile (expected, not checked on typing profiles): see the
  top of this page. The G key stays red in the keyboard's own Game Mode (Fn+G); no switch for that was found.
- Not checked: the Fn brightness and lighting keys, FlashTap and the other firmware Fn functions, and right Shift as a
  plain Shift, with gamepad mode on. The Fn media keys (mute, volume) were seen working on a profile with a typing setup
  from an earlier test version; not checked with this version.
- Not checked: Fn+Q to Fn+T switching profiles from a layout profile, and the other Fn combinations on its switched-off
  keys (Fn+1 gave F1).
- Steam's reaction to gamepad mode in Gaming Mode has not been checked by a recorded run.
- Gamepad mode stayed on after the keyboard was replugged (12 and 22 December). After a restart: not tested.
- With gamepad mode off, the two layout profiles are not meant to type. What they send then has not been looked at.
  Use one of your other profiles (Fn+Q to Fn+T).
- `reset` without a backup makes a layout profile type again (its keys without an assignment are switched on again); its
  analog distances that were at 0.2 mm stay there, and the message says so. Distances you set yourself stay as they
  are. Tested against a simulated keyboard only.
- `reset` with a backup gives an analog key at 0.2 mm the distance it had before. If you gave all other keys of that
  profile one new distance since, it gets that one. A different distance you set on an analog key after the last setup
  stays. Tested against a simulated keyboard only.
- After a `reset`, `setup` without a choice puts the layouts on the same profiles as before, also when these have your
  own distances. With other key settings of yours on one of them, it looks for a free profile again. Tested against a
  simulated keyboard only.
- A profile that carries one of the layouts but has no backup (for example after the data folder was deleted) is not
  restored by `reset` to its earlier distances; see the point above.
- The Linux desktop window reads the keyboard every 2 seconds unless it is minimized, even when another window covers it.
- Write only while no other program talks to the keyboard: two writes failed that way on 13 December.
- The write order that survives a cut-off, and the repair of an interrupted run, were run only in tests against a
  simulated keyboard; what the real keyboard does on a cut-off write was assumed, not observed.

## Safety

- The tool sends only the commands it needs, from the allowed list in `bragi_proto.py`; never commands for
  firmware, calibration, factory reset or the bootloader.
- It creates and deletes files on the keyboard only in ids 28100 to 28149 (the gamepad layouts) and 31000 to
  31127 (the typing setup that an earlier test version gave some profiles). Beyond those it rewrites three files of a profile it
  changes: its profile file (a put-back sets only its cookie and map id), its key-mapping file, and, for a layout profile,
  its actuation file (key distances of the analog keys set to 0.2 mm, everything else kept). It does so only after a
  backup of that profile exists, and records each write first so that a cut-off one can be found and finished or undone.
- It never writes or deletes a lighting list or lighting effect file, whatever its id. Lighting you change after a backup
  stays as it is through `setup`, `reset` and `restore`; so do a profile's name and every other setting this tool does
  not make.
- Besides files, it sets these keyboard settings: gamepad mode, the writing mode used around a change, and the two settings
  of the keyboard's own Game Mode (Fn+G) for press depth and Rapid Trigger.
- It talks to the keyboard over USB and to your own system, nowhere else.

## Why this exists and how it works

The author wanted this keyboard's keys to drive a racing game on a Steam Deck. The keyboard measures how far each key is
pressed, but its normal keyboard output does not carry that depth, so Linux could not read it as a controller.

- **iCUE** (Corsair's Windows software), in a Windows virtual machine with the keyboard passed through, showed "No
  supported devices" for this keyboard on 12 December 2026 (observed), although it found the keyboard's interfaces. The
  reason is not known; the virtual machine may be the cause.
- **Corsair Web Hub** (the browser configurator): its JavaScript was read on 12 December 2026. The code read has no
  gamepad mode and no switch for one (read in code). Web Hub's device list has no entry for the gamepad-mode USB id, which
  is why it cannot see the keyboard in that mode.
- **Corsair's firmware updater** names the setting this tool writes (property `0x011a`, which it calls the gamepad mode
  output setting). Corsair publishes the firmware image for this keyboard for its updater; it was read statically on 22
  December 2026, and the image is not encrypted.

The mode itself was found by trying the keyboard's own settings over USB, on 12 December 2026 (observed): one setting
whose number Web Hub's code does not name turned the keyboard into an Xbox-style controller when set on. The keys were
matched to controller buttons, sticks and triggers by checking what Linux received. The values of that setting were
understood later, by reading Corsair's firmware image; the value the tool uses was tested on the keyboard on 22 December
2026.

The tool does three things. It sets that one device setting to on, with the keys without a gamepad function still typing on
profiles without a layout. And it writes key assignments into the two layout profiles: each gets its layout merged with your own
assignments; 0.2 mm actuation on the analog keys (at the factory 2.0 mm, the first half of the key travel gave no
output; the author judged by feel that 0.2 mm uses the whole travel); and the keys without a gamepad function switched off,
so that they do nothing there (the Fn key still works). Other profiles are not written. A backup of each profile that it
changes is taken first, and `reset` writes it back. Last, it switches off the press-depth and Rapid Trigger settings of the
keyboard's own Game Mode (Fn+G), and `reset` puts back what it found.

## Problems and reports

Problems and reports from other keyboards or firmware versions are welcome on the [Issues page](https://github.com/duartebmarques/clipper-gamepad/issues).
Source and downloads: https://github.com/duartebmarques/clipper-gamepad

## Licence

MIT, see [LICENSE](LICENSE). The AppImage also contains Electron and Chromium, under their own licences (inside it). Not affiliated with, endorsed by or supported by Corsair. "Corsair" and product
names are trademarks of their owners.
