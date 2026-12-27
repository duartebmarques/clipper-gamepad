#!/usr/bin/env python3
"""Analog gamepad mode for the Corsair Clipper Pro Mini 60 HE (USB 1b1c:2b31).

Commands: setup [--standard N --racing M|none] | reset (the one action and its undo); the separate steps: status |
on | off | toggle [--notify] | keys | backup [DIR] | apply [LAYOUT.json] --profile N | typing [--profile N] |
restore [DIR] | clear-interrupted --profile N | install-shortcuts | uninstall-shortcuts   (--profile N: 1-5).
Every packet goes through tools/bragi_proto.py's whitelist; writes stay in the profile, key-mapping
and primary actuation file of the chosen profile and in this tool's own file id ranges 28100-28149
(layouts) and 31000-31127 (keyboard-key files shared by typing profiles).
Host calls (device lookup, data folder, shortcuts, notifications) go through tools/osplat.py."""
import argparse, datetime, functools, glob, hashlib, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bragi_proto as bp
import osplat

VERSION = "0.4.0"                               # same as decky/package.json (a test checks it)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.abspath(__file__)


def layouts_dir(here=os.path.dirname(SCRIPT)):
    """layouts/ next to the script (the flat Linux archive), else one level up (this repository)."""
    beside = os.path.join(here, "layouts")
    return beside if os.path.isdir(beside) else os.path.join(os.path.dirname(here), "layouts")


DEFAULT_LAYOUT = os.path.join(layouts_dir(), "racing.json")
PID_NORMAL, PID_PAD = "2b31", "2b53"
P_ACTIVE, P_MODE, P_GAMEPAD = 0x006e, 3, 0x011a
# Game Mode's (Fn+G) own key settings, keyboard-wide, one byte: 0 off, 1 on (factory). On, they replace the profile's
# own while Game Mode is on, which breaks the analog keys of a gamepad layout (observed, firmware 2.0.70).
GAME_PROPS = {0x00fa: "press-depth (actuation)", 0x00ec: "Rapid Trigger"}      # in sentences (own_settings)
GAME_SHORT = {0x00fa: "press depth", 0x00ec: "Rapid Trigger"}                  # in the status line (game_text)
# Gamepad mode on, as this tool sets it: bit 0 the XInput controller (pid 2b53), bit 3 "keys without a gamepad
# assignment keep typing" (the research notes; both seen on the device 2026-12-22). Value 1, which earlier
# versions set, silences those keys.
PAD_ON = 9
MAX_KEYS = len(bp.OWN) - 1                     # one id of the range holds the assignment map
# The analog value starts at the key's primary actuation point (observed 2026-12-13, docs/protocol.md), so
# keys mapped to an analog control get the shortest distance the keyboard allows: 0.2 mm (0.1 mm units).
ANALOG_DISTANCE = 2

CONTROLS = {n: i for i, n in enumerate(
    "a b x y back start lb rb lt rt dpad_left dpad_right dpad_up dpad_down ls_click rs_click "
    "ls_left ls_right ls_up ls_down rs_left rs_right rs_up rs_down guide".split())}
ANALOG = {CONTROLS[n] for n in "lt rt ls_left ls_right ls_up ls_down rs_left rs_right rs_up rs_down".split()}
KEYS = {chr(ord("a") + i): 4 + i for i in range(26)}
KEYS.update({str(d): 30 + i for i, d in enumerate([1, 2, 3, 4, 5, 6, 7, 8, 9, 0])})
KEYS.update(enter=40, esc=41, backspace=42, tab=43, space=44, minus=45, equal=46, lbracket=47,
            rbracket=48, backslash=49, semicolon=51, apostrophe=52, grave=53, comma=54, period=55,
            slash=56, capslock=57, menu=101)   # menu: the Menu (Application) key, right of right Alt
MODIFIERS = "lctrl lshift lalt lwin rctrl rshift ralt".split()   # key indices 105-111
KEYS.update({n: 105 + i for i, n in enumerate(MODIFIERS)})
# Keyboard-type targets ("key:<name>", remap type 1) -> HID usage id. Key indices 4-101 equal the usage id;
# Web Hub writes the modifiers 105-111 as 0xE0-0xE6 (its table T7, docs/protocol.md).
KEY_TARGETS = {n: (i if i <= 101 else 0xE0 + i - 105) for n, i in KEYS.items()}
KEY_TARGETS.update(right=0x4F, left=0x50, down=0x51, up=0x52)
SHORTCUT = "keys:<modifier>+<key>"               # a layout's keyboard shortcut (shortcut_codes), e.g. keys:lctrl+2
# typing rebuilds the factory Fn layer's rows that send a keyboard key: {key index: (HID usage, how the row
# of Corsair's manual for the Clipper Pro Mini 60 was seen)}. "read" = in the fetched manual text; "snippet"
# = only in a search snippet of it (the research notes, 2026-12-13); "snippet" rows await the device.
# Usages: USB HID Usage Tables 1.4, Keyboard/Keypad page 0x07. Media rows are left alone (mute and volume
# work in gamepad mode without an assignment, device test 2026-12-13). Firmware rows (profiles, brightness,
# Rapid Trigger, actuation, FlashTap, Game Mode, macro recording, PlayStation mode) are never assigned.
FN_LAYER = {
    41: (0x35, "read"),       # Esc -> ` (Shift+Fn+Esc gives ~ through the host's Shift)
    **{30 + i: (0x3A + i, "read") for i in range(10)},   # 1 .. 0 -> F1 .. F10
    45: (0x44, "read"),       # - -> F11
    46: (0x45, "read"),       # = -> F12
    42: (0x4C, "read"),       # Backspace -> Delete
    12: (0x49, "read"),       # I -> Insert
    18: (0x47, "read"),       # O -> Scroll Lock
    19: (0x46, "read"),       # P -> Print Screen
    47: (0x4A, "read"),       # [ -> Home
    48: (0x4D, "read"),       # ] -> End
    49: (0x4B, "read"),       # \ (ANSI) -> Page Up
    50: (0x4B, "read"),       # # (ISO; the manual's "other layouts: #", key index inferred) -> Page Up
    40: (0x4E, "snippet"),    # Enter -> Page Down
    111: (0x50, "snippet"),   # Right Alt -> Left arrow
    101: (0x51, "snippet"),   # Menu -> Down arrow
    110: (0x52, "snippet"),   # Right Shift -> Up arrow
    109: (0x4F, "snippet"),   # Right Ctrl -> Right arrow
}
FN_TARGETS = {key: usage for key, (usage, _seen) in FN_LAYER.items()}
P_PHYS_LAYOUT = 0x0041                          # physical layout: 1 ANSI, 2 ISO, 3 Brazilian, 4 Japanese
NOT_ON_LAYOUT = {1: {50, 100}, 2: {49}}          # key indices the key-mapping file lists but the board lacks
FLAG_FN = 1                                      # assignment flag: the action of Fn+key


class Refused(Exception):
    """A safety check stopped the command before it changed anything."""


class Blocked(Refused):
    """An interrupted run's marker names a backup that is gone and no other complete clean backup of the
    profile exists: nothing can put it back as it was; the text says its state and the way out."""


# Device errors whose text is a whole sentence for the user; main() prints them without a type name.
# Each keeps its built-in base, so callers that catch RuntimeError/OSError (decky/main.py) still do.
class Busy(RuntimeError):
    """Another program (or another run of this tool) talks to the keyboard. other: its name when it was found by name,
    "" when only its packets were seen, None when no other program was found (a keyboard left in its writing mode)."""
    def __init__(self, text, other=""):
        super().__init__(text)
        self.other = other


class NoAnswer(RuntimeError):
    """The keyboard is connected but answers no session start, and no other program was found talking to it."""


class NoAccess(PermissionError):
    """The vendor interface exists but this user may not open it."""


class NotFound(FileNotFoundError):
    """The keyboard (or its vendor interface) is not connected."""


class Interrupted(RuntimeError):
    """A command stopped after its first write; the text says what was interrupted and how to finish."""


NOT_FOUND = "keyboard not found: check the USB cable (expects 1b1c:2b31 or 2b53)"
BUSY = "the keyboard is busy with another program; try again"
NO_ANSWER = "the keyboard does not answer; unplug and replug it, then try again"
GONE = "the keyboard is not found now; plug it in, then run the same command again"
HOST_LEFT = "the keyboard stayed in host-controlled mode"
WRITING_LEFT = "the keyboard stayed in its writing mode"     # HOST_LEFT for someone who runs only setup and reset
NO_BACKUP_BEFORE = "has no backup from before them"


class _Pairs(list):
    """A JSON object, as its (key, value) pairs in file order."""


# ---------------------------------------------------------------- layouts (no device)
def shortcut_codes(value):
    """"keys:lctrl+2" -> (0xE0, 0x1F), the HID usages of one modifier and one other key pressed together; None for
    anything else (exactly two names, the modifier first)."""
    mod, plus, key = value[len("keys:"):].partition("+") if value.startswith("keys:") else ("", "", "")
    if not plus or mod not in MODIFIERS or key not in KEY_TARGETS or key in MODIFIERS:
        return None
    return KEY_TARGETS[mod], KEY_TARGETS[key]


def parse_layout(text):
    """JSON text -> [(key index, (remap type, code))] in file order; Refused on anything unknown.
    A value is a gamepad control name (type 5), "key:<name>", a keyboard key (type 1), or "keys:<modifier>+<key>", a
    keyboard shortcut (type 1, the code a tuple of two)."""
    def pairs_hook(pairs):
        seen = set()
        for k, _v in pairs:
            if k in seen:
                raise Refused(f"layout: key '{k}' appears twice")
            seen.add(k)
        return _Pairs(pairs)
    try:
        pairs = json.loads(text, object_pairs_hook=pairs_hook)
    except json.JSONDecodeError as e:
        raise Refused(f"layout: not valid JSON ({e})")
    if not isinstance(pairs, _Pairs):
        raise Refused('layout: must be a JSON object {"key": "control", ...}')
    if not pairs:
        raise Refused("layout: no keys mapped")
    if len(pairs) > MAX_KEYS:
        raise Refused(f"layout: {len(pairs)} keys, at most {MAX_KEYS}")
    out = []
    for k, v in pairs:
        if k not in KEYS:
            raise Refused(f"layout: unknown key '{k}'. Valid keys: {' '.join(KEYS)}")
        if isinstance(v, str) and v in CONTROLS:
            out.append((KEYS[k], (bp.R_GAMEPAD, CONTROLS[v])))
        elif isinstance(v, str) and v.startswith("key:") and v[4:] in KEY_TARGETS:
            out.append((KEYS[k], (bp.R_KEYBOARD, KEY_TARGETS[v[4:]])))
        elif isinstance(v, str) and shortcut_codes(v):
            out.append((KEYS[k], (bp.R_KEYBOARD, shortcut_codes(v))))
        else:
            raise Refused(f"layout: unknown control {json.dumps(v)} for key '{k}'. "
                          f"Valid controls: {' '.join(CONTROLS)}; or a keyboard key: key:<name>, "
                          f"names: {' '.join(KEY_TARGETS)}; or a keyboard shortcut: {SHORTCUT}, "
                          f"modifiers: {' '.join(MODIFIERS)}, for example keys:lctrl+2")
    return out


def load_layout(path):
    try:
        with open(path, encoding="utf-8") as f:
            return parse_layout(f.read())
    except OSError as e:
        raise Refused(f"layout: cannot read {path}: {e.strerror}")


# ---------------------------------------------------------------- id planning (no device)
def remap_targets(layout):
    """Distinct remap files a layout needs, in order: one per distinct target (remap type, code); keys
    sending the same control or key share its file (a keyboard-key file shared by keys was device test E1;
    a gamepad file shared by keys and by profiles is device test D2 of the design notes).
    -> (targets [(rtype, code)], index of each layout entry's file)."""
    targets, index, shared = [], [], {}
    for _key, t in layout:
        if t not in shared:
            targets.append(t)
            shared[t] = len(targets) - 1
        index.append(shared[t])
    return targets, index


def tool_id(fid):
    """A file id in one of this tool's ranges: bp.OWN (layouts) or bp.POOL (shared keyboard-key files)."""
    return bp.owned(fid)


TOOL_IDS = [*bp.OWN, *bp.POOL]


def plan_pool(targets, old_amap, others, existing, contents, mine=()):
    """Ids in bp.POOL for one remap file per target, shared by every profile, plus a new id for this
    profile's map. targets: distinct (remap type, code); others: ids other profiles reference; existing:
    pool ids the keyboard said exist (a probe without a clean answer stops the command before this);
    contents: {fid: bytes or None (unreadable)} of existing pool files; mine: ids this profile references.
    A target reuses the existing pool file that holds exactly its bytes (another profile's, or one left by
    an interrupted run); otherwise it gets the lowest pool id that is proven free: it does not exist and
    no profile names it. The map always gets such a free id: a live map is never rewritten in place
    (the profile pointer moves to the new map only after it verified). -> ({target: fid}, map id, [new ids])."""
    by_bytes = {}
    for f in sorted(contents):
        if f in bp.POOL and f in existing and f != old_amap and contents[f] is not None:
            by_bytes.setdefault(contents[f], f)
    taken = set(existing) | set(others) | set(mine) | {old_amap}
    free = iter([f for f in bp.POOL if f not in taken])
    ids, new = {}, []
    for t in targets:
        f = by_bytes.get(bp.remap_file(*t))
        if f is None:
            f = next(free, None)
            if f is None:
                raise Refused(f"no free ids left in {bp.POOL.start}-{bp.POOL.stop - 1} "
                              f"for {len(targets)} keyboard-key files")
            new.append(f)
        ids[t] = f
    amap = next(free, None)
    if amap is None:
        raise Refused(f"no free id left in {bp.POOL.start}-{bp.POOL.stop - 1} for the assignment map")
    return ids, amap, new


def pool_unreferenced(mine, refs_after, others):
    """Pool ids this profile referenced that no profile references after its write: safe to delete."""
    return sorted(f for f in mine if f in bp.POOL and f not in refs_after and f not in others)


def restore_ids(backup_ids, others, existing):
    """Which tool ids a restore writes back and which it deletes.
    -> (write: tool ids of the backup no other profile uses, shared: tool ids of the backup another
    profile uses (left as they are; the caller checks their bytes: a file of this tool is shared by
    content, never rewritten while named), drop: tool ids on the device that neither the backup nor any
    other profile references)."""
    keep = {f for f in backup_ids if tool_id(f)}
    shared = keep & others
    drop = sorted(f for f in existing if f not in keep and f not in others)
    return sorted(keep - shared), sorted(shared), drop


def plan_ids(targets, old_amap, mine, others, existing, contents=None, reserved=()):
    """File ids in bp.OWN for one remap file per target + 1 assignment map (S2 of
    the design notes: a remap file is shared by every key and profile that sends its
    control, so two layouts fit the 50 ids with room for the write order).
    targets: distinct (remap type, code); old_amap: the profile's current map id; mine: ids in range this
    profile references; others: ids other profiles reference; existing: ids in range that exist on the
    device; contents: {fid: bytes or None (unreadable)} of existing ids.
    A target reuses the existing file that holds exactly its bytes (another profile's, its own, or one an
    interrupted run left); else it takes the lowest id that is proven free (does not exist, no profile names
    it), and only when none is left one of this profile's own files that no other profile names (rewritten
    in place: a remap file is one packet). The map always gets a free id (never the live map's). reserved:
    {id: bytes} a copy of a profile as found holds (found_ids): reset writes them back with those bytes, so such an
    id is taken only for exactly those bytes (first, before other free ids), never for anything else.
    -> (remap ids per target, amap id, [ids to write], stale ids of this profile no profile names after)."""
    contents = contents or {}
    by_bytes = {}
    for f in sorted(contents):
        if f in bp.OWN and f in existing and f != old_amap and contents[f] is not None:
            by_bytes.setdefault(contents[f], f)
    remaps, write, need = [], [], []
    for t in targets:
        f = by_bytes.get(bp.remap_file(*t))
        remaps.append(f)
        if f is None:
            need.append(len(remaps) - 1)
    reserved = dict(reserved or {})
    for i, t in enumerate(targets):            # a free id a copy as found holds with exactly these bytes
        if remaps[i] is None:
            f = next((f for f in sorted(reserved) if reserved[f] == bp.remap_file(*t) and f not in existing
                      and f not in others and f not in mine and f != old_amap and f not in remaps), None)
            if f is not None:
                remaps[i] = f
                write.append(f)
                need.remove(i)
    used = {f for f in remaps if f is not None}
    free = [f for f in bp.OWN if f not in existing and f not in others and f not in mine and f != old_amap
            and f not in reserved]
    reuse = [f for f in bp.OWN if f in mine and f in existing and f not in others and f != old_amap and f not in used
             and f not in reserved]
    n_free = min(len(need), len(free) - 1)
    if n_free < 0 or n_free + len(reuse) < len(need):
        raise Refused(f"not enough usable ids in {bp.OWN.start}-{bp.OWN.stop - 1}: {len(free)} free and "
                      f"{len(reuse)} of this profile's own, need {len(need)} new files and a free one for the "
                      f"map; run reset first")
    picked = free[:n_free] + reuse[:len(need) - n_free]
    for i, f in zip(need, picked):
        remaps[i] = f
        write.append(f)
    amap = free[n_free]
    stale = sorted(f for f in mine if f in bp.OWN and f not in remaps and f != amap and f not in others)
    return remaps, amap, write, stale


# ---------------------------------------------------------------- typing (no device)
def key_code(index):
    """HID usage a key index sends: 4-101 are the usage itself, 105-111 the modifiers 0xE0-0xE6;
    None for keys without a keyboard code (JIS 115-119, Fn 122)."""
    if 4 <= index <= 101:
        return index
    if 105 <= index <= 111:
        return 0xE0 + index - 105
    return None


def typing_keys(km, phys):
    """[(key index, HID usage)] for each key the key-mapping file lists that has a keyboard code,
    without the keys the physical layout (property 0x0041) lacks. Refused for an unknown layout."""
    if phys not in NOT_ON_LAYOUT:
        raise Refused(f"physical layout {phys} (property 0x0041) is not known to this tool "
                      f"(known: 1 ANSI, 2 ISO); nothing written")
    return [(i, key_code(i)) for i in range(len(km) - 2)
            if km[2 + i] and key_code(i) is not None and i not in NOT_ON_LAYOUT[phys]]


def typing_plan(km, phys, entries, strip=False):
    """The profile's assignment-map entries split for typing. The user's actions (every action whose
    file is not a pool file) stay verbatim and win per flag: a key gets its own code (flag 0) unless the
    user has a flag-0 action on it, and its factory Fn row (FN_LAYER, flag FLAG_FN) unless the user has
    a flag-FN action on it. Pool actions are this tool's and are planned again; strip: a layout's actions
    (bp.OWN) go too (a gamepad profile of this tool that becomes a typing one without its original).
    -> (keep [(key, user's actions)], [(key, usage)], [(key, Fn usage)], distinct remap targets)."""
    keep = [(key, [a for a in acts if not (tool_id(a[1]) if strip else a[1] in bp.POOL)]) for key, acts in entries]
    keep = [(key, acts) for key, acts in keep if acts]
    flags = {key: {a[0] for a in acts} for key, acts in keep}
    keys = typing_keys(km, phys)
    ident = [(key, c) for key, c in keys if 0 not in flags.get(key, ())]
    fn = [(key, FN_TARGETS[key]) for key, _c in keys if key in FN_TARGETS and FLAG_FN not in flags.get(key, ())]
    targets = list(dict.fromkeys((bp.R_KEYBOARD, c) for _k, c in ident + fn))
    return keep, ident, fn, targets


def typing_map(keep, ident, fn, ids):
    """v3 assignment map: the user's keys first, each as our flag-0 action (if any), then the user's
    actions in their order, then our Fn action (if any); then the keys only this tool assigns.
    ids: {(remap type, usage): pool file id}."""
    def act(flag, usage):
        return [(flag, ids[(bp.R_KEYBOARD, usage)], bp.OPT_PRESS_RELEASE, 0)]
    own, fnd = dict(ident), dict(fn)
    entries = [(key, (act(0, own[key]) if key in own else []) + acts + (act(FLAG_FN, fnd[key]) if key in fnd else []))
               for key, acts in keep]
    theirs = {key for key, _a in keep}
    entries += [(key, act(0, c) + (act(FLAG_FN, fnd[key]) if key in fnd else []))
                for key, c in ident if key not in theirs]
    return bp.assignment_map([], entries)


def check_typing_keymap(old, new):
    """Independent of keymap_file: typing may only clear bit0 or bit1 of key bytes."""
    if len(old) != len(new) or old[:2] != new[:2] or any((o ^ n) & ~3 or n & ~o for o, n in zip(old, new)):
        raise Refused("internal: the key-mapping write would change more than bits 0 and 1 of keys")


# ---------------------------------------------------------------- backups (no device)
def sha1(b):
    return hashlib.sha1(b).hexdigest()


def write_backup(dirpath, files, meta):
    """files: {fid: bytes}; meta: manifest fields. Refuses an existing non-empty directory."""
    if os.path.exists(dirpath) and (not os.path.isdir(dirpath) or os.listdir(dirpath)):
        raise Refused(f"backup: {dirpath} already exists; refusing to overwrite")
    os.makedirs(dirpath, exist_ok=True)
    for fid, data in sorted(files.items()):
        with open(os.path.join(dirpath, f"{fid}.bin"), "xb") as f:
            f.write(data)
    man = dict(meta, format=1, files=[{"id": fid, "size": len(d), "sha1": sha1(d)}
                                      for fid, d in sorted(files.items())])
    with open(os.path.join(dirpath, "manifest.json"), "x", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
        f.write("\n")
    return man


def new_backup_dir(store, tail):
    """A backup folder name not taken yet: backup-YYYYmmdd-HHMMSS<tail>, then -2, -3 ... after it (two backups in one
    second, L5 of an earlier review; find_backups orders equal times by name, so the later one wins)."""
    stem = os.path.join(store, f"backup-{time.strftime('%Y%m%d-%H%M%S')}{tail}")
    d, n = stem, 1
    while os.path.exists(d):
        n += 1
        d = f"{stem}-{n}"
    return d


def read_backup(dirpath, profile=None):
    """-> (manifest, {fid: bytes}); each file is checked against the manifest's size and sha1.
    A directory without manifest.json but with 15.bin (a raw dump) needs profile (1-5)."""
    mpath = os.path.join(dirpath, "manifest.json")
    if os.path.exists(mpath):
        with open(mpath, encoding="utf-8") as f:
            man = json.load(f)
        files = {}
        for e in man["files"]:
            try:
                with open(os.path.join(dirpath, f"{e['id']}.bin"), "rb") as f:
                    d = f.read()
            except OSError:
                raise Refused(f"backup {dirpath} is incomplete: its file {e['id']}.bin cannot be read; "
                              f"nothing written (name another backup folder)")
            if len(d) != e["size"] or sha1(d) != e["sha1"]:
                raise Refused(f"backup {dirpath}: file {e['id']} does not match its manifest")
            files[e["id"]] = d
        if profile is not None and man["profile_index"] != profile:
            raise Refused(f"backup {dirpath} is of profile {man['profile_index']}, not {profile}")
        check_complete(dirpath, man, files)
        return man, files
    if not os.path.exists(os.path.join(dirpath, "15.bin")):
        raise Refused(f"backup: {dirpath} has neither manifest.json nor 15.bin")
    if profile is None:
        raise Refused(f"backup {dirpath} has no manifest; name its profile with --profile N")
    raw = {}
    for p in glob.glob(os.path.join(dirpath, "*.bin")):
        name = os.path.basename(p)[:-4]
        if name.isdigit():
            with open(p, "rb") as f:
                raw[int(name)] = f.read()
    plist = bp.parse_profiles_list(raw[15])
    absent = set()
    files = collect(raw.get, plist, profile, absent)
    return manifest_meta(plist, profile, files, "unknown", absent), files


def check_complete(dirpath, man, files):
    """Refused unless the backup holds its profile file, that profile's key-mapping file and every file
    the profile and its assignment map name, except those the keyboard said did not exist (manifest
    "absent"). A backup is complete or it is not a backup."""
    pfid, absent = man.get("profile_fid"), set(man.get("absent") or ())
    prof = files.get(pfid)
    if prof is None:
        raise Refused(f"backup {dirpath} is incomplete: it has no copy of profile file {pfid}; nothing written")
    want = set(bp.profile_refs(prof))
    amap = files.get(bp.field(prof, bp.AMAP_OFS))
    if amap:
        try:
            want |= {fid for _k, acts in bp.parse_assignment_map(amap) for _f, fid, _o, _d in acts}
        except ValueError:
            pass                 # a map format this tool does not know: collect saved the map, not its targets
    kfid = bp.field(prof, bp.KEYMAP_OFS)
    missing = sorted({f for f in want if f not in files and f not in absent} | ({kfid} - set(files)))
    if missing:
        raise Refused(f"backup {dirpath} is incomplete: files {missing} are not in it; nothing written "
                      f"(move that folder away or name another backup)")


def collect(read, plist, profile, absent=None):
    """Profile `profile` of file 15 and every file it and its assignment map reference -> {fid: bytes}.
    read(fid) -> bytes, None (the file does not exist: left out and added to the set `absent`), or
    bp.Unreadable (no clean answer): then Refused, an incomplete copy is never a backup."""
    if not 1 <= profile <= len(plist):
        raise Refused(f"profile {profile} does not exist (the keyboard has {len(plist)})")
    pfid = plist[profile - 1]
    files = {}
    absent = set() if absent is None else absent

    def get(fid):
        if fid not in files and fid not in absent:
            try:
                d = read(fid)
            except bp.Unreadable as e:
                raise Refused(f"{e} (it may be busy with another program); no backup of profile {profile} "
                              f"made, nothing written")
            if d is None:
                absent.add(fid)
            else:
                files[fid] = d
        return files.get(fid)
    get(15)
    prof = get(pfid)
    if prof is None:
        raise Refused(f"profile file {pfid} cannot be read")
    for fid in bp.profile_refs(prof):
        get(fid)
    amap = files.get(bp.field(prof, bp.AMAP_OFS))
    if amap:
        try:
            for _key, acts in bp.parse_assignment_map(amap):
                for _flag, fid, _o, _d in acts:
                    get(fid)
        except ValueError:
            pass                 # unknown map format: the map itself is saved, its targets are not
    return files


def manifest_meta(plist, profile, files, usb_pid, absent=()):
    pfid = plist[profile - 1]
    prof = files[pfid]
    return {"created": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "usb_pid": usb_pid, "profile_index": profile, "profile_fid": pfid,
            "keymap_fid": bp.field(prof, bp.KEYMAP_OFS), "assignment_map_fid": bp.field(prof, bp.AMAP_OFS),
            "absent": sorted(absent)}


def clean_backup(man):
    """True when a backup holds no file of this tool and its profile did not point at one: it was
    taken before apply or typing wrote the profile. A copy marked as found (AS_FOUND) never is."""
    try:
        if man.get(AS_FOUND):
            return False
        return not any(tool_id(e["id"]) for e in man["files"]) and not tool_id(man.get("assignment_map_fid") or 0)
    except (KeyError, TypeError, AttributeError):
        return False


def manifest(dirpath):
    """A backup folder's manifest.json -> dict, or None when it cannot be read."""
    try:
        with open(os.path.join(dirpath, "manifest.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError):
        return None
    return man if isinstance(man, dict) else None


# ---------------------------------------------------------------- pending-operation markers (no device)
# A marker pending-<profile file id>.json in the data folder is written before a command's first write
# to that profile and deleted after its last verify (playbook rule SG2). While it exists the profile may
# be half-written: backup refuses to take a new "original" of it, apply, typing and restore use the
# backup the marker names, status names it, and the next command puts host mode back and cycles.
# hostmode-left.json: a run could not take the keyboard out of host-controlled mode.
# unfinished-run.json: which of the two one-action commands (setup, reset) began to change the keyboard, the switch of
# gamepad mode included, and has not done all it is for, so that status and every hint name the command that finishes it
# (WriteGate.begin; a marker names only the step it was in).
HOSTMODE_MARKER = "hostmode-left.json"
RUN_FILE = "unfinished-run.json"
GAME_FILE = "game-mode.json"  # GAME_PROPS as the first setup that switched one off found them; reset deletes it
RUNS = {"setup": "finish it: gamepad.py setup, or undo it: gamepad.py reset", "reset": "finish it: gamepad.py reset"}
AS_FOUND = "as_found"       # manifest field: a copy of a profile as this tool found it, not its original


def marker_path(store, pfid):
    return os.path.join(store, f"pending-{pfid}.json")


def marker_fid(path):
    """The profile file id in a marker's file name, or None when the name is not one this tool writes."""
    name = os.path.basename(path)[len("pending-"):-len(".json")]
    return int(name) if name.isascii() and name.isdigit() else None


def read_markers(store):
    """-> {profile file id: marker dict}; a marker that cannot be parsed, or whose fields have the wrong
    type (hand-edited), still counts with command and backup unknown. Files whose name holds no profile
    file id are not markers (odd_markers names them)."""
    out = {}
    for p in glob.glob(os.path.join(store, "pending-*.json")):
        fid = marker_fid(p)
        if fid is None:
            continue
        try:
            with open(p, encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            m = None
        if not (isinstance(m, dict) and isinstance(m.get("backup"), (str, type(None)))
                and isinstance(m.get("profile"), int) and isinstance(m.get("command", ""), str)):
            m = {"command": "unknown", "profile_fid": fid, "backup": None,
                 "profile": m.get("profile") if isinstance(m, dict) and isinstance(m.get("profile"), int) else "?"}
        out[fid] = m
    return out


def marker_hold(marker):
    """{key: actuation distance} that the interrupted apply was leaving as it is (write_marker's hold)."""
    hold = (marker or {}).get("hold")
    if not isinstance(hold, dict):
        return {}
    return {int(key): d for key, d in hold.items() if key.isascii() and key.isdigit() and isinstance(d, int)
            and not isinstance(d, bool) and 0 <= d <= 255}


def marker_kept(marker):
    """{fid: bytes} that an interrupted put-back was leaving in place of its backup's (write_marker's kept); {} for a marker
    of an earlier version."""
    kept = (marker or {}).get("kept")
    try:
        return {int(fid): bytes.fromhex(d) for fid, d in kept.items()} if isinstance(kept, dict) else {}
    except (TypeError, ValueError):
        return {}


def marker_layout(marker):
    """The name of the shipped layout an interrupted apply was writing, else None."""
    path = (marker or {}).get("layout")
    name = os.path.splitext(os.path.basename(path))[0] if isinstance(path, str) else None
    return name if marker and marker.get("command") == "apply" and name in LAYOUT_NAMES else None


def odd_markers(store):
    """Names of pending-*.json files in the data folder that this tool did not write (no profile file id)."""
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(store, "pending-*.json"))
                  if marker_fid(p) is None)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_undoable(path, data):
    """write_json -> a function that puts the file back as it was before (none, or an earlier run's)."""
    try:
        with open(path, "rb") as f:
            before = f.read()
    except FileNotFoundError:
        before = None
    write_json(path, data)

    def undo():
        if before is None:
            if os.path.exists(path):
                os.remove(path)
            return
        with open(path + ".tmp", "wb") as f:
            f.write(before)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)
    return undo


def write_run(store, command, game=()):
    """Record that setup or reset is unfinished (game: setup did all but switch these settings of Game Mode off,
    game_off "open") -> the undo for a run that changed nothing (write_undoable)."""
    return write_undoable(os.path.join(store, RUN_FILE), {
        "command": command, "game": list(game),
        "started": datetime.datetime.now().astimezone().isoformat(timespec="seconds")})


def run_record(store):
    """RUN_FILE's fields; {} without a usable record."""
    try:
        with open(os.path.join(store, RUN_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def read_run(store):
    """"setup" or "reset" when that command began to change the keyboard and did not finish, else None. Without a usable
    record: the command of the newest marker, so that every hint names the same one."""
    c = run_record(store).get("command")
    if isinstance(c, str) and c in RUNS:
        return c
    runs = [(str(m.get("started", "")), m["run"]) for m in read_markers(store).values() if m.get("run") in ("setup", "reset")]
    return max(runs)[1] if runs else None


def clear_run(store):
    try:
        os.remove(os.path.join(store, RUN_FILE))
    except FileNotFoundError:
        pass


def read_game(store):
    """{property: 0 or 1} as setup found them (GAME_FILE); {} without a usable record."""
    try:
        with open(os.path.join(store, GAME_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    d = d if isinstance(d, dict) else {}
    return {p: d[f"{p:#06x}"] for p in GAME_PROPS if type(d.get(f"{p:#06x}")) is int and d[f"{p:#06x}"] in (0, 1)}


def write_game(store, values):
    """Record values, or delete the record when there are none."""
    path = os.path.join(store, GAME_FILE)
    if values:
        write_json(path, {f"{p:#06x}": v for p, v in values.items()})
    elif os.path.exists(path):
        os.remove(path)


def game_left(store, values):
    """The names of Game Mode's own settings that a setup could not switch off (write_run's game) and that still cannot be
    read (values: game_values now): one that can be read tells by itself whether it is on (game_on)."""
    left = run_record(store).get("game")
    return [n for p, n in GAME_PROPS.items() if isinstance(left, list) and n in left and values.get(p) is None]


def write_marker(store, ctx, command, backup_dir, layout=None, hold=None, run=None, kept=None):
    """Write the marker (hold: {key: actuation distance} that the run leaves as it is, apply_one; run: "setup" or
    "reset" when the step is part of that command, else None; kept: {fid: bytes} a put-back leaves other than the backup has
    them, with the user's later changes: the run that finishes it writes the same); -> a function that
    puts the marker file back as it was before (none, or an earlier run's), for a command that turns out to have
    written nothing."""
    return write_undoable(marker_path(store, ctx["fid"]), {
        "command": command, "profile": ctx["profile"], "profile_fid": ctx["fid"], "backup": backup_dir,
        "layout": layout, "hold": hold or {}, "run": run,
        "kept": {str(fid): d.hex() for fid, d in (kept or {}).items()},
        "started": datetime.datetime.now().astimezone().isoformat(timespec="seconds")})


def clear_marker(store, pfid):
    try:
        os.remove(marker_path(store, pfid))
    except FileNotFoundError:
        pass


def host_left(store):
    return os.path.exists(os.path.join(store, HOSTMODE_MARKER))


def clear_host_left(store):
    try:
        os.remove(os.path.join(store, HOSTMODE_MARKER))
    except FileNotFoundError:
        pass


def marker_text(m, ways=True, run=None):
    """One clause: what was interrupted and (ways) how to finish or undo it: for a step of setup or reset that
    command (run: the one that is unfinished now, read_run, when it is another one since), never the step's own."""
    p, c = m.get("profile", "?"), m.get("command", "unknown")
    if ways and m.get("run") in RUNS:
        name = run or m["run"]
        what = "setup stopped while changing" if name == "setup" else "reset stopped while putting back"
        return f"{what} profile {p} ({m.get('started', 'time unknown')}); {RUNS[name]}"
    what = f"{c} on profile {p} was interrupted ({m.get('started', 'time unknown')})"
    if not ways:
        return what
    if c == "reset":                              # make_plain
        return what + "; finish it: gamepad.py reset"
    again = {"typing": f"gamepad.py typing --profile {p}", "restore": f"gamepad.py restore --profile {p}",
             "apply": f"gamepad.py apply {m.get('layout') or 'LAYOUT'} --profile {p}"}.get(c)
    return (what + "; finish it: "
            + (f"{again}, or undo it: " if again and c != "restore" else "") + f"gamepad.py restore --profile {p}")


def find_backups(store, profile_fid):
    """Backup directories in store for this profile file; the first is the one restore writes back:
    the newest clean backup (clean_backup), else the oldest. Then the other clean ones newest first,
    then the rest oldest first."""
    out = []
    for m in glob.glob(os.path.join(store, "backup-*", "manifest.json")):
        try:
            with open(m, encoding="utf-8") as f:
                man = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(man, dict) and man.get("profile_fid") == profile_fid:
            out.append((str(man.get("created", "")), os.path.dirname(m), clean_backup(man)))
    out.sort()
    return [d for _c, d, ok in reversed(out) if ok] + [d for _c, d, ok in out if not ok]


# ---------------------------------------------------------------- shortcuts (no device)
def cmd_install_shortcuts(home=None):
    return "OK wrote " + " ".join(osplat.install_shortcuts(SCRIPT, home))


def cmd_uninstall_shortcuts(home=None):
    gone = osplat.uninstall_shortcuts(home)
    return "OK removed " + (" ".join(gone) if gone else "nothing (no shortcuts found)")


def cmd_keys():
    return ("OK\nkeys: " + " ".join(KEYS) + "\ncontrols: " + " ".join(CONTROLS) +
            "\nkeyboard targets: " + " ".join("key:" + n for n in KEY_TARGETS) +
            f"\nkeyboard shortcuts: {SHORTCUT}, for example keys:lctrl+2; modifiers: " + " ".join(MODIFIERS))


# ---------------------------------------------------------------- device
def usb_pid():
    return osplat.usb_pid((PID_NORMAL, PID_PAD))


def pad_node():
    return osplat.pad_present()


def open_kb():
    """bp.Kb on the platform's vendor interface; opening errors become one plain sentence."""
    try:
        return bp.Kb()
    except PermissionError as e:
        raise NoAccess(f"cannot open the keyboard (permission denied): {osplat.permission_hint}") from e
    except FileNotFoundError as e:
        raise NotFound(NOT_FOUND) from e
    except OSError as e:
        raise NotFound(f"cannot open the keyboard ({e.strerror or e}); unplug and replug it, then try again") from e


def start_session(k):
    try:
        return k.start()
    except RuntimeError as e:       # no reply, or a reply to someone else's session start
        if k.foreign or osplat.vendor_holders():
            raise Busy(BUSY) from e
        raise NoAnswer(NO_ANSWER) from e


class Session:
    """A Bragi host session; always stopped and closed."""
    def __enter__(self):
        if usb_pid() is None:
            raise Refused(NOT_FOUND)
        self.k = open_kb()
        try:
            start_session(self.k)
        except Exception:
            self.k.close()
            raise
        return self.k

    def __exit__(self, *exc):
        for f in (self.k.stop, self.k.close):
            try:
                f()
            except OSError:
                pass


class HostMode:
    """Operating mode 2 (host controlled) for writes, always back to 1 (self operated) after: tried 3
    times; if it stays 2 the error says so (after the command's own error, never instead of it) and
    hostmode-left.json in the data folder makes the next command put it back first.
    mark: writes the command's pending marker before the switch, so a run killed right after it leaves
    a marker that makes host mode this tool's own (WriteGate); -> the undo for a switch that failed.
    run: "setup" or "reset" when that command writes (the error then names it as the way on)."""
    def __init__(self, k, store, mark=None, run=None):
        self.k, self.store, self.mark, self.run = k, store, mark, run

    def __enter__(self):
        undo = self.mark() if self.mark else None
        try:
            self.k.setprop(P_MODE, 2)
        except RuntimeError as e:
            self.__exit__(type(e), e, None)        # it may have landed: leave host mode again
            if undo:
                undo()                             # nothing was written: the marker goes back as it was
            raise

    def leave(self):
        last = None
        for _ in range(3):
            try:
                self.k.setprop(P_MODE, 1)
                return None
            except RuntimeError as e:
                last = e
        return last

    def __exit__(self, _t, e, _tb):
        err = self.leave()
        if err is None:
            return False
        write_json(os.path.join(self.store, HOSTMODE_MARKER), {"error": str(err)})
        note = (f"{WRITING_LEFT} ({err}); gamepad.py {self.run} puts it back first" if self.run else
                f"{HOST_LEFT} ({err}); the next apply, typing, restore, on or off puts it back first")
        if e is not None:
            e.args = (f"{e}; {note}",)
            return False
        raise RuntimeError(note)


class WriteGate:
    """Runs once, right before a command's first write: Busy when another program talks to the keyboard
    (it has the interface open, or its session's packets arrive), or when the keyboard is host-controlled
    without a marker of this tool (left so by a run whose data folder is gone, or by other software); puts the keyboard back to self-operated mode when an interrupted
    run of this tool left it host-controlled. Only reads unless it puts host mode back.
    fids: the profile files this command may write; only a marker of one of them (or hostmode-left.json)
    makes host-controlled mode this tool's own, so a stale marker of another profile does not hide
    another program.
    run: "setup" or "reset": recorded as unfinished once the checks passed (begin)."""
    def __init__(self, k, store, fids=(), run=None):
        self.k, self.store, self.done, self.note, self.fids, self.run = k, store, False, "", set(fids), run
        self.undo = None                         # begin's: the run's record as it was before

    def begin(self):
        """Record the run (write_run), once: before the first thing it changes, the switch of gamepad mode included."""
        if self.run and self.undo is None:
            self.undo = write_run(self.store, self.run)

    def check(self):
        """The checks alone, only reading: Busy as above, else the keyboard's operating mode (GET P_MODE)."""
        holders = osplat.vendor_holders()
        if holders:
            raise Busy(f"the keyboard is busy with another program ({', '.join(holders)} has it open); "
                       f"close it and try again; nothing written",
                       ", ".join(sorted({h.split(" (pid ")[0] for h in holders})))
        if self.k.listen():
            raise Busy("the keyboard is busy with another program (its packets arrive on the command "
                       "channel, e.g. Web Hub open in a browser); close it and try again; nothing written")
        mode = self.k.get(P_MODE)
        if mode is not None and mode[0] == 2:
            markers = read_markers(self.store)
            if not (host_left(self.store) or self.fids & set(markers)):
                run = read_run(self.store)
                other = "".join(f" (an interrupted run of this tool may have left it so: {marker_text(m, run=run)})"
                                for _f, m in sorted(markers.items()))
                raise Busy("the keyboard is still in its writing mode, and no other program was found using it: an "
                           "interrupted change may have left it so; unplug and replug the keyboard, then try again"
                           + other + "; nothing written", None)
        return mode

    def __call__(self):
        if self.done:
            return self.note
        mode = self.check()
        if mode is not None and mode[0] == 2:
            self.k.setprop(P_MODE, 1)
            self.note = f"first put the keyboard back from {'its writing' if self.run else 'host-controlled'} mode"
        if mode is not None:
            clear_host_left(self.store)
        self.begin()
        self.done = True
        return self.note


def profile_ctx(k, profile=None):
    """Profile N (1-5) = the Nth id in file 15; None = the active one (GET 0x006e).
    SET 0x006e is never used: it changes the reported index without loading the profile."""
    raw15 = k.read_file(15)
    if raw15 is None:
        raise Refused("cannot read the profiles list (file 15)")
    plist = bp.parse_profiles_list(raw15)
    if profile is None:
        act = k.get(P_ACTIVE)
        if act is None:
            raise Refused("cannot read the active profile; name it with --profile N")
        profile = act[0] + 1
    if not 1 <= profile <= len(plist):
        raise Refused(f"profile {profile} does not exist (the keyboard has {len(plist)})")
    pfid = plist[profile - 1]
    prof = k.read_file(pfid)
    if prof is None or len(prof) < 16:
        raise Refused(f"cannot read profile file {pfid}")
    return {"plist": plist, "profile": profile, "fid": pfid, "prof": prof,
            "amap_fid": bp.field(prof, bp.AMAP_OFS), "keymap_fid": bp.field(prof, bp.KEYMAP_OFS)}


UNKNOWN_HINT = "the keyboard did not answer; it may be busy with another program; nothing written"


def chain(k, prof, who):
    """Ids a profile file references, plus the ids its assignment map references. A map that cannot be
    read or parsed is unknown, never "references nothing": Refused (who: "profile N")."""
    ids = set(bp.profile_refs(prof))
    amap_fid = bp.field(prof, bp.AMAP_OFS)
    if not amap_fid:
        return ids
    try:
        amap = k.read_strict(amap_fid)
    except bp.Unreadable:
        raise Refused(f"cannot read assignment map {amap_fid} of {who} to see which files it uses ({UNKNOWN_HINT})")
    if amap is None:
        return ids               # the keyboard says the map does not exist: it names nothing
    try:
        ids |= {fid for _k, acts in bp.parse_assignment_map(amap) for _f, fid, _o, _d in acts}
    except ValueError as e:
        raise Refused(f"assignment map {amap_fid} of {who} has a form this tool does not know ({e}), so the "
                      f"files it uses are unknown; nothing written")
    return ids


def lighting_files(k, plist):
    """Ids of every profile's lighting list file and of the effect files the lists name, as the keyboard has them now:
    the user's, never written or deleted by this tool, also when an id lies in one of its ranges (Web Hub takes any free
    one). Refused when one gives no clean answer."""
    out = set()
    for i, fid in enumerate(plist, 1):
        prof = k.read_file(fid)
        if prof is None:
            raise Refused(f"cannot read profile file {fid} to see which ids it uses ({UNKNOWN_HINT})")
        lid = bp.field(prof, bp.LIGHTING_OFS)
        if lid:
            out |= {lid, *bp.lighting_effects(read_or_refuse(k, lid, f"profile {i}, lighting"))}
    return out


def ownership(k, ctx):
    """-> (mine, others, existing): tool ids (bp.OWN, bp.POOL) this profile uses, ids any other
    profile uses and every lighting file (lighting_files), tool ids that exist on the device. Refused when any of it
    is unknown (a profile, a map or an existence probe without a clean answer)."""
    lit = lighting_files(k, ctx["plist"])
    others = set(lit)
    for i, fid in enumerate(ctx["plist"]):
        if i + 1 != ctx["profile"]:
            p = k.read_file(fid)
            if p is None:
                raise Refused(f"cannot read profile file {fid} to see which ids it uses ({UNKNOWN_HINT})")
            others |= chain(k, p, f"profile {i + 1}") | {fid}
    mine = {f for f in chain(k, ctx["prof"], f"profile {ctx['profile']}") if tool_id(f)} - lit
    try:
        existing = {f for f in TOOL_IDS if k.file_exists(f)}
    except bp.Unreadable as e:
        raise Refused(f"{e} ({UNKNOWN_HINT})")
    return mine, others, existing


def layout_of(k, ctx):
    """-> {"kind": "none"|"ours"|"other", "keys": n or None (unknown), "map": fid or None}."""
    fid = ctx["amap_fid"]
    if not fid:
        return {"kind": "none", "keys": 0, "map": None}
    amap = k.read_file(fid)
    try:
        entries = bp.parse_assignment_map(amap) if amap else None
    except ValueError:
        entries = None
    # a pool map with only the user's assignments (make_plain) is not a layout of this tool
    ours = tool_id(fid) and (fid in bp.OWN or entries is None or any(tool_id(a[1]) for _k, acts in entries for a in acts))
    return {"kind": "ours" if ours else "other", "keys": None if entries is None else len(entries), "map": fid}


def cmd_status(profile=None, store=None):
    store = store or osplat.data_dir()
    pid = usb_pid()
    if pid is None:
        return "FAIL " + NOT_FOUND
    with Session() as k:
        k.use_cache()                            # only reads: each file once
        act = k.get(P_ACTIVE)
        mode = k.get(P_MODE)
        value = pad_value(k)
        game = game_values(k)
        ctx = profile_ctx(k, profile)
        lay = layout_of(k, ctx)
        words = []
        for fid in ctx["plist"]:
            prof = k.read_file(fid)
            words.append(profile_word(k, prof) if prof else "unknown")
        facts = setup_facts(k, ctx["plist"], store)
        pr = proposal(k, ctx["plist"], store)
        press = press_facts(k, ctx["plist"], store, dest_of(pr))
    run, before = read_run(store), read_game(store)
    n = "unknown" if lay["keys"] is None else lay["keys"]
    if lay["kind"] == "none":
        layout = "none"
    elif lay["kind"] == "ours":
        layout = f"ours ({n} keys, map {lay['map']})"
    else:
        layout = f"not ours (map {lay['map']})"
    return (f"OK pid={pid} mode={'gamepad' if pid == PID_PAD else 'normal'} "
            f"active_profile={act[0] + 1 if act else 'unknown'} profile={ctx['profile']} (file {ctx['fid']}) "
            f"layout={layout} pad={pid == PID_PAD and pad_node() or 'none'} value={'unknown' if value is None else value} "
            f"profiles={' '.join(f'{i}:{w}' for i, w in enumerate(words, 1))}"
            + f"; keyboard's game mode: {game_text(game)}" + (f" (before setup: {game_text(before)})" if before else "")
            + "; layouts: " + (" ".join(f"{n}={p} ({fn_key(p)})" for p, n in sorted(pr["on"].items())) or "none")
            + "; proposal: " + proposal_text(pr)
            # host-controlled mode without a record of this tool is another program's (pending_warning says so)
            + "; setup: " + verdict_text(setup_verdict(pid == PID_PAD, [f[0] for f in facts],
                                                       bool(read_markers(store)) or host_left(store),
                                                       [f[1] for f in facts], dest_of(pr), pr["on"], pr["since"], press,
                                                       value, run, game_on(game), game_left(store, game)))
            + plain_warning(pid, value, act, words)
            + pending_warning(store, mode))


def pending_warning(store, mode):
    """The status line's notes on interrupted runs (markers) and on host-controlled mode; only reads."""
    markers, run = read_markers(store), read_run(store)
    out = "".join(f"; interrupted: {marker_text(m, run=run)}" for _f, m in sorted(markers.items()))
    out += "".join(f"; ignored: {n} (not a file this tool wrote)" for n in odd_markers(store))
    if mode is not None and mode[0] == 2 and not (run and (markers or host_left(store))):    # else run puts it back
        out += ("; warning: " + HOST_LEFT + (", left by an interrupted run of this tool; the next apply, typing, "
                                             "restore, on or off puts it back" if markers or host_left(store)
                                             else ": another program is writing to it" if osplat.vendor_holders()
                                             else "; no other program was found using it, so an interrupted change may "
                                                  "have left it so: unplug and replug the keyboard"))
    return out


def plain_warning(pid, value, act, words):
    """The status line's warning when gamepad mode is on without the flag that keeps other keys typing (an earlier
    version's value 1, or the flag was lost) and the active profile is plain. value None (not read): no claim."""
    n = act[0] + 1 if act else None
    if pid != PID_PAD or value in (None, PAD_ON) or n is None or not 1 <= n <= len(words) or words[n - 1] != "plain":
        return ""
    return (f"; warning: gamepad mode is on without the setting that keeps other keys typing, so the active profile {n} "
            f"types nothing; run: gamepad.py setup")


def wait_for(pid, timeout=20):
    t = time.time()
    while time.time() - t < timeout:
        if usb_pid() == pid and osplat.vendor_present():
            time.sleep(0.5)
            return True
        time.sleep(0.5)
    return False


def pad_value(k):
    """Property 0x011a as the keyboard has it now (0 off, PAD_ON as this tool sets it, 1 as earlier versions did), in the
    open session k; None when it gives no answer. The one place that reads it."""
    v = k.get(P_GAMEPAD)
    return v[0] if v else None


def game_values(k):
    """{property: value, or None without an answer} of GAME_PROPS in the open session k."""
    out = {}
    for p in GAME_PROPS:
        v = k.get(p)
        out[p] = v[0] if v else None
    return out


def game_on(values):
    """The names of Game Mode's own settings that are on (game_values), which setup switches off."""
    return [GAME_PROPS[p] for p, v in values.items() if v == 1]


def game_text(values):
    """{property: value} -> 'own press depth on, own Rapid Trigger off' for the status line."""
    words = {0: "off", 1: "on", None: "unknown"}
    return ", ".join(f"own {GAME_SHORT[p]} {words.get(v, v)}" for p, v in values.items())


def game_set(k, want, gate):
    """SET each property of want {property: 0 or 1} that reads otherwise, and read it back; gate() (WriteGate) runs
    before the first SET. Never raises for a keyboard or gate that fails: -> {"done": [names], "failed": [names],
    "kept": {property: value} of want that did not land, "details": [text], "other": Busy.other of a gate that found
    another program, else None}."""
    out = {"done": [], "failed": [], "kept": {}, "details": [], "other": None}
    for p, v in want.items():
        try:
            now = k.get(p)
            if now and now[0] == v:
                continue
            gate()
            k.setprop(p, v)
            back = k.get(p)
            if not back or back[0] != v:
                raise RuntimeError(f"it reads {back[0] if back else 'nothing'} after the write")
            out["done"].append(GAME_PROPS[p])
            out["details"].append(f"Game Mode {GAME_PROPS[p]} override ({p:#06x}) set to {v}")
        except (RuntimeError, OSError) as e:
            out["failed"].append(GAME_PROPS[p])
            out["other"] = getattr(e, "other", out["other"])
            out["kept"][p] = v
            out["details"].append(f"Game Mode {GAME_PROPS[p]} override ({p:#06x}) not set to {v}: {e}")
    return out


def game_off(k, store, gate):
    """setup: Game Mode's own settings off (GAME_PROPS), so that the gamepad profiles work the same with Game Mode on.
    What was found is recorded before the first write, and a value already recorded is never replaced (a later setup finds
    this tool's own 0). -> game_set's result; a setting that cannot be read, or holds a value reset could not write
    back, is left alone and counts as failed. "open": the names of those that a later press can still switch off, so not
    one with such a value or one the keyboard answers that it does not have."""
    try:
        found = game_values(k)
        want = {p: 0 for p, v in found.items() if v == 1}
        if want:
            write_game(store, {**{p: v for p, v in found.items() if v in (0, 1)}, **read_game(store)})
        out = game_set(k, want, gate)
        out["open"] = [GAME_PROPS[p] for p, v in found.items()
                       if p in out["kept"] or (v is None and not k.answers(p))]
    except OSError as e:                         # the keyboard is gone, or the record cannot be written: no SET without it
        return {"done": [], "failed": list(GAME_PROPS.values()), "open": list(GAME_PROPS.values()), "kept": {},
                "details": [f"Game Mode overrides not changed: {e}"]}
    for p, v in found.items():
        if v not in (0, 1):
            out["failed"].append(GAME_PROPS[p])
            out["details"].append(f"Game Mode {GAME_PROPS[p]} override ({p:#06x}) left alone: "
                                  + ("it could not be read" if v is None else f"unknown value {v}"))
    return out


def game_back(k, store, gate):
    """reset: the recorded values back (read_game), then the record goes; what did not land stays recorded for the next
    reset. -> game_set's result."""
    out = game_set(k, read_game(store), gate)
    try:
        write_game(store, out["kept"])
    except OSError as e:
        out["details"].append(f"the record {GAME_FILE} could not be updated: {e}")
    return out


GAME_MODE = "keyboard's own Game Mode (Fn+G)"     # never "Game Mode" alone: on a Steam Deck that is Steam's


def own_settings(names):
    """GAME_PROPS' names -> 'press-depth (actuation) and Rapid Trigger settings'."""
    return f"{' and '.join(names)} setting{'s' if len(names) > 1 else ''}"


def read_pad_value(tries=1):
    """pad_value in a session of its own; tries: how often, 1 s apart, while the keyboard comes back from a switch.
    None when it gives no answer; Busy (another program holds the keyboard) is raised after the last try."""
    for left in reversed(range(tries)):
        try:
            with Session() as k:
                v = pad_value(k)
        except (Refused, RuntimeError, OSError):
            if not left:
                raise
            v = None
        if v is not None or not left:
            return v
        time.sleep(1)


def send_mode(value, store):
    """SET property 0x011a and wait for the keyboard to be back in that mode -> True, or False when it is not."""
    k = open_kb()
    try:
        start_session(k)
        if read_markers(store) or host_left(store):     # an interrupted run may have left host mode
            mode = k.get(P_MODE)
            if mode is not None and mode[0] == 2:
                k.setprop(P_MODE, 1)
            if mode is not None:
                clear_host_left(store)
        k.setprop(P_GAMEPAD, value)
    except OSError:
        pass            # the device re-enumerates while we talk
    finally:
        for f in (k.stop, k.close):
            try:
                f()
            except OSError:
                pass
    return wait_for(PID_PAD if value else PID_NORMAL)


def set_mode(v, store=None):
    """Gamepad mode on (v true: PAD_ON, read back after the reconnect) or off (0) -> True when it is so. A keyboard
    that kept another value than PAD_ON would leave the other keys silent: the mode is switched off again and the
    result is False. When the value cannot be read back: False, and nothing more is sent."""
    store = store or osplat.data_dir()
    if not send_mode(PAD_ON if v else 0, store):
        return False
    if not v:
        return True
    try:
        with Session() as k:
            now = pad_value(k)
    except (Refused, RuntimeError, OSError):
        now = None
    if now is not None and now != PAD_ON:
        send_mode(0, store)
    return now == PAD_ON


def settled(want, e=None):
    """The USB id once a mode switch towards want that raised e has settled: one that landed without its answer makes the
    keyboard reconnect a moment later. Busy and NoAnswer come before the switch: no wait."""
    if e is not None and not isinstance(e, (Busy, NoAnswer)) and usb_pid() != want:
        wait_for(want, 5)
        if usb_pid() is None:
            wait_for(want, 15)
    return usb_pid()


def switch_state(on, hub=False, e=None):
    """What the keyboard is in after a mode switch that failed (e: its error, None when the read-back did not show the
    mode), read now, because the failure does not tell whether the switch landed: "done" (it did), "stayed" (the mode is
    as it was), "gone" (the keyboard is not found), "unread" (the USB id does not tell, and property 0x011a gives no
    answer) or "silent" (on, without the setting that keeps the other keys typing). hub: off must read 0 (cmd_webhub)."""
    want = PID_PAD if on else PID_NORMAL
    pid = settled(want, e)
    if pid is None:
        return "gone"
    if pid != want:
        return "stayed"
    if not on and not hub:
        return "done"
    try:
        value = read_pad_value(2)
    except (Refused, RuntimeError, OSError):
        value = None
    if value is None:
        return "unread"
    if value == (PAD_ON if on else 0):
        return "done"
    return "silent" if on else "stayed"


def cmd_switch(on, hub=False):
    """The command line's on, off, toggle and webhub: cmd_onoff or cmd_webhub, a failure told by switch_state."""
    was, e = usb_pid(), None
    if was is None:
        return "FAIL " + NOT_FOUND
    try:
        msg = cmd_webhub() if hub else cmd_onoff(1 if on else 0)
        if msg.startswith("OK"):
            return msg
    except (Refused, RuntimeError, OSError) as err:
        e = err
    plain = isinstance(e, (Refused, Busy, NoAnswer, NoAccess, NotFound))      # its text is a sentence with a next step
    if plain and usb_pid() == was:                # it came before any switch
        return f"FAIL {e}"
    state = switch_state(on, hub, e)
    if state == "done":
        return "OK " + (web_hub_text() if hub else mode_text())
    if state == "gone":
        return "FAIL " + GONE
    fact = {"stayed": "gamepad mode did not switch off, so Web Hub does not find the keyboard" if hub else
                      f"gamepad mode did not switch {'on; it is off' if on else 'off; it is still on'}",
            "silent": "gamepad mode is on, but the other keys do not type in it",
            "unread": "gamepad mode is on, but whether the other keys type in it could not be checked" if on else
                      "whether gamepad mode is off could not be confirmed"}[state]
    return f"FAIL {fact}{f': {e}' if plain else '; run the same command again'}"


def mode_text():
    pid = usb_pid()
    return f"pid={pid} mode={ {PID_PAD: 'gamepad', PID_NORMAL: 'normal'}.get(pid, 'unknown')}"


def cmd_onoff(v):
    if usb_pid() is None:
        return "FAIL " + NOT_FOUND
    return f"{'OK' if set_mode(v) else 'FAIL'} {mode_text()}"


# After the mode went off for Web Hub (terminal and panel): the next step first. That the layout profiles do not type
# with the mode off was not tried on the keyboard, so nothing is claimed about them.
WEB_HUB_PAGE = "https://www.corsair.com/web-hub"


def web_hub_text(off="; gamepad mode is off for it", back="run: gamepad.py setup"):
    """What to do once gamepad mode is off for Web Hub; it names the profiles that type meanwhile (one session, only
    reads; without a clean answer it says only which kind of profile types)."""
    try:
        with Session() as k:
            k.use_cache()
            plist = profile_ctx(k, 1)["plist"]
            states = typing_states(k, plist, keymap_size(k, plist))
    except (Refused, RuntimeError, OSError):
        states = []
    ps = [p for p, s in enumerate(states, 1) if s == "types"]
    if ps and len(ps) == len(states):
        types = "every profile types"
    elif ps:
        types = f"type on {listed(ps, False).replace('profiles', 'profile').replace(' and ', ' or ')} ({', '.join(map(fn_key, ps))})"
    else:
        types = "type on a profile without a gamepad layout"
    return (f"Now open Corsair's Web Hub page ({WEB_HUB_PAGE}) in Chrome, Edge or Brave{off}. When you are done, close it "
            f"and {back}. Until then {types}.")


def cmd_webhub(**words):
    """Gamepad mode off, the state in which Corsair's Web Hub lists the keyboard; the way back is setup. Nothing is
    sent when property 0x011a reads 0 already; any other value is switched to 0 and read back (2 and 10 keep the normal
    USB id, so the id does not tell). words: web_hub_text's."""
    if usb_pid() is None:
        return "FAIL " + NOT_FOUND
    if read_pad_value() != 0 and not (set_mode(0) and read_pad_value(5) == 0):
        return f"FAIL gamepad mode does not read as off after the switch ({mode_text()})"      # switch_state tells more
    return "OK " + web_hub_text(**words)


def notify(msg):
    osplat.notify(msg)


def cmd_toggle(do_notify=False):
    pid = usb_pid()
    msg = "FAIL " + NOT_FOUND if pid is None else cmd_switch(pid != PID_PAD)
    if do_notify:
        notify(("gamepad mode ON" if usb_pid() == PID_PAD else "keyboard mode (gamepad OFF)")
               if msg.startswith("OK") else msg)
    return msg


def cmd_backup(dirpath=None, profile=None, store=None):
    store = store or osplat.data_dir()
    absent = set()
    with Session() as k:
        ctx = profile_ctx(k, profile)
        m = read_markers(store).get(ctx["fid"])
        if m is not None:
            why = f"profile {ctx['profile']} may be half-written: {marker_text(m)}; a backup now would " \
                  f"not be the original, so none was made"
            try:
                backup_for(store, ctx, m, k)
            except Blocked as e:
                raise Blocked(f"{e}. A backup now would not be the original, so none was made") from e
            raise Refused(why)
        files = collect(k.read_strict, ctx["plist"], ctx["profile"], absent)
    meta = manifest_meta(ctx["plist"], ctx["profile"], files, usb_pid(), absent)
    if dirpath is None:
        dirpath = new_backup_dir(store, "")
    write_backup(dirpath, files, meta)
    return f"OK backup of profile {ctx['profile']} (file {ctx['fid']}, {len(files)} files) in {dirpath}"


def cmd_clear_interrupted(profile, store=None):
    """Delete the marker of an interrupted run on a profile that no backup can put back (backup_for:
    Blocked); the profile stays as it is and `backup` works for it again. Refused while a backup can
    put it back. Only reads the keyboard."""
    store = store or osplat.data_dir()
    with Session() as k:
        ctx = profile_ctx(k, profile)
        p = ctx["profile"]
        m = read_markers(store).get(ctx["fid"])
        if m is None:
            return f"OK no interrupted run recorded for profile {p}; nothing to clear"
        try:
            d, _f = backup_for(store, ctx, m)
        except Blocked:
            state = profile_state(k, ctx)
        else:
            raise Refused(f"{marker_text(m)}; backup {d} can still put profile {p} back, so the record of the "
                          f"interrupted run stays (it stops backup from saving a half-written profile as the "
                          f"original)")
        path = marker_path(store, ctx["fid"])
        host = forget_marker(k, store, ctx, m, "clear-interrupted")
    return (f"OK cleared the record of the interrupted run on profile {p} ({path}); nothing on the keyboard "
            f"changed: {state}; backup works for it again" + host)


def forget_marker(k, store, ctx, m, who):
    """Delete the marker of an interrupted run no backup can put back. A run killed in host-controlled mode
    leaves only its marker to say that mode is this tool's own (WriteGate): that knowledge moves to
    hostmode-left.json before the marker goes. -> a note on that, or ''. Only reads the keyboard."""
    mode = k.get(P_MODE)
    host = ""
    if mode is not None and mode[0] == 2 and not host_left(store):
        write_json(os.path.join(store, HOSTMODE_MARKER), {"error": f"left by the interrupted {m.get('command')} "
                                                                   f"on profile {ctx['profile']} (kept by {who})"})
        host = f"; {WRITING_LEFT} by that run; it is put back first" if who == "setup" else (
            f"; {HOST_LEFT} by that run (recorded in {os.path.join(store, HOSTMODE_MARKER)}); the next apply, "
            f"typing, restore, on or off puts it back first")
    clear_marker(store, ctx["fid"])
    return host


def profile_word(k, prof):
    """One word for a profile: 'gamepad' (a layout from apply, or any gamepad-button assignment),
    'typing' (this tool's typing map), 'plain' (neither) or 'unknown' (a file cannot be read)."""
    fid = bp.field(prof, bp.AMAP_OFS)
    if not fid:
        return "plain"
    if fid in bp.OWN:
        return "gamepad"
    raw = k.read_file(fid)
    try:
        entries = bp.parse_assignment_map(raw) if raw else None
    except ValueError:
        entries = None
    if entries is None:
        return "unknown"
    for f in sorted({f for _k, a in entries for _fl, f, _o, _d in a if f not in bp.POOL}):
        d = k.read_file(f)
        if d is None:
            return "unknown"
        if d[:3] == bytes([0x6e, 0x07, bp.R_GAMEPAD]):
            return "gamepad"
    # a pool map without a pool action holds only the user's own assignments (make_plain)
    return "typing" if fid in bp.POOL and any(f in bp.POOL for _k, a in entries for _fl, f, _o, _d in a) else "plain"


def all_off(km, entries):
    """True when no key of a profile can send anything: no assignment, and every keyboard key's own function is off (what
    this tool's silent keys leave when other software takes the assignments away)."""
    keys = loose_keys(km, [])
    return bool(keys) and not any(acts for _k, acts in entries) and not any(km[2 + key] & 1 for key in keys)


def is_silent(read, prof):
    """all_off of a profile file's key mapping and map; read(fid) -> bytes or None (the keyboard's k.read_file, a backup's
    files.get). False when one of them cannot be read."""
    fid = bp.field(prof, bp.AMAP_OFS)
    try:
        return all_off(read(bp.field(prof, bp.KEYMAP_OFS)), bp.parse_assignment_map(read(fid)) if fid else [])
    except (TypeError, ValueError):
        return False


def can_type(files, pfid):
    """False for a copy of a profile whose keys do not type with gamepad mode off: it carries a layout of this tool, or
    every key is off (is_silent). Such a copy is never a way back (put_back)."""
    return bp.field(files[pfid], bp.AMAP_OFS) not in bp.OWN and not is_silent(files.get, files[pfid])


def next_clean_backup(store, ctx):
    """The newest backup of this profile from before this tool changed it that is complete (read_backup accepts it) and
    not of a profile with every key off (can_type) -> (folder, {fid: bytes}), or (None, None)."""
    for d in find_backups(store, ctx["fid"]):
        if not clean_backup(manifest(d) or {}):
            break                        # find_backups lists the clean ones first
        try:
            files = read_backup(d, ctx["profile"])[1]
        except Refused:
            continue
        if can_type(files, ctx["fid"]):
            return d, files
    return None, None


def is_found(dirpath):
    """True for a backup folder that holds a copy of a profile as found (take_found), not its original."""
    return bool(dirpath) and bool((manifest(dirpath) or {}).get(AS_FOUND))


def found_backup(store, ctx):
    """The oldest complete copy of this profile as found (take_found) -> (folder, {fid: bytes}) or (None, None).
    The oldest: the state in which this tool first met the profile changed and without its original."""
    out = []
    for d in find_backups(store, ctx["fid"]):
        man = manifest(d) or {}
        if man.get(AS_FOUND):
            out.append((str(man.get("created", "")), d))
    for _c, d in sorted(out):
        try:
            return d, read_backup(d, ctx["profile"])[1]
        except Refused:
            continue
    return None, None


def found_ids(store):
    """{layout id (bp.OWN): bytes or None (unreadable)} that a copy of a profile as found holds: reset writes them
    back with these bytes."""
    out = {}
    for m in glob.glob(os.path.join(store, "backup-*", "manifest.json")):
        d = os.path.dirname(m)
        man = manifest(d) or {}
        if not man.get(AS_FOUND):
            continue
        for e in man.get("files") or ():
            fid = e.get("id") if isinstance(e, dict) else None
            if fid in bp.OWN:
                try:
                    with open(os.path.join(d, f"{fid}.bin"), "rb") as f:
                        data = f.read()
                except OSError:
                    data = None
                out[fid] = data if out.get(fid, data) == data else None     # two copies that differ: unknown
    return out


def found_date(dirpath):
    """'YYYY-MM-DD HH:MM' when a backup folder was made, or 'an unknown time'."""
    c = (manifest(dirpath) or {}).get("created")
    return c[:16].replace("T", " ") if isinstance(c, str) and len(c) >= 16 and c[10:11] == "T" else "an unknown time"


def take_found(k, ctx, store, by=True):
    """A profile this tool changed earlier with no backup from before (the single steps' backups deleted,
    or an interrupted run whose backup is gone): keep a copy of it as it is now, marked as found (AS_FOUND),
    so that it is never taken for its original and reset can put it back to that state and say so. Taken
    once: an existing copy as found is the one used. The caller has checked that the profile is whole
    (profile_whole). by: "reset" when make_plain takes it (put_back). -> (folder, made now, {fid: bytes})."""
    d, files = found_backup(store, ctx)
    if d is not None:
        return d, False, files
    absent = set()
    now = collect(k.read_strict, ctx["plist"], ctx["profile"], absent)
    d = new_backup_dir(store, f"-p{ctx['profile']}-found")
    write_backup(d, now, dict(manifest_meta(ctx["plist"], ctx["profile"], now, usb_pid(), absent), **{AS_FOUND: by}))
    return d, True, now


def keymap_size(k, plist):
    """The size most profiles' key-mapping files have (None when none can be read): a key-mapping file of
    another size was cut short by an interrupted write. Only reads."""
    sizes = []
    for fid in plist:
        prof = k.read_file(fid)
        km = k.read_file(bp.field(prof, bp.KEYMAP_OFS)) if prof and bp.field(prof, bp.KEYMAP_OFS) else None
        if km is not None:
            sizes.append(len(km))
    return max(sorted(set(sizes)), key=sizes.count) if sizes else None


class Damaged(Refused):
    """A profile with a file cut short (profile_whole) and no backup from before: nothing can repair it.
    word: what it reads as now (profile_word)."""
    def __init__(self, msg, word):
        super().__init__(msg)
        self.word = word


def cut_short(actuation):
    """True for a primary actuation file with fewer entries than its header counts (an interrupted write). Another form is
    not this tool's doing: it writes only a file it can read (actuation_plan)."""
    return len(actuation) < 3 or len(actuation) < 3 + 3 * actuation[2]


def profile_whole(k, ctx, size, act=True):
    """False when a file of the profile that a write rewrites in place reads cut short: its key-mapping file
    is not of the size most profiles' have (keymap_size), its actuation file is cut_short (act false: not looked at, as
    typing does not need it) or its assignment map does not parse. A file without a clean answer is not judged here (the profile then reads as unknown). Only reads."""
    km = k.read_file(ctx["keymap_fid"]) if ctx["keymap_fid"] else None
    if km is not None and size is not None and len(km) != size:
        return False
    afid = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    d = k.read_file(afid) if act and afid in bp.PROFILE_REGION else None
    if d is not None and cut_short(d):
        return False
    d = k.read_file(ctx["amap_fid"]) if ctx["amap_fid"] else None
    if d is not None:
        try:
            bp.parse_assignment_map(d)
        except ValueError:
            return False
    return True


def check_whole(k, ctx, size, act=True):
    """Damaged when the profile is not whole (profile_whole); else nothing."""
    if not profile_whole(k, ctx, size, act):
        word = profile_word(k, ctx["prof"])
        raise Damaged(f"profile {ctx['profile']}: a file of it reads cut short and no backup of it from before "
                      f"this tool changed it exists, so it cannot be repaired; it reads as {word}; nothing written",
                      word)


def found_base(files, ctx):
    """A copy as found, for apply_one: the key-mapping bits this tool's own actions had cleared are set again
    for each key left without such an action (bit 0: the key sends its own code, as this tool's typing action
    did; bit 1: the factory Fn row, as this tool's Fn action did), so that keys the layout releases type."""
    kfid = ctx["keymap_fid"]
    km = bytearray(files[kfid])
    amap = files.get(bp.field(files[ctx["fid"]], bp.AMAP_OFS))
    try:
        entries = bp.parse_assignment_map(amap) if amap else []
    except ValueError:
        entries = []
    for key, acts in entries:
        ours = {a[0] for a in acts if tool_id(a[1])}
        theirs = {a[0] for a in acts if not tool_id(a[1])}
        if 2 + key < len(km) and km[2 + key]:
            km[2 + key] |= (1 if 0 in ours and 0 not in theirs else 0) | (2 if FLAG_FN in ours and FLAG_FN not in theirs else 0)
    out = dict(files)
    out[kfid] = bytes(km)
    return out


def profile_state(k, ctx):
    """One sentence on what a profile looks like now, from reads only (for a profile no backup can put back)."""
    p = ctx["profile"]
    word = profile_word(k, ctx["prof"])
    try:
        ids = sorted(chain(k, ctx["prof"], f"profile {p}"))
    except Refused:
        return f"profile {p} reads as {word}; which files it uses cannot be read"
    missing, unknown = [], []
    for f in ids:
        try:
            if not k.file_exists(f):
                missing.append(f)
        except bp.Unreadable:
            unknown.append(f)
    files = (f"files it names that do not exist: {missing}" if missing else
             f"the {len(ids)} files it names exist" + (f" (not checked: {unknown})" if unknown else ""))
    return (f"profile {p} reads as {word}, {files}; whether its key-mapping file was cut off by the "
            f"interrupted write cannot be told without a backup")


def backup_for(store, ctx, marker, k=None):
    """The backup restore writes back for this profile -> (folder, {fid: bytes}), or (None, None) when
    there is none: the one an interrupted command's marker names, else find_backups' first.
    When the marker's backup is gone: the next complete clean backup (next_clean_backup); with none,
    Blocked, naming the profile's state (k given), the marker file and clear-interrupted.
    Refused when the backup it names is incomplete (read_backup)."""
    if marker is not None:
        d, why = marker.get("backup"), "is gone"
        if d and os.path.isdir(d):
            try:
                return d, read_backup(d, ctx["profile"])[1]
            except Refused as e:
                why = f"cannot be used ({e})"
        nd, files = next_clean_backup(store, ctx)
        if nd is not None:
            return nd, files
        p = ctx["profile"]
        state = f" Now {profile_state(k, ctx)}." if k is not None else ""
        way_out = (f"To keep profile {p} as it is now: gamepad.py clear-interrupted --profile {p} (deletes "
                   f"{marker_path(store, ctx['fid'])}; nothing on the keyboard changes)")
        raise Blocked(f"profile {p} may be half-written: {marker_text(marker, False)}; the backup that run used "
                      f"({d or 'not recorded'}) {why} and no other complete backup of profile {p} from before "
                      f"this tool changed it is in {store}, so it cannot be put back as it was; nothing written."
                      f"{state} {way_out}")
    found = find_backups(store, ctx["fid"])
    if not found:
        return None, None
    return found[0], read_backup(found[0], ctx["profile"])[1]


def fallback_note(marker, d):
    """'; the interrupted run's backup (X) could not be used, so backup D (made T) was used' when backup_for
    fell back from the marker's backup to another one (next_clean_backup), else ''."""
    if marker is None or d is None or d == marker.get("backup"):
        return ""
    made = (manifest(d) or {}).get("created") or "time unknown"
    return (f"; the interrupted run's backup ({marker.get('backup') or 'not recorded'}) could not be used, so "
            f"backup {d} (made {made}) was used")


def typing_backup(k, ctx, store, mine, marker, found=False):
    """The backup restore will use for this profile; made now only when no command of this tool was
    interrupted on it (marker) and no backup from before this tool's files exists or the profile
    changed since. found: a profile with this tool's files and no backup from before gets its copy as
    found (take_found) instead of a refusal. -> (directory, made now, {fid: bytes})."""
    if marker is not None:
        d, files = backup_for(store, ctx, marker, k)
        return d, False, files
    backups = find_backups(store, ctx["fid"])
    clean = backups[0] if backups and clean_backup(manifest(backups[0]) or {}) else None
    files = read_backup(clean, ctx["profile"])[1] if clean else None
    if mine:
        if clean is None:
            if found:
                return take_found(k, ctx, store)
            raise Refused(f"profile {ctx['profile']} holds files of this tool but {store} {NO_BACKUP_BEFORE}; "
                          f"nothing written")
        return clean, False, files
    absent = set()
    now = collect(k.read_strict, ctx["plist"], ctx["profile"], absent)
    if clean and files == now:
        return clean, False, files
    d = new_backup_dir(store, f"-p{ctx['profile']}")
    write_backup(d, now, manifest_meta(ctx["plist"], ctx["profile"], now, usb_pid(), absent))
    return d, True, now


def base(fid, dev, bfiles):
    """The keyboard's copy of a profile-region file, or the backup's (bfiles, given only while a marker
    says a write was interrupted) when the keyboard's is missing or not the same size: an interrupted
    write left it not whole."""
    if bfiles is not None and fid in bfiles and (dev is None or len(dev) != len(bfiles[fid])):
        return bfiles[fid]
    return dev


def read_or_refuse(k, fid, who):
    try:
        return k.read_strict(fid)
    except bp.Unreadable as e:
        raise Refused(f"{who}: {e} ({UNKNOWN_HINT})")


def interrupted(command, p, e, k, again=None, run=None):
    """The error of a command that stopped after its first write: what happened and how to go on (run: "setup" or
    "reset" when the step is part of that command, which is then the only thing named).
    "Every profile still points at whole files" holds by the write order (a profile points only at
    verified files; files rewritten in place are one packet) unless the failed write was a multi-packet
    file rewritten in place (write_verified sets e.cut_off): that one may be cut off."""
    busy = k.foreign or osplat.vendor_holders()
    cut = getattr(e, "cut_off", None)
    undo = f"gamepad.py {run}" if run else f"gamepad.py restore --profile {p}"
    state = (f"File {cut} may be cut off (its write stopped part-way, twice); {undo} repairs it. " if cut is not None else "Every profile still points at whole files. ")
    return Interrupted(f"{command} of profile {p} stopped half-way"
                       + (" (another program was talking to the keyboard)" if busy else "") + f": {e}. "
                       + state + (RUNS[run][:1].upper() + RUNS[run][1:] if run else
                                  "Finish it: " + (f"{again}, or undo it: " if again else "") + undo))


def typing_one(k, ctx, phys, store, marker, gate, found=False):
    """Make one profile type in gamepad mode. Write order: new pool files, the new map (a fresh id),
    the profile pointer, the key-mapping file, the profile's new cookie, then deletes; each verified
    before the next. found: this tool changed the profile earlier and no backup from before exists: its
    present state is the base (a copy as found is kept, take_found), a layout's actions on it go too and
    its layout files are deleted. -> (text, written, files that did not verify)."""
    p = ctx["profile"]
    if not ctx["keymap_fid"]:
        raise Refused(f"profile {p} has no key-mapping file")
    km_dev = read_or_refuse(k, ctx["keymap_fid"], f"profile {p}")
    entries, amap_old = [], None
    if ctx["amap_fid"]:
        amap_old = read_or_refuse(k, ctx["amap_fid"], f"profile {p}")
        if amap_old is None:
            raise Refused(f"cannot read assignment map {ctx['amap_fid']} (the keyboard says it does not exist)")
        try:
            entries = bp.parse_assignment_map(amap_old)
        except ValueError as e:
            raise Refused(f"profile {p}: assignment map {ctx['amap_fid']}: {e}")
    mine, others, existing = ownership(k, ctx)
    bdir, made, bfiles = typing_backup(k, ctx, store, mine, marker, found)
    found = found and is_found(bdir)
    km_old = base(ctx["keymap_fid"], km_dev, bfiles if marker is not None else None)
    if km_old is None:
        raise Refused(f"cannot read key-mapping file {ctx['keymap_fid']}")
    keep, ident, fn, targets = typing_plan(km_old, phys, entries, strip=found)
    if not ident:
        raise Refused(f"profile {p}: no key left to assign; nothing written")
    pool = {f for f in existing if f in bp.POOL}
    ids, fresh, new = plan_pool(targets, ctx["amap_fid"], others, pool,
                                {f: k.read_file(f) for f in sorted(pool)}, mine)
    amap = typing_map(keep, ident, fn, ids)
    same_map = ctx["amap_fid"] in bp.POOL and amap_old == amap
    amap_fid = ctx["amap_fid"] if same_map else fresh
    try:
        km = bp.keymap_file(km_old, [key for key, _c in ident], (), [key for key, _c in fn])
    except ValueError as e:
        raise Refused(f"profile {p}: {e}")
    check_typing_keymap(km_old, km)
    # every pool file no profile names after this write: this profile's old ones (its old map too), and
    # ones another program or an interrupted run orphaned (restore deletes those the same way)
    stale = pool_unreferenced(mine | pool, {amap_fid, *ids.values(), *(f for _k, a in keep for _f, f, _o, _d in a)},
                              others)
    if found:                                 # the layout's files: no profile names them after this write
        stale += sorted(f for f in mine if f in bp.OWN and f not in others)
    text = (f"profile {p}: {len(ident)} keys type, {len(fn)} factory Fn combinations set, kept {len(keep)} of your "
            f"assignments, map {amap_fid}, {len(new)} new and {len(targets) - len(new)} shared pool files, "
            f"{'copy as found' if found else 'backup'} {bdir}{' (made now)' if made else ''}"
            f"{fallback_note(marker, bdir)}")
    moves, km_changes = amap_fid != ctx["amap_fid"], km != km_dev
    # with a marker the interrupted run may have stopped before the cookie write: it is written again
    if not moves and not km_changes and not new and not stale and marker is None:
        return text + ", already so: nothing written", False, []
    p1 = bp.profile_file(ctx["prof"], amap_fid)
    p2 = bp.profile_file(ctx["prof"], amap_fid, time.time())
    check_profile_write(ctx["prof"], p2)
    gate()
    k.allow_write(ctx["fid"])
    k.allow_write(ctx["keymap_fid"])
    bad = []
    try:
        with HostMode(k, store, lambda: write_marker(store, ctx, "typing", bdir, run=gate.run), gate.run):
            for t in targets:
                if ids[t] in new:
                    write_verified(k, ids[t], bp.remap_file(*t), bad, fresh=True)
            if moves and not bad:
                write_verified(k, amap_fid, amap, bad, fresh=True)
            if moves and not bad:                 # the pointer moves only onto verified files
                write_verified(k, ctx["fid"], p1, bad)
            if km_changes and not bad:            # the user's file only after the pointer
                write_verified(k, ctx["keymap_fid"], km, bad)
            if not bad:                           # a new cookie: the keyboard loads the profile again
                write_verified(k, ctx["fid"], p2, bad)
            if not bad:
                for f in stale:
                    delete(k, f)
    except RuntimeError as e:
        raise interrupted("typing", p, e, k, f"gamepad.py typing --profile {p}", gate.run) from e
    if not bad:
        clear_marker(store, ctx["fid"])
    return text + f", deleted {len(stale)} unused", True, bad


def cmd_typing(profile=None, store=None):
    """typing --profile N, or every profile whose word is plain or typing. Over several profiles a
    failure stops at that profile: the ones before it stay finished (and are loaded by the gamepad mode
    cycle), and the line names which are done and which is not."""
    store = store or osplat.data_dir()
    was_pad = usb_pid() == PID_PAD
    parts, skipped, blocked, cycle, failed = [], [], [], False, None
    with Session() as k:
        plist = profile_ctx(k, profile or 1)["plist"]
        todo = [profile] if profile else list(range(1, len(plist) + 1))
        gate = WriteGate(k, store, [plist[p - 1] for p in todo])
        markers = read_markers(store)
        if markers or host_left(store):
            gate()
        raw = k.get(P_PHYS_LAYOUT)
        if raw is None:
            raise Refused("cannot read the physical layout (property 0x0041); nothing written")
        for p in todo:
            try:
                ctx = profile_ctx(k, p)
                word = profile_word(k, ctx["prof"])
                if word == "gamepad" and profile:
                    raise Refused(f"profile {p} is a gamepad profile (a layout from apply or a gamepad assignment); "
                                  f"typing leaves it as it is. To make it type, first: gamepad.py restore --profile {p}")
                if word == "unknown" and profile:
                    raise Refused(f"profile {p}: its assignments cannot be read; nothing written")
                if word in ("gamepad", "unknown"):
                    skipped.append(f"{p} ({word})")
                    continue
                marker = markers.get(ctx["fid"])
                text, w, bad = typing_one(k, ctx, raw[0], store, marker, gate)
            except (Refused, RuntimeError) as e:
                if not profile and isinstance(e, Refused) and NO_BACKUP_BEFORE in str(e):
                    skipped.append(f"{p} (changed by this tool, no backup from before)")
                    continue                      # nothing of it written; the others go on
                if not profile and isinstance(e, Blocked):
                    blocked.append(f"not done: {p} ({e})")
                    continue                      # nothing of it written; the others go on
                if profile or not (parts or blocked):
                    raise
                failed = (p, str(e))
                break
            cycle |= w or marker is not None      # an interrupted earlier run: load what it wrote
            if bad:
                failed = (p, f"{text}: readback mismatch in files {bad}; run: gamepad.py restore --profile {p}")
                break
            parts.append(text + (", readback verified" if w else ""))
    head = f"{gate.note}; " if gate.note else ""
    tail = f"; left alone: {', '.join(skipped)}" if skipped else ""
    done = "; done: " + ", ".join(t.split(":")[0].split()[-1] for t in parts) if parts else ""
    if failed:
        p, why = failed
        rest = [str(q) for q in todo if q > p]
        msg = (head + "; ".join(parts + blocked + [f"not done: {p} ({why})"]) + tail
               + (f"; not reached: {', '.join(rest)}" if rest else "")
               + done + "; run the same command again to finish")
        return cycle_if_pad(was_pad and cycle, msg, ok=False)
    if blocked:                                   # every other profile finished; these need the user
        return cycle_if_pad(was_pad and cycle, head + "; ".join(parts + blocked) + tail + done, ok=False)
    msg = head + ("; ".join(parts) if parts else "no profile to make typing") + tail
    return cycle_if_pad(was_pad and cycle, msg)


def check_profile_write(old, new):
    if len(old) != len(new) or old[:2] != new[:2] or old[8:] != new[8:]:
        raise Refused("internal: the profile write would change more than the cookie and assignment pointer")


FIRST_PACKET = 55      # data bytes the write-begin packet carries (bragi_proto.Kb._write_once)


def write_verified(k, fid, data, bad, fresh=False):
    """Write, read back; once more on a mismatch (a lost reply under load); bad gets fid if it still differs.
    A write that fails (RuntimeError) of more than one packet to a file that may be in use (not fresh:
    an id this run chose free, which no profile names yet) gets e.cut_off = fid: it may be cut off."""
    for _ in range(2):
        try:
            k.write_file(fid, data)
        except RuntimeError as e:
            if len(data) > FIRST_PACKET and not fresh:
                e.cut_off = fid
            raise
        if k.verify(fid, data):
            return
    bad.append(fid)


def delete(k, fid):
    """Delete one of this tool's files; when the answer is lost, a probe decides (gone is gone)."""
    try:
        k.delete_file(fid)
    except RuntimeError:
        if k.file_exists(fid):
            raise


def cycle_if_pad(was_pad, msg, ok=True, store=None):
    try:
        cycled = not was_pad or (set_mode(0, store) and set_mode(1, store))
    except (RuntimeError, OSError):
        cycled = False
    if not cycled:
        return "FAIL " + msg + ", but the gamepad mode cycle failed (run off, then on)"
    return ("OK " if ok else "FAIL ") + msg + (", gamepad mode cycled" if was_pad else "")


def loose_keys(km, entries):
    """The keys of a profile that no assignment gives something to do when pressed alone: every keyboard key the
    key-mapping file lists (key_code; never the Fn key) without an action other than an Fn one (FLAG_FN)."""
    acted = {key for key, acts in entries if any(a[0] != FLAG_FN for a in acts)}
    return [i for i in range(len(km) - 2) if km[2 + i] and key_code(i) is not None and i not in acted]


def merge_plan(layout, entries):
    """Split the profile's current assignment-map entries: keep the user's actions (every action whose
    file is not this tool's: bp.OWN layouts, bp.POOL typing) for keys the layout does not map, verbatim;
    drop the entries of layout keys and this tool's earlier actions on other keys.
    -> (keep, released: keys that lost this tool's plain action and keep no plain action,
    fn_released: keys that lost this tool's Fn action and keep no Fn action)."""
    lkeys = {k for k, _c in layout}
    keep, released, fn_released = [], [], []
    for key, acts in entries:
        theirs = [a for a in acts if not tool_id(a[1])]
        ours = {a[0] for a in acts if tool_id(a[1])}
        if key in lkeys:
            if FLAG_FN in ours:
                fn_released.append(key)
            continue
        if theirs:
            keep.append((key, theirs))
        flags = {a[0] for a in theirs}
        if 0 in ours and 0 not in flags:
            released.append(key)
        if FLAG_FN in ours and FLAG_FN not in flags:
            fn_released.append(key)
    return keep, released, fn_released


def analog_keys(layout):
    return [key for key, (rtype, code) in layout if rtype == bp.R_GAMEPAD and code in ANALOG]


ACT_SAME = "actuation not changed"          # actuation_plan's note when the analog keys keep the distance they had


def actuation_plan(fid, old, keys, others, back=None):
    """The new primary actuation file for the analog keys, or None and why not. back: {key: distance} of keys an
    earlier layout of this tool had at ANALOG_DISTANCE and this one does not make analog.
    -> (bytes or None, note for the output line). Never invents a file or an entry."""
    if not keys and not back:
        return None, ""
    where = f"actuation file {fid}"
    if not fid:
        return None, f"{ACT_SAME}: the profile names no actuation file"
    if fid not in bp.PROFILE_REGION:
        return None, f"{ACT_SAME}: {where} is outside {bp.PROFILE_REGION.start}-{bp.PROFILE_REGION.stop - 1}"
    if fid in others:
        return None, f"{ACT_SAME}: {where} is shared with another profile or holds lighting"
    if old is None:
        return None, f"{ACT_SAME}: {where} cannot be read"
    try:
        new, missing = bp.actuation_file(old, keys, ANALOG_DISTANCE)
        for key, d in (back or {}).items():
            new = bp.actuation_file(new, [key], d)[0]
    except ValueError as e:
        return None, f"{ACT_SAME}: {where}: {e}"
    skip = f" (keys {missing} not in it, skipped)" if missing else ""
    if new == old:
        return None, f"{where} already at {ANALOG_DISTANCE / 10} mm for the analog keys{skip}"
    return new, f"{where}: {len(keys) - len(missing)} analog keys at {ANALOG_DISTANCE / 10} mm{skip}"


def check_actuation_write(old, new, keys):
    """Independent of actuation_file: only distance bytes (3rd of an entry) of `keys` may differ."""
    pos = set(bp.actuation_entries(old).items())
    bad = [i for i in range(len(old)) if i >= len(new) or old[i] != new[i]]
    if len(old) != len(new) or any((old[i - 2], i) not in pos or old[i - 2] not in keys for i in bad):
        raise Refused("internal: the actuation write would change more than the analog keys' distance")


def released_distances(entries, layout, act, orig, marker):
    """{key: its original distance} of the keys an earlier layout of this tool made analog and this one does not, that
    are still at this tool's distance. entries: the profile's assignments now; act, orig: its actuation file now and in
    the backup. After an interrupted run (marker) the entries may already be the new ones, so the analog keys of every
    version count then."""
    was = {key for key, acts in entries for a in acts if a[0] == 0 and a[1] in bp.OWN}
    if marker is not None:
        was |= known_analog()
    try:
        now, before = bp.actuation_entries(act), bp.actuation_entries(orig)
    except (TypeError, ValueError):
        return {}
    return {key: orig[before[key]] for key in sorted(was - set(analog_keys(layout))) if key in now and key in before
            and act[now[key]] == ANALOG_DISTANCE != orig[before[key]]}


def check_keymap_write(old, new, keys, released, fn_released=()):
    want = bp.keymap_file(old, keys, released, (), fn_released)
    if new != want or len(new) != len(old):
        raise Refused("internal: the key-mapping write would change more than the layout keys")


def cmd_apply(path, profile, store=None):
    """apply LAYOUT --profile N: apply_one in one session, then the gamepad mode cycle."""
    store = store or osplat.data_dir()
    layout = load_layout(path)
    was_pad = usb_pid() == PID_PAD
    with Session() as k:
        ctx = profile_ctx(k, profile)
        gate = WriteGate(k, store, [ctx["fid"]])
        markers = read_markers(store)
        if markers or host_left(store):
            gate()
        text, bad = apply_one(k, ctx, layout, path, store, markers.get(ctx["fid"]), gate)
        if not bad and ctx["fid"] in markers:     # files of the interrupted run apply_one did not reuse
            try:
                n = delete_orphans(k, ctx["plist"], store, gate)
                text += f"; deleted {n} unused files of this tool left by the interrupted run" if n else ""
            except Refused as e:
                text += f"; unused files of this tool not checked: {e}"
    if bad:
        return f"FAIL readback mismatch in files {bad}; run restore"
    return cycle_if_pad(was_pad, (f"{gate.note}; " if gate.note else "") + text)


def apply_one(k, ctx, layout, path, store, marker, gate, bdir=None, bfiles=None, hold=None, silence=False):
    """Merge a layout into one profile. silence (the one action): every key without an assignment is switched off as
    well (loose_keys: bit 0 of its key-mapping byte, the key's own function; bit 1, its Fn function, stays), as
    gamepad mode's flag (PAD_ON) would let it type. Write order: remap files, the new map (a fresh id), the profile
    pointer, the key-mapping file, the actuation file, the profile's new cookie, then deletes; each
    verified before the next. bdir/bfiles: the backup restore uses (default: backup_for). hold: {key:
    distance} the user set since on keys this layout does not make analog, put back when the interrupted run cut the
    actuation file short (held_keys; that run's are in its marker); given (the one action),
    also the keys only the replaced layout made analog get their original distance back (released_distances).
    -> (text, files that did not verify); the marker is cleared only when every file verified."""
    p, kfid = ctx["profile"], ctx["keymap_fid"]
    if bdir is None:
        bdir, bfiles = backup_for(store, ctx, marker, k)
    if bdir is None:
        raise Refused(f"no backup of profile {p} (file {ctx['fid']}) in {store}; "
                      f"run: gamepad.py backup --profile {p}")
    if not kfid:
        raise Refused(f"profile {p} has no key-mapping file")
    km_dev = read_or_refuse(k, kfid, f"profile {p}")
    km_old = base(kfid, km_dev, bfiles if marker is not None else None)
    if km_old is None:
        raise Refused(f"cannot read key-mapping file {kfid}")
    bkm = bfiles.get(kfid)
    if bkm is None or len(bkm) != len(km_old):
        raise Refused(f"backup {bdir} (the one restore uses) has no copy of key-mapping file {kfid} of its "
                      f"size; nothing was written")
    entries = []
    if ctx["amap_fid"]:
        raw = read_or_refuse(k, ctx["amap_fid"], f"profile {p}")
        if raw is None:
            raise Refused(f"cannot read assignment map {ctx['amap_fid']} (the keyboard says it does not exist)")
        try:
            entries = bp.parse_assignment_map(raw)
        except ValueError as e:
            raise Refused(f"profile {p}: assignment map {ctx['amap_fid']}: {e}")
    keep, released, fn_released = merge_plan(layout, entries)
    # a bit this tool cleared goes back only as the backup had it
    released = [key for key in released if bkm[2 + key] & 1]
    fn_released = [key for key in fn_released if bkm[2 + key] & 2]
    mine, others, existing = ownership(k, ctx)
    targets, index = remap_targets(layout)
    own = {f for f in existing if f in bp.OWN}
    remaps, amap_fid, write, stale = plan_ids(targets, ctx["amap_fid"], {f for f in mine if f in bp.OWN},
                                              others, own, {f: k.read_file(f) for f in sorted(own)}, found_ids(store))
    amap = bp.assignment_map([(key, remaps[i]) for (key, _t), i in zip(layout, index)], keep)
    # pool files of a typing map this layout replaces: kept entries still name theirs
    stale += pool_unreferenced(mine, {amap_fid, *remaps, *(f for _k, a in keep for _f, f, _o, _d in a)}, others)
    release, hold = hold is not None, {**marker_hold(marker), **(hold or {})}
    akeys = analog_keys(layout)
    act_fid = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    act_dev = k.read_file(act_fid) if act_fid in bp.PROFILE_REGION else None
    act_old = base(act_fid, act_dev, bfiles if marker is not None else None)
    cut = act_fid in bp.PROFILE_REGION and act_fid not in others and act_old != act_dev
    if cut:                                      # cut short by the interrupted run: the backup's, with the user's values
        for key, d in hold.items():
            act_old = bp.actuation_file(act_old, [key], d)[0]
    back = released_distances(entries, layout, act_old, bfiles.get(act_fid), marker) if release else {}
    act_new, act_note = actuation_plan(act_fid, act_old, akeys, others, back)
    if cut and act_new is None:
        act_new = act_old
    if act_new is not None:
        check_actuation_write(act_old, act_new, [*akeys, *back])
        if act_fid not in bfiles:
            raise Refused(f"backup {bdir} (the one restore uses) has no copy of actuation file "
                          f"{act_fid}; nothing was written")
    off = [key for key, _c in layout]
    if silence:
        off += loose_keys(km_old, bp.parse_assignment_map(amap))
    try:
        km = bp.keymap_file(km_old, off, released, (), fn_released)
    except ValueError as e:
        raise Refused(f"layout: {e}")
    p1 = bp.profile_file(ctx["prof"], amap_fid)
    p2 = bp.profile_file(ctx["prof"], amap_fid, time.time())
    check_keymap_write(km_old, km, off, released, fn_released)
    check_profile_write(ctx["prof"], p2)
    gate()
    k.allow_write(ctx["fid"])
    k.allow_write(kfid)
    if act_new is not None:
        k.allow_write(act_fid)
    bad = []
    try:
        with HostMode(k, store, lambda: write_marker(store, ctx, "apply", bdir, path, hold, gate.run), gate.run):
            for t, fid in zip(targets, remaps):
                if fid in write and not bad:      # a shared file that already holds the bytes is not touched
                    write_verified(k, fid, bp.remap_file(*t), bad)
            if not bad:
                write_verified(k, amap_fid, amap, bad, fresh=True)
            if not bad:                       # the pointer moves only onto verified files
                write_verified(k, ctx["fid"], p1, bad)
            if not bad and km != km_dev:      # the user's files only after the pointer
                write_verified(k, kfid, km, bad)
            if not bad and act_new is not None and act_new != act_dev:
                write_verified(k, act_fid, act_new, bad)
            if not bad:                       # a new cookie: the keyboard loads the profile again
                write_verified(k, ctx["fid"], p2, bad)
            if not bad:
                for f in stale:
                    delete(k, f)
    except RuntimeError as e:
        raise interrupted("apply", p, e, k, f"gamepad.py apply {path} --profile {p}", gate.run) from e
    if bad:
        return None, bad
    clear_marker(store, ctx["fid"])
    return (f"layout {os.path.basename(path)} ({len(layout)} keys) on profile "
            f"{p}: {len(targets)} remap files ({len(write)} new, {len(targets) - len(write)} shared), map {amap_fid}, kept {len(keep)} "
            f"of your assignments, deleted {len(stale)} stale, readback verified"
            + (f"; {act_note}" if act_note else "") + fallback_note(marker, bdir)), []


def cmd_restore(dirpath=None, profile=None, store=None):
    """restore [DIR] --profile N: restore_one in one session, then the gamepad mode cycle. A marker of an
    interrupted command makes its backup the default."""
    store = store or osplat.data_dir()
    was_pad = usb_pid() == PID_PAD
    with Session() as k:
        markers = read_markers(store)
        note = ""
        if dirpath is None:
            ctx = profile_ctx(k, profile)
            dirpath, _f = backup_for(store, ctx, markers.get(ctx["fid"]), k)
            note = fallback_note(markers.get(ctx["fid"]), dirpath)
            if dirpath is None:
                raise Refused(f"no backup of profile {ctx['profile']} in {store}")
            profile = ctx["profile"]
        man, files = read_backup(dirpath, profile)
        ctx = profile_ctx(k, man["profile_index"])
        gate = WriteGate(k, store, [ctx["fid"]])
        if markers or host_left(store):
            gate()
        text, bad, left = restore_one(k, ctx, man, files, dirpath, store, gate)
    if bad or left:
        return f"FAIL restore from {dirpath}: readback mismatch {bad}, not deleted {left}"
    return cycle_if_pad(was_pad, (f"{gate.note}; " if gate.note else "") + text + note)


def profile_back(old, now):
    """The profile file a restore writes: of the backup's (old) only the fields this tool sets, the cookie and the map
    pointer (bytes 2-7); all else (lighting list, name, the other files' ids) as the keyboard has it now. A present file
    that ends before its own name and ids do was cut off by an interrupted write: the backup's, with the lighting list
    id the keyboard has (the first packet of a write carries it)."""
    end = 33 + bp.field(now, 30) + 6              # the name, then three file ids (ref_fields: a fourth may follow)
    return old[:8] + now[8:] if 32 <= len(now) >= end else \
        old[:bp.LIGHTING_OFS] + now[bp.LIGHTING_OFS:bp.LIGHTING_OFS + 2] + old[bp.LIGHTING_OFS + 2:]


def is_back(k, ctx, files):
    """True when nothing restore_one would write differs: the backup's files of this tool, the user's map, the
    key-mapping and actuation file, and the profile file (profile_back). Only reads."""
    prof = profile_back(files[ctx["fid"]], ctx["prof"])
    named = {bp.field(prof, o) for o in (bp.AMAP_OFS, bp.KEYMAP_OFS, bp.ACTUATION_OFS)}
    want = {f: d for f, d in files.items() if tool_id(f) or f in named} | {ctx["fid"]: prof}
    lit = lighting_files(k, ctx["plist"])
    return all(read_or_refuse(k, f, f"profile {ctx['profile']}") == d for f, d in want.items() if f not in lit)


def restore_one(k, ctx, man, files, dirpath, store, gate, kept=None):
    """Write one profile's backup back, only what this tool changes: never a lighting file (lighting_files), and of the
    profile file only its fields (profile_back). Write order: the backup's files of this tool (if any), the user's
    map and actuation file where they differ, the key-mapping file, the profile file, then deletes. kept: those of files
    that are not as in the backup, for the marker.
    -> (text, files that did not verify, files not deleted); the marker is cleared only when both are empty."""
    pfid, kfid = man["profile_fid"], man["keymap_fid"]
    if ctx["fid"] != pfid or ctx["keymap_fid"] != kfid or pfid not in files or kfid not in files:
        raise Refused(f"backup {dirpath} holds profile/keymap {pfid}/{kfid}; the keyboard's profile "
                      f"{ctx['profile']} is {ctx['fid']}/{ctx['keymap_fid']}")
    _mine, others, existing = ownership(k, ctx)
    lit = lighting_files(k, ctx["plist"])
    prof = profile_back(files[pfid], ctx["prof"])
    keep, shared, drop = restore_ids(files, others, existing)
    changed = [f for f in shared if k.read_file(f) != files[f]]
    if changed:
        raise Refused(f"pool files {changed} of the backup are used by another profile and now differ")
    amf = man.get("assignment_map_fid") or 0
    user_amap = amf if amf and not tool_id(amf) and amf in files else 0
    if user_amap in lit:
        raise Refused(f"assignment map {user_amap} of backup {dirpath} is a lighting file on the keyboard now, which this "
                      f"tool never writes; nothing written")
    amap_differs = bool(user_amap) and k.read_file(user_amap) != files[user_amap]
    if amap_differs and user_amap not in bp.PROFILE_REGION:
        raise Refused(f"assignment map {user_amap} of backup {dirpath} differs on the keyboard (or cannot be "
                      f"read) and is outside {bp.PROFILE_REGION.start}-{bp.PROFILE_REGION.stop - 1}, which "
                      f"this tool never writes; nothing written")
    act = bp.field(prof, bp.ACTUATION_OFS)       # (others holds the lighting files: a profile can name one here)
    act_ok = act in files and act in bp.PROFILE_REGION and act not in (pfid, kfid) and act not in others
    act_differs = act_ok and k.read_file(act) != files[act]
    if act_ok:
        act_note = f"actuation file {act} " + ("restored" if act_differs else "unchanged")
    else:
        act_note = f"actuation file {act or 'none'} not restored (not in the backup or not this profile's)"
    k.allow_write(pfid)
    k.allow_write(kfid)
    if amap_differs:
        k.allow_write(user_amap)
    if act_differs:
        k.allow_write(act)
    gate()
    bad = []
    try:
        with HostMode(k, store, lambda: write_marker(store, ctx, "restore", dirpath, run=gate.run, kept=kept), gate.run):
            for f in sorted(keep):
                if not bad:                       # nothing after a file that did not verify points at it
                    write_verified(k, f, files[f], bad)
            if amap_differs and not bad:
                write_verified(k, user_amap, files[user_amap], bad)
            if act_differs and not bad:
                write_verified(k, act, files[act], bad)
            if not bad:
                write_verified(k, kfid, files[kfid], bad)
            if not bad:
                write_verified(k, pfid, prof, bad)
            if not bad:
                for f in drop:
                    delete(k, f)
            left = [f for f in drop if k.file_exists(f)]
    except RuntimeError as e:
        raise interrupted("restore", ctx["profile"], e, k, run=gate.run) from e
    if not bad and not left:
        clear_marker(store, pfid)
    return (f"profile {man['profile_index']} restored from {dirpath}, readback verified, deleted {len(drop)} of "
            f"our files, {act_note}"), bad, left


# ---------------------------------------------------------------- one action: setup and reset
SWITCH_KEYS = "QWERT"                            # Fn+Q..Fn+T select profiles 1-5 on the keyboard


def fn_key(p):
    return f"Fn+{SWITCH_KEYS[p - 1]}" if 1 <= p <= len(SWITCH_KEYS) else f"profile {p}"


def listed(ns, cap=True):
    """[1, 3, 4] -> 'Profiles 1, 3 and 4'; [2] -> 'Profile 2'."""
    ns = [str(n) for n in ns]
    word = ("P" if cap else "p") + "rofile"
    return f"{word} {ns[0]}" if len(ns) == 1 else f"{word}s {', '.join(ns[:-1])} and {ns[-1]}"


def profile_kind(word, amap_fid):
    """The word of a profile for setup: 'gamepad' only for a layout of this tool (bp.OWN map); a gamepad
    assignment of another program is 'foreign'; else the word (typing, plain, unknown)."""
    if word == "gamepad":
        return "gamepad" if amap_fid in bp.OWN else "foreign"
    return word


# A profile the one action cannot change, found by reads alone (cannot_code): its reason ("it ...") and what
# follows from it. Not a reason to press: the status says it as a fact, setup names the profile and goes on.
CANNOT = {"nokeymap": "it has no key-mapping file",
          "missing": "it names a file the keyboard does not have"}
CANNOT_SO = {"nokeymap": "so this tool cannot change it",
             "missing": "so this tool cannot change it"}


class Cannot(Refused):
    """A profile the one action cannot change (code: a key of CANNOT); nothing written."""
    def __init__(self, p, code):
        super().__init__(f"profile {p}: {CANNOT[code]}; nothing written")
        self.code = code


def cannot_code(k, ctx):
    """A key of CANNOT when reads show that the one action cannot change this profile: it has no key-mapping
    file, or it (or its map) names a file the keyboard says does not exist. None otherwise, also when a read gets no
    answer (then a press may help). Only reads."""
    if not ctx["keymap_fid"]:
        return "nokeymap"
    try:
        if k.read_strict(ctx["keymap_fid"]) is None:
            return "missing"
        if ctx["amap_fid"]:
            amap = k.read_strict(ctx["amap_fid"])
            if amap is None:
                return "missing"
            entries = bp.parse_assignment_map(amap)
            for f in sorted({f for _k, a in entries for _fl, f, _o, _d in a if f not in bp.POOL}):
                if k.read_strict(f) is None:
                    return "missing"
    except (bp.Unreadable, ValueError):
        return None
    return None


def setup_verdict(pad_on, kinds, interrupted=False, kept=(), dest=None, on=None, since=(), press=None,
                  value=PAD_ON, run=None, game=(), left_on=()):
    """Is the keyboard as one setup leaves it? kinds: profile_kind of profiles 1..n; interrupted: a marker
    or hostmode-left.json exists; kept: per profile None, "damaged" (a file cut short and no backup from
    before: nothing repairs it), "found" (holds this tool's changes, no backup from before), "silent" (every key off and
    no assignment: a press switches them on), "since" (changed outside
    this tool since, so that putting it back would undo that: it stays as it is) or "cannot:<code>" (the one action
    cannot change it: CANNOT) (setup_facts); dest: {profile: layout name} where the layouts go (the proposal or the
    user's choice; None: wherever they are now); on: {profile: layout name} that a profile carries now (layouts_on);
    since: destinations that carry their layout and keep changes made outside this tool since (proposal "since");
    press: what a press would meet (press_facts; None: not known): a state it refuses is never "set up" nor a reason to
    press, and one in which it would write is never "set up"; value: property 0x011a (pad_value) while the mode is on:
    only with PAD_ON do the profiles without a layout type, which are not written (kind "plain" is as it should be);
    run: the one-action command that began to change the keyboard and did not finish (read_run): an unfinished reset is
    finished by reset, not by the button that sets up, whatever it had done by then; an unfinished setup shows in what is
    missing; game: Game Mode's own settings that are on (game_on), which a press switches off; left_on: those a setup could
    not switch off and that cannot be read since (game_left).
    -> (state: "set up" | "not set up" | "needs the button again", {profile: layout name} or None, one plain
    reason or "", one plain note or ""). The reason is what one press of the button changes; the note names
    what neither action changes (profiles left as they are for good)."""
    kept = list(kept) + [None] * (len(kinds) - len(kept))
    on = on or {}
    damaged = [p for p in range(1, len(kinds) + 1) if kept[p - 1] == "damaged"]
    cannot = [(p, kept[p - 1][7:]) for p in range(1, len(kinds) + 1) if str(kept[p - 1]).startswith("cannot:")]
    live = [(p, w) for p, w in enumerate(kinds, 1) if p not in damaged and p not in dict(cannot)]
    pads = [p for p, w in live if w == "gamepad"]
    typ = [p for p, w in live if w == "typing"]
    dest = {p: on.get(p) for p in pads} if dest is None else dict(dest)
    notes = []
    if damaged:
        one = len(damaged) == 1
        notes.append(f"{listed(damaged, False)} could not be repaired after an interrupted change and "
                     f"{'stays as it is' if one else 'stay as they are'}")
    for p, code in cannot:
        notes.append(f"profile {p} {CANNOT.get(code, CANNOT['missing'])[3:]}, {CANNOT_SO.get(code, CANNOT_SO['missing'])}")
    found = [p for p in typ if kept[p - 1] == "found"]       # (a layout without a backup: reset makes it type)
    silent = [p for p, _w in live if kept[p - 1] == "silent"]
    stays = [p for p in sorted(pads + typ) if kept[p - 1] == "since"]
    shape = bool(pads) and all(w in ("typing", "foreign") for p, w in live if p not in pads)
    press = press or {}
    blind, refused, redo = press.get("unread") or [], press.get("refused") or {}, press.get("redo") or []
    unread = [p for p, w in live if w == "unknown"]
    if not interrupted and run != "reset" and not unread and not blind and not refused and not silent and (not (pads or typ) or
                                           (not pad_on and not shape and len(found + stays) == len(pads + typ))):
        # nothing set up, or only what an earlier run left and nothing can put back further (after reset)
        if found:
            notes.append(f"{listed(found, False)} {'keeps' if len(found) == 1 else 'keep'} the typing setup this tool gave "
                         f"{'it' if len(found) == 1 else 'them'} earlier, as no copy from before is left")
        for word, what in (("gamepad", "the gamepad buttons"), ("typing", "the typing setup")):
            notes += [stays_clause(ps, what) for ps in [[p for p in stays if kinds[p - 1] == word]] if ps]
        return "not set up", None, "", "; ".join(notes)
    foreign = [p for p, w in live if w == "foreign"]
    if foreign:
        notes.insert(0, f"{listed(foreign, False)} {'keeps its' if len(foreign) == 1 else 'keep their'} own "
                        f"gamepad buttons")
    left = [p for p in pads if p not in (dest or {}) and kept[p - 1] == "since"]    # a press leaves it as it is
    if left:
        notes.append(stays_clause(left, "the gamepad buttons"))
    later = [p for p in sorted(set(since)) if p in (dest or {}) and on.get(p) == dest[p]]
    if later:
        notes.append(f"{listed(later, False)} {'keeps' if len(later) == 1 else 'keep'} the changes made to "
                     f"{'it' if len(later) == 1 else 'them'} outside this tool")
    note = "; ".join(notes)
    again = "needs the button again"
    # first what a press is refused for, or does nothing about: also while a change is interrupted
    if blind:
        return again, dest, f"{listed(blind, False)} could not be read", note
    if run == "reset":
        return again, dest or None, RESET_CUT, note
    if not dest and not unread:                  # the proposal found no profile
        return again, None, no_free(len(kinds), pads), note
    if refused:
        return again, dest, " and ".join(f"profile {p} cannot get {TITLE.get(dest.get(p), 'its layout')}: "
                                         f"{refusal_text(c)}" for p, c in sorted(refused.items())), note
    if interrupted:
        return again, dest, SETUP_CUT, note
    if unread:
        return again, dest, f"{listed(unread, False)} could not be read", note
    extra = [p for p in pads if p not in dest and p not in left]
    if extra:
        one = len(extra) == 1
        return again, dest, (f"{listed(extra, False)} {'is a gamepad' if one else 'are gamepads'} but not "
                             f"{'one of the profiles' if one else 'among the profiles'} chosen for the layouts"), note
    missing = [p for p in sorted(dest) if p not in pads or on.get(p) != dest[p]]
    if missing:
        what = [f"profile {p} does not carry {TITLE.get(dest[p], 'its layout')} yet" for p in missing]
        return again, dest, " and ".join(what), note
    if silent:
        return again, dest, f"every key of {listed(silent, False)} is switched off", note
    lost = [p for p in redo if p not in damaged]
    if lost:
        return again, dest, f"{listed(lost, False)} {'is' if len(lost) == 1 else 'are'} missing part of " \
                            f"{'its' if len(lost) == 1 else 'their'} setup", note
    if not pad_on:
        return again, dest, MODE_OFF, note
    if value is None:
        return again, dest, "the gamepad mode setting could not be read", note
    if value != PAD_ON:
        return again, dest, FLAG_OFF, note
    if game:
        return again, dest, (f"the {GAME_MODE} has its {own_settings(game)} on, which makes the gamepad profiles "
                             f"respond badly"), note
    if left_on:
        return again, dest, (f"the {own_settings(left_on)} of the {GAME_MODE} could not be switched off, so the gamepad "
                             f"profiles may respond badly while it is on"), note
    return "set up", dest, "", note


# reasons of setup_verdict that next_action tells apart
RESET_CUT = "putting the keyboard back was interrupted"
SETUP_CUT = "a change to the keyboard was interrupted"
MODE_OFF = "gamepad mode is off"
FLAG_OFF = "your other profiles do not type in gamepad mode yet"
NO_FREE = "every profile from 2 to {n} carries your own key settings"     # no destination: a press changes nothing


def next_action(v, dest=None):
    """What brings the keyboard on from a verdict (setup_verdict; dest: where the layouts would go, {} when there is no
    profile for them), for a panel that must name the right button -> "none" (all is set up); one press of the setup
    button: "setup" (nothing is set up yet), "finish setup" (a change was cut off), "mode on" (it only switches gamepad
    mode on, or on with the setting that keeps the other profiles typing), "repair" (it writes what is missing);
    "finish reset": the way back (reset) finishes what it began, while the setup button would set up again;
    "choose": pick profiles first, a press is refused; "replug": the keyboard gave no clean answer, replug it first."""
    state, _dest, why, _note = v
    if state == "set up":
        return "none"
    if state == "not set up":
        return "setup" if dest is None or dest else "choose"
    if why.endswith("could not be read"):
        return "replug"
    if why.startswith(NO_FREE.split("{")[0]) or " cannot get " in why:
        return "choose"
    return {RESET_CUT: "finish reset", SETUP_CUT: "finish setup", MODE_OFF: "mode on", FLAG_OFF: "mode on"}.get(
        why, "repair")


def no_free(n, pads):
    """NO_FREE as a clause; pads: gamepad profiles that stay (a layout is never replaced by the other one)."""
    return NO_FREE.format(n=n) + (" or a gamepad layout" if pads else "")


def refusal_text(code):
    """'it ...': why a press is refused for a destination (a code of why_refused), without a way on."""
    why, _, word = code.partition(":")
    if why == "cannot":
        return CANNOT.get(word, CANNOT["missing"])
    return left_why(why)


def stays_clause(ps, what):
    """'profile 1 keeps the typing setup this tool gave it, as it was changed outside this tool since and putting it
    back would undo that change' (a profile setup_facts calls "since")."""
    one = len(ps) == 1
    return (f"{listed(ps, False)} {'keeps' if one else 'keep'} {what} this tool gave {'it' if one else 'them'}, as "
            f"{'it was' if one else 'they were'} changed outside this tool since and putting {'it' if one else 'them'} "
            f"back would undo that change")


def where(dest, word="on"):
    """{3: "standard", 4: "racing"} -> 'Standard on profile 3 (Fn+E) and Racing on profile 4 (Fn+R)'."""
    order = sorted(dest.items(), key=lambda x: (LAYOUT_NAMES.index(x[1]) if x[1] in LAYOUT_NAMES else 9, x[0]))
    return " and ".join(f"{TITLE.get(n, 'A gamepad layout')} {word} profile {p} ({fn_key(p)})" for p, n in order)


def verdict_text(v):
    state, dest, why, note = v
    if state == "set up":
        return f"set up ({where(dest)}" + (f"; {note}" if note else "") + ")"
    if state == "not set up":
        return "not set up" + (f" ({note})" if note else "")
    act = next_action(v)
    if act == "replug":
        why += "; unplug and replug the keyboard first"
    if act == "finish reset":
        why += "; gamepad.py setup sets the gamepad profiles up again instead"
        return f"needs gamepad.py reset again ({why}" + (f"; {note}" if note else "") + ")"
    if act == "choose":
        return f"needs a choice: gamepad.py setup --standard N --racing M ({why}" + (f"; {note}" if note else "") + ")"
    return f"needs gamepad.py setup again ({why}" + (f"; {note}" if note else "") + ")"


def tool_refs(ctx):
    """True when the profile file names a file of this tool (its assignment map among them)."""
    return any(tool_id(f) for f in bp.profile_refs(ctx["prof"]))


def unread_profiles(k, plist):
    """Profiles whose file or assignment map gives no clean answer. While one is unknown, which files are
    free is unknown too, so the one action writes nothing (ownership refuses the same). Only reads."""
    out = []
    for i, fid in enumerate(plist, 1):
        try:
            prof = k.read_strict(fid)
            if prof is None or len(prof) < 16:
                out.append(i)
                continue
            chain(k, prof, f"profile {i}")
        except (bp.Unreadable, Refused):
            out.append(i)
    return out


def setup_facts(k, plist, store):
    """Per profile 1..n -> (profile_kind, kept) for setup_verdict. kept, only for a profile that names files of
    this tool, no marker (the next press settles that first) and no backup from before this tool changed it
    (next_clean_backup): "damaged" when it is not whole (profile_whole), else "found"; with such a backup but changed
    outside this tool since in a way putting it back would undo (since_files None): "since"; for an unknown
    profile without a marker that the one action cannot change: "cannot:<code>" (cannot_code); "silent" for a plain
    profile with every key off (is_silent); otherwise None (a plain profile is not to be changed). Only reads."""
    size = keymap_size(k, plist)
    marked = set(read_markers(store))
    out = []
    for p in range(1, len(plist) + 1):
        try:
            ctx = profile_ctx(k, p)
        except Refused:
            out.append(("unknown", None))
            continue
        kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
        kept = None
        d = next_clean_backup(store, ctx)[0] if tool_refs(ctx) and ctx["fid"] not in marked else False
        if d is None:
            kept = "found" if profile_whole(k, ctx, size, kind != "gamepad") else "damaged"
        elif d:
            try:
                kept = "since" if since_files(k, ctx, read_backup(d, p)[1]) is None else None
            except Refused:
                kept = None                      # not known: the press reads again and says what it finds
        elif kind == "unknown" and ctx["fid"] not in marked:
            code = cannot_code(k, ctx)
            kept = f"cannot:{code}" if code else None
        elif kind == "plain" and ctx["fid"] not in marked and is_silent(k.read_file, ctx["prof"]):
            kept = "silent"
        out.append((kind, kept))
    return out


# Plain reasons for a profile the one action leaves as it is (no file ids, paths or commands but the
# caller's words). setup_run and reset_run record a code (why_refused); left_sentence says it.
LEFT = {
    "foreign": "{it} {has} gamepad buttons that this tool did not make",
    "unread": "{its} settings could not be read; {again}, and if that does not help, unplug and replug the keyboard first",
    "nocopy": "this tool changed {them} earlier and kept no copy of {them} from before, so {it} {stays} as {it} {is} now",
    "blocked": "an earlier change to {them} was interrupted and no copy of {them} from before is left, so {it} cannot be "
               "put back",
    "damaged": "an earlier change to {them} was interrupted and cut part of {its} settings short, and no copy of {them} "
               "from before is left, so {it} could not be repaired",
    "since": "{it} {was} changed outside this tool after this tool changed {them}, and putting {them} back would undo that "
             "change",
    "unsafe": "this tool cannot change {them} safely",
}
ONE = {"it": "it", "its": "its", "them": "it", "has": "has", "is": "is", "was": "was", "stays": "stays"}
MANY = {"it": "they", "its": "their", "them": "them", "has": "have", "is": "are", "was": "were", "stays": "stay"}


def left_why(code, again="", n=1):
    """The clause of LEFT for a code of why_refused, about n profiles."""
    return LEFT.get(code.partition(":")[0], LEFT["unsafe"]).format(again=again, **(ONE if n == 1 else MANY))


def by_trouble(pairs):
    """[(profile, code of why_refused)] -> [([profiles], code)] in order: one sentence for all with the same trouble; the
    codes that say more about one profile (damaged, cannot) stay apart."""
    out = {}
    for p, code in pairs:
        out.setdefault((code, p if ":" in code else None), []).append(p)
    return [(ps, code) for (code, _p), ps in out.items()]


WORD_NOW = {"plain": "types, also in gamepad mode", "typing": "types, also in gamepad mode",
            "gamepad": "is a gamepad profile", "unknown": "cannot be read"}


def why_refused(e):
    """A Refused of one profile -> a code of LEFT ("damaged:<word>" for Damaged, "cannot:<code>" for Cannot)."""
    if isinstance(e, Cannot):
        return f"cannot:{e.code}"
    if isinstance(e, Damaged):
        return f"damaged:{e.word}"
    if isinstance(e, Blocked):
        return "blocked"
    if isinstance(e, ChangedSince):
        return "since"
    if NO_BACKUP_BEFORE in str(e):
        return "nocopy"
    if UNKNOWN_HINT in str(e) or "cannot read" in str(e) or "cannot be read" in str(e):
        return "unread"
    return "unsafe"


def left_sentence(ps, code, again, back_name=None):
    """'Profile P was left as it is: <why>.' for the profiles of one trouble (by_trouble) (+ what a damaged one does now;
    back_name: the way back's name, which leaves it so too)."""
    why, _, word = code.partition(":")
    if why == "cannot":
        return f"{listed(ps)} was left as it is: {CANNOT.get(word, CANNOT['missing'])}, {CANNOT_SO.get(word, CANNOT_SO['missing'])}."
    text = (f"{listed(ps)} {'was left as it is' if len(ps) == 1 else 'were left as they are'}: "
            f"{left_why(code, again, len(ps))}.")
    if why == "damaged":
        text += f" As far as this tool can tell, it now {WORD_NOW.get(word, WORD_NOW['unknown'])}"
        text += f"; {back_name} leaves it so." if back_name else "."
    return text


def original_backup(store, ctx, marker, k):
    """The backup of the profile from before this tool changed it: the interrupted run's (backup_for), else
    the newest complete clean one -> folder or None. A backup is never taken of a profile that holds
    this tool's files or has a marker (typing_backup), so this is the original (or, with a marker of a run
    that worked from a copy as found, that copy)."""
    if marker is not None:
        return backup_for(store, ctx, marker, k)[0]
    return next_clean_backup(store, ctx)[0]


class _Stop(Exception):
    """A step that wrote and did not verify: the one action stops there (text: what and how to go on)."""


class ChangedSince(Refused):
    """A profile changed outside this tool since this tool changed it, in a way since_files cannot keep while
    putting it back: it is left as it is (M1 of an earlier review); nothing written."""
    def __init__(self, p):
        super().__init__(f"profile {p} was changed outside this tool since this tool changed it, and putting it back "
                         f"would undo that change; nothing written")


def put_back(k, ctx, marker, store, gate, o, size, reset=False, aside=None):
    """restore_one from the original backup, keeping every change made outside this tool since (since_files; o["since"]
    gets the profile when there was one; ChangedSince when it cannot be kept); o["restored"] gets the profile. Without
    one, for reset: from the copy as found (found_backup; recorded in o["found"]; nothing written when the profile is
    already so). aside: as in since_files, for a profile that gets a layout next. A profile that carries a layout of this tool or has every key off (is_silent), and has no copy that
    types: make_plain (o["plain"]); for reset also one with the typing setup of an earlier version and no copy at all
    (o["untyped"]), or whose copy as found a reset made (it had begun to do that). Damaged when the profile is not whole and has no original; Refused (nothing
    written) when there is no copy at all of another one. -> text."""
    p = ctx["profile"]
    silent = marker is None and is_silent(k.read_file, ctx["prof"])
    d, found = original_backup(store, ctx, marker, k), False
    if marker is not None and marker.get("command") == "reset" and is_found(d):    # make_plain was cut off
        return make_plain(k, ctx, marker, store, gate, o)
    if d is None and marker is None:
        check_whole(k, ctx, size, not (silent or ctx["amap_fid"] in bp.OWN))     # make_plain needs no actuation file
        d = found_backup(store, ctx)[0] if reset else None
        if reset and (profile_word(k, ctx["prof"]) == "typing" if d is None else manifest(d).get(AS_FOUND) == "reset"):
            return make_plain(k, ctx, marker, store, gate, o)
        found = d is not None
    man, files = read_backup(d, p) if d is not None else (None, None)
    no_way_back = not can_type(files, ctx["fid"]) if files is not None else (silent or ctx["amap_fid"] in bp.OWN)
    if no_way_back:
        return make_plain(k, ctx, marker, store, gate, o)
    if d is None:
        raise Refused(f"profile {p} holds files of this tool but {store} {NO_BACKUP_BEFORE}; nothing written")
    kept = {}
    if found:
        o["found"].append((p, found_date(d)))
        if is_back(k, ctx, files):
            return f"profile {p} is as its copy as found {d}: nothing written"
    elif marker is not None:                      # half-written: its backup, with what the interrupted run was keeping
        kept = marker_kept(marker) if d == marker.get("backup") else {}
        files = {**files, **kept}
    else:
        merged = since_files(k, ctx, files, aside)
        if merged is None and silent:
            return make_plain(k, ctx, marker, store, gate, o)
        if merged is None:
            raise ChangedSince(p)
        kept, files = {f: b for f, b in merged.items() if files.get(f) != b}, merged
    text, bad, left = restore_one(k, ctx, man, files, d, store, gate, kept)
    if bad or left:
        raise _Stop(f"restore of profile {p} from {d}: readback mismatch {bad}, not deleted {left}")
    if kept:
        o["since"].append(p)
    if not found:
        o["restored"].append(p)
    return (text + fallback_note(marker, d) + (" (its copy as found)" if found else "")
            + ("; kept the changes made outside this tool since" if kept else ""))


def make_plain(k, ctx, marker, store, gate, o):
    """The way back to typing of a profile without a copy that types (M1 of an earlier review): this
    tool's assignments go, every key without an assignment of the user's gets its own function back, and so does the
    factory Fn row where this tool had replaced it; the user's assignments stay, those a layout had taken from the copy
    as found (take_found, kept first) included. They are held by a map in bp.POOL, none when there are none.
    A layout key at this tool's distance gets the one the copy as found has, where that is another one (a press had
    replaced it); the others stay: what they were is not known. Write order as typing_one's. -> text; o["untyped"] gets
    a profile that had the typing setup, o["plain"] another one: (profile, every key was off, its analog keys still
    react at a light touch, False: it stays without a layout)."""
    p, kfid = ctx["profile"], ctx["keymap_fid"]
    if not kfid:
        raise Refused(f"profile {p} has no key-mapping file")
    silent = marker is None and is_silent(k.read_file, ctx["prof"])
    bdir, files = backup_for(store, ctx, marker, k) if marker is not None else take_found(k, ctx, store, "reset")[::2]
    if marker is not None and bdir == marker.get("backup"):
        files = {**files, **marker_kept(marker)}  # its key-mapping and actuation file as that run was writing them
    km_dev = read_or_refuse(k, kfid, f"profile {p}")
    km_old = base(kfid, km_dev, files if marker is not None else None)
    if km_old is None:
        raise Refused(f"cannot read key-mapping file {kfid}")
    raw = read_or_refuse(k, ctx["amap_fid"], f"profile {p}") if ctx["amap_fid"] else None
    amf = bp.field(files[ctx["fid"]], bp.AMAP_OFS)
    try:
        entries = bp.parse_assignment_map(raw) if raw else []
        before = bp.parse_assignment_map(files[amf]) if files.get(amf) else []
    except ValueError as e:
        raise Refused(f"profile {p}: assignment map: {e}")
    theirs = lambda acts: [a for a in acts if not tool_id(a[1])]
    user = {key: theirs(acts) for key, acts in entries if theirs(acts)}
    taken = {key for key, acts in entries if any(a[1] in bp.OWN for a in acts)} - set(user)
    try:
        user.update({key: theirs(acts) for key, acts in before if key in taken and theirs(acts)
                     and all(k.file_exists(a[1]) for a in theirs(acts))})
    except bp.Unreadable as e:
        raise Refused(f"{e} ({UNKNOWN_HINT})")
    mine, others, existing = ownership(k, ctx)
    pool = {f for f in existing if f in bp.POOL}
    amap, amap_fid = bp.assignment_map([], user.items()), 0
    if user:
        amap_fid = ctx["amap_fid"] if ctx["amap_fid"] in bp.POOL and raw == amap else \
            plan_pool([], ctx["amap_fid"], others, pool, {}, mine)[1]
    # after an interrupted run the profile may have lost its map already: the copy tells what it held
    held = entries if marker is None or any(tool_id(a[1]) for _k, acts in entries for a in acts) else before
    typed = any(a[1] in bp.POOL for _k, acts in held for a in acts) and \
        not any(a[1] in bp.OWN for _k, acts in held for a in acts)
    fn = {key for key, acts in held for a in acts if a[0] == FLAG_FN and tool_id(a[1])} \
        - {key for key, acts in user.items() for a in acts if a[0] == FLAG_FN}
    km = bp.keymap_file(km_old, (), loose_keys(km_old, user.items()), (), [key for key in fn if km_old[2 + key]])
    check_typing_keymap(km, km_old)               # bits 0 and 1 of keys may only be set
    act_fid = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    act_dev = k.read_file(act_fid) if act_fid in bp.PROFILE_REGION else None
    act_old = base(act_fid, act_dev, files if marker is not None and act_fid not in others else None)
    layout_keys = {key for key, acts in entries if any(a[1] in bp.OWN for a in acts)} if entries else known_analog()
    near, back = near_keys(act_old, layout_keys, files.get(act_fid))
    act_new = actuation_plan(act_fid, act_old, [], others, back)[0]
    if act_new is None:
        back = {}
        act_new = act_old if act_old != act_dev else None
    else:
        check_actuation_write(act_old, act_new, back)
    light = bool(near - set(back))
    kept = {kfid: km, **({} if act_new is None and act_dev is None else {act_fid: act_dev if act_new is None else act_new})}
    stale = sorted(f for f in mine | existing if f != amap_fid and f not in others)
    p1 = bp.profile_file(ctx["prof"], amap_fid)
    p2 = bp.profile_file(ctx["prof"], amap_fid, time.time())
    check_profile_write(ctx["prof"], p2)
    gate()
    k.allow_write(ctx["fid"])
    k.allow_write(kfid)
    if act_new is not None:
        k.allow_write(act_fid)
    bad = []
    try:
        with HostMode(k, store, lambda: write_marker(store, ctx, "reset", bdir, run=gate.run, kept=kept), gate.run):
            if amap_fid != ctx["amap_fid"]:
                if amap_fid:
                    write_verified(k, amap_fid, amap, bad, fresh=True)
                if not bad:                       # the pointer moves only onto a verified file
                    write_verified(k, ctx["fid"], p1, bad)
            if not bad and km != km_dev:
                write_verified(k, kfid, km, bad)
            if not bad and act_new is not None:
                write_verified(k, act_fid, act_new, bad)
            if not bad:                           # a new cookie: the keyboard loads the profile again
                write_verified(k, ctx["fid"], p2, bad)
            if not bad:
                for f in stale:
                    delete(k, f)
    except RuntimeError as e:
        raise interrupted("reset", p, e, k, run=gate.run) from e
    if bad:
        raise _Stop(f"reset of profile {p}: readback mismatch in files {bad}")
    clear_marker(store, ctx["fid"])
    if typed:
        o["untyped"].append(p)
    else:
        o["plain"].append((p, silent, light, False))
    return (f"profile {p}: no copy that types; every key without an assignment of yours has its own function again, kept "
            f"{len(user)} of your assignments, deleted {len(stale)} files of this tool, copy as found {bdir}"
            + (f", {len(back)} actuation distances from it" if back else ""))


def settle(k, ctx, marker, store, markers, o, size):
    """A marker of an interrupted run that no backup can put back (backup_for: Blocked) is deleted
    (forget_marker) and the profile is taken as it is now: -> None; Damaged when a file of it reads cut short
    (the marker is deleted then too: nothing can repair it, and a marker kept would ask for the button for
    ever). A marker a backup can still put back is returned as it is. Only reads the keyboard."""
    try:
        backup_for(store, ctx, marker, k)
        return marker
    except Blocked:
        pass
    host = forget_marker(k, store, ctx, marker, "setup")
    markers.pop(ctx["fid"], None)
    o["details"].append(f"profile {ctx['profile']}: no backup can put back the interrupted {marker.get('command')}, "
                        f"so its record was deleted and the profile is taken as it is now{host}")
    check_whole(k, ctx, size)
    return None


def near_keys(act, keys, copy):
    """({keys of `keys` at this tool's distance in actuation file act}, {of those, key: its distance in copy, where that is
    another one}); nothing when act cannot be read as one."""
    try:
        near = {key for key, i in bp.actuation_entries(act).items() if key in keys and act[i] == ANALOG_DISTANCE}
    except (TypeError, ValueError):
        return set(), {}
    try:
        return near, {key: copy[i] for key, i in bp.actuation_entries(copy).items()
                      if key in near and copy[i] != ANALOG_DISTANCE}
    except (TypeError, ValueError):
        return near, {}


def light_touch(k, ctx):
    """True when a key with a layout action of this tool (bp.OWN) is at the analog keys' actuation distance; on a profile
    without a map (its assignments are gone): a key that any version of the layouts makes analog."""
    try:
        entries = bp.parse_assignment_map(k.read_file(ctx["amap_fid"])) if ctx["amap_fid"] else None
        act = k.read_file(bp.field(ctx["prof"], bp.ACTUATION_OFS))
        pos = bp.actuation_entries(act)
    except (TypeError, ValueError):
        return False
    keys = known_analog() if entries is None else {key for key, acts in entries if any(a[1] in bp.OWN for a in acts)}
    return any(act[pos[key]] == ANALOG_DISTANCE for key in keys if key in pos)


def same_actions(a, b):
    """True when two lists of assignment-map entries hold the same actions, in any order of the keys (other software
    writes its own order) and with no key twice."""
    return len(a) == len(b) == len(dict(a)) and dict(a) == dict(b)


def pad_is_so(k, ctx, layout):
    """True when the profile carries what apply_one would write for this layout, so that nothing is to be written: the
    map holds the layout's keys (each on a file of bp.OWN with the right bytes) and the user's entries, nothing else of
    this tool; bit 0 is clear for the layout keys and every key without an assignment (loose_keys); every
    analog key is at this tool's distance (ANALOG_DISTANCE), whatever other software set since. Only reads."""
    fid = ctx["amap_fid"]
    if fid not in bp.OWN or not ctx["keymap_fid"]:
        return False
    try:
        amap = k.read_strict(fid)
        entries = bp.parse_assignment_map(amap) if amap else None
    except (bp.Unreadable, ValueError):
        return False
    if entries is None:
        return False
    keep = merge_plan(layout, entries)[0]
    cur = dict(entries)
    want = list(keep)
    for key, t in layout:
        acts = cur.get(key) or []
        if len(acts) != 1 or acts[0][0] != 0 or acts[0][1] not in bp.OWN:
            return False
        if k.read_file(acts[0][1]) != bp.remap_file(*t):
            return False
        want.append((key, [(0, acts[0][1], bp.OPT_PRESS_RELEASE, 0)]))
    if not same_actions(want, entries):
        return False
    km = k.read_file(ctx["keymap_fid"])
    try:
        if km is None or bp.keymap_file(km, [key for key, _t in layout] + loose_keys(km, entries)) != km:
            return False
    except ValueError:
        return False
    akeys = analog_keys(layout)
    act_fid = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    act = k.read_file(act_fid) if akeys and act_fid in bp.PROFILE_REGION else None
    others = set()                               # files other profiles name directly (an actuation file is one)
    for i, fid in enumerate(ctx["plist"], 1):
        p = k.read_file(fid) if i != ctx["profile"] else None
        if i != ctx["profile"]:
            if p is None:
                return False
            others |= set(bp.profile_refs(p)) | {fid}
    return actuation_plan(act_fid, act, akeys, others)[0] is None


def original_files(store, ctx):
    """{fid: bytes} of the profile's backup from before this tool changed it (next_clean_backup), or None."""
    return next_clean_backup(store, ctx)[1]


def held_keys(k, ctx, files, layout):
    """{key: distance} of a profile that carries a layout of this tool, for the primary distances the user changed since
    on keys that `layout` (the one it has or gets) does not make analog: they stay. Never an analog key of layout: setup
    always sets those to ANALOG_DISTANCE. files: the profile's original (original_files; None: unknown, then only a key
    the present layout makes analog is judged, by the keyboard's default). Changed: not the original's distance, nor, on
    a key the present layout makes analog, this tool's. Only reads."""
    fid = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    if ctx["amap_fid"] not in bp.OWN or fid not in bp.PROFILE_REGION:
        return {}
    try:
        act = k.read_file(fid)
        pos = bp.actuation_entries(act)
        entries = bp.parse_assignment_map(k.read_file(ctx["amap_fid"]))
    except (TypeError, ValueError):
        return {}
    ours = {key for key, acts in entries for a in acts
            if a[0] == 0 and a[1] in bp.OWN and is_analog(k.read_file(a[1]))}
    try:
        orig = (files or {}).get(fid)
        before = {key: orig[i] for key, i in bp.actuation_entries(orig).items()}
    except (TypeError, ValueError):
        before = {key: ACT_DEFAULT["primary"][1] for key in ours}
    return {key: act[i] for key, i in pos.items() if key in before and key not in analog_keys(layout)
            and act[i] != before[key] and not (key in ours and act[i] == ANALOG_DISTANCE)}


def unsaved(k, ctx, layout, copy):
    """On a profile without a copy from before: True when a layout key has another assignment of the user's now than in
    its copy as found (it is made once and may be older), which writing the layout would replace. Only reads."""
    keys = {key for key, _t in layout}

    def theirs(files, amf):
        entries = bp.parse_assignment_map(files(amf)) if amf else []
        return {key: [a for a in acts if not tool_id(a[1])] for key, acts in entries
                if key in keys and any(not tool_id(a[1]) for a in acts)}
    try:
        now, then = theirs(k.read_file, ctx["amap_fid"]), theirs(copy.get, bp.field(copy[ctx["fid"]], bp.AMAP_OFS))
    except (KeyError, TypeError, ValueError):
        return True
    return any(acts != then.get(key) for key, acts in now.items())


def in_place(k, ctx, layout, files):
    """Can the layout be written over the layout of this tool the profile carries, with every change the user made since
    kept and the original (files) still the one reset goes back to? Not when a key of the new layout has an action of
    the user's now, when the original has an action on a key only the old layout uses (it must come back), or when the
    profile names a key-mapping or actuation file the original does not hold. Only reads."""
    if ctx["amap_fid"] not in bp.OWN:
        return False
    keys = {key for key, _t in layout}
    try:
        now = bp.parse_assignment_map(k.read_file(ctx["amap_fid"]))
        amf = bp.field(files[ctx["fid"]], bp.AMAP_OFS)
        before = bp.parse_assignment_map(files[amf]) if amf else []
        km = k.read_file(ctx["keymap_fid"])
        if km is None or len(files[ctx["keymap_fid"]]) != len(km):
            return False
        act = bp.field(ctx["prof"], bp.ACTUATION_OFS)
        if act in bp.PROFILE_REGION:
            bp.actuation_entries(k.read_file(act))
            bp.actuation_entries(files[act])
    except (KeyError, TypeError, ValueError):
        return False
    if any(key in keys and not tool_id(a[1]) for key, acts in now for a in acts):
        return False
    ours = {key for key, acts in now if any(tool_id(a[1]) for a in acts)}
    return not any(acts and key in ours and key not in keys for key, acts in before)


def typing_is_so(k, ctx, phys):
    """True when the profile carries exactly what typing_one would write now: its map is a pool map holding the
    typing plan (typing_plan from its present key-mapping file and assignments) on pool files with the right
    bytes, and the planned key-mapping bits are clear; typing_one would write nothing. Only reads."""
    fid = ctx["amap_fid"]
    if fid not in bp.POOL or not ctx["keymap_fid"]:
        return False
    try:
        km = k.read_strict(ctx["keymap_fid"])
        amap = k.read_strict(fid)
        entries = bp.parse_assignment_map(amap) if amap else None
    except (bp.Unreadable, ValueError):
        return False
    if km is None or entries is None:
        return False
    try:
        keep, ident, fn, targets = typing_plan(km, phys, entries)
    except Refused:
        return False
    ids = {}
    for f in sorted({f for _key, acts in entries for _fl, f, _o, _d in acts if f in bp.POOL}):
        d = k.read_file(f)
        if d is None or len(d) != 10 or d[:3] != bytes([0x6e, 7, bp.R_KEYBOARD]) or d[8] != 1:
            return False
        ids.setdefault((bp.R_KEYBOARD, d[9]), f)
    if not ident or any(t not in ids for t in targets):
        return False
    try:
        return same_actions(bp.parse_assignment_map(typing_map(keep, ident, fn, ids)), entries) and \
            bp.keymap_file(km, [key for key, _c in ident], (), [key for key, _c in fn]) == km
    except (ValueError, KeyError):
        return False


class Steps:
    """The steps of one run, for progress(step, total, text) (the panel's progress line; the command line's
    --timing) and the timing: each step's seconds and packets (o["steps"]). total may grow once, when the plan is
    known after the reads; step numbers only go up."""
    def __init__(self, progress, sent, total=2):
        self.fn, self.sent, self.total, self.log, self.began = progress, sent, total, [], None

    def __call__(self, text):
        self.close()
        self.log.append({"step": len(self.log) + 1, "text": text, "seconds": None, "packets": None})
        self.began = (time.monotonic(), self.sent())
        self.total = max(self.total, len(self.log))
        if self.fn:
            try:
                self.fn(len(self.log), self.total, text)
            except Exception:                    # noqa: BLE001 - a display must never stop a write
                pass

    def close(self):
        if self.log and self.began is not None:
            t, n = self.began
            self.log[-1].update(seconds=round(time.monotonic() - t, 3), packets=self.sent() - n)
            self.began = None


def timing_lines(steps):
    """o["steps"] -> lines for --timing: 'step 2/5 Profile 3: writing Standard: 1.23 s, 812 packets'."""
    n = len(steps)
    return [f"step {s['step']}/{n} {s['text']}: {s['seconds']} s, {s['packets']} packets" for s in steps] + [
        f"total: {round(sum(s['seconds'] or 0 for s in steps), 3)} s, {sum(s['packets'] or 0 for s in steps)} packets"]


class ModeStuck(RuntimeError):
    """Gamepad mode did not switch off before the one action's first write; nothing written."""


class PadOffSession:
    """The session of the one action. pad_off() switches gamepad mode off between two sessions (the keyboard
    re-enumerates): the old session is closed, the mode switched, a new one opened; the files allowed for
    writing carry over. Every other attribute is the session's (bp.Kb). wrote: a file was written or deleted;
    off: this session switched the mode off."""
    def __init__(self, store):
        self.store, self.wrote, self.off, self._s = store, False, False, None
        self._cache, self._sent = (None, None), 0

    def __enter__(self):
        s = Session()
        s.__enter__()                            # on an error it has closed what it opened
        self._s = s
        self._cache = s.k.use_cache(*self._cache)   # one run's reads, until the mode switch (pad_off)
        return self

    def __exit__(self, *exc):
        if self._s is not None:
            self._sent += self._s.k.sent
            self._s.__exit__(*exc)
            self._s = None

    @property
    def sent(self):
        return self._sent + (self._s.k.sent if self._s is not None else 0)

    def __getattr__(self, name):
        if name.startswith("_") or self.__dict__.get("_s") is None:
            raise AttributeError(name)
        return getattr(self._s.k, name)

    def write_file(self, fid, data):
        self.wrote = True
        return self._s.k.write_file(fid, data)

    def delete_file(self, fid):
        self.wrote = True
        return self._s.k.delete_file(fid)

    def pad_off(self):
        """Switch gamepad mode off. The keyboard re-enumerates: nothing read before is trusted after it (the read cache
        starts empty; L3 of an earlier review: that the switch changes no file is not shown)."""
        allowed = set(self._s.k.writable)
        self.__exit__(None, None, None)
        self._cache = (None, None)
        if not mode_switch(0, self.store):
            raise ModeStuck("gamepad mode did not switch off; nothing written")
        self.off = True
        self.__enter__()
        self._s.k.writable |= allowed


def mode_word():
    """Gamepad mode as the USB id shows it now: "on", "off", or "unknown" while the keyboard is not found."""
    return {PID_PAD: "on", PID_NORMAL: "off"}.get(usb_pid(), "unknown")


def tells_writes(run):
    """Decorator of setup_run and reset_run: an error that leaves the run carries what the run had sent by then (bp.WRITES): files (a profile or another file may be changed), sets (a property was set), and mode_now (mode_word) when
    gamepad mode is not as it was before the run, else None. with_writes and the panel word it."""
    @functools.wraps(run)
    def told(*a, **kw):
        before, mode = dict(bp.WRITES), mode_word()
        try:
            return run(*a, **kw)
        except Exception as e:
            e.files, e.sets = (bp.WRITES[x] > before[x] for x in ("files", "props"))
            now = mode_word()
            e.mode_now = now if e.sets and now != mode else None
            raise
    return told


def with_writes(msg, e):
    """The command line's text of an error, true about what the run had sent before it (tells_writes)."""
    if not (getattr(e, "files", False) or getattr(e, "sets", False)):
        return msg
    state = "" if e.mode_now is None else f"gamepad mode is {e.mode_now} now" if e.mode_now != "unknown" else \
        "the keyboard is not found now, so whether gamepad mode is on cannot be seen"
    if e.files:
        out = "; the keyboard may be only partly changed, run the same command again to finish it" + (state and f"; {state}")
    else:
        out = "; no profile was changed" + (state and f", but {state}")
    if "; nothing written" in msg:
        return msg.replace("; nothing written", out)
    return msg + out


class PadOffGate(WriteGate):
    """WriteGate that switches gamepad mode off when it is on (PadOffSession.pad_off), after the same checks: a run
    refused by them has not touched the mode; one stopped or refused part-way leaves it off, so every profile still
    types (M1 of an earlier review). The checks run again after the reconnect."""
    def __init__(self, conn, store, fids, pad, run=None):
        super().__init__(conn, store, fids, run)
        self.pad = pad
        self.first = None                        # called once, after the checks, right before the first write

    def __call__(self):
        first = not self.done
        if first and self.pad:
            self.check()
            self.begin()
            self.pad = False
            self.k.pad_off()
        note = super().__call__()
        if first and self.first:
            self.first()
        return note


def pad_preflight(k, profile, store, markers, size, layout=None):
    """Before the one action's first write: can profile N be made the gamepad from what reads show? Refused
    (nothing written) when its key-mapping or actuation file gives no clean answer, its assignments cannot
    be read, it has a file cut short and no backup from before (Damaged), the one action cannot change it
    (Cannot), or it must go back to its original first and no complete backup from before exists or that would undo a
    change made outside this tool since (ChangedSince). A profile that already carries layout (pad_is_so), or that gets
    it in place (in_place), is not put back, so it is not refused for that. A profile with a marker is
    left to settle and the run that finishes it. Only reads."""
    ctx = profile_ctx(k, profile)
    if markers.get(ctx["fid"]) is not None:
        return
    code = cannot_code(k, ctx)
    if code:
        raise Cannot(profile, code)
    who = f"profile {profile}"
    read_or_refuse(k, ctx["keymap_fid"], who)
    act = bp.field(ctx["prof"], bp.ACTUATION_OFS)
    if act in bp.PROFILE_REGION:
        read_or_refuse(k, act, who)
    kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
    if kind == "unknown":
        raise Refused(f"profile {profile}: its assignments cannot be read; nothing written")
    if found_now(k, ctx, store, size):
        copy = found_backup(store, ctx)[1]       # (None: the press makes it from the profile as it is)
        if copy is not None and layout is not None and unsaved(k, ctx, layout, copy):
            raise ChangedSince(profile)
        return
    if kind == "gamepad" and layout is not None and pad_is_so(k, ctx, layout):
        return
    mine = {f for f in chain(k, ctx["prof"], who) if tool_id(f)}
    if kind in ("gamepad", "typing") or mine:
        d = original_backup(store, ctx, None, k)
        if d is None:
            raise Refused(f"profile {profile} holds files of this tool but {store} {NO_BACKUP_BEFORE}; nothing written")
        files = read_backup(d, profile)[1]
        if since_files(k, ctx, files) is None and not (layout is not None and in_place(k, ctx, layout, files)):
            raise ChangedSince(profile)


def press_facts(k, plist, store, dest, markers=None):
    """What one press of the button meets, from the checks setup_run itself makes, for setup_verdict -> {"unread":
    [profiles that cannot be read: a press changes nothing], "refused": {destination: code of why_refused: a press
    changes nothing}, "redo": [profiles that look set up but that a press writes: a typing profile not typing_is_so, a
    destination that carries its layout but is not pad_is_so]}. dest: {profile: layout name}. Only reads."""
    markers = read_markers(store) if markers is None else markers
    out = {"unread": unread_profiles(k, plist), "refused": {}, "redo": []}
    if out["unread"]:
        return out
    size, raw = keymap_size(k, plist), k.get(P_PHYS_LAYOUT)
    for p in range(1, len(plist) + 1):
        ctx = profile_ctx(k, p)
        kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
        if p in dest:
            layout = load_layout(layout_file(dest[p]))
            try:
                pad_preflight(k, p, store, markers, size, layout)
            except Refused as e:
                code = why_refused(e)
                if code == "unread":
                    out["unread"].append(p)
                else:
                    out["refused"][p] = code
                continue
            if ctx["fid"] not in markers and kind == "gamepad" and not pad_is_so(k, ctx, layout):
                out["redo"].append(p)
        elif kind == "typing" and ctx["fid"] not in markers and raw and typing_lost(k, ctx, raw[0], store, size):
            out["redo"].append(p)
    return out


def typing_lost(k, ctx, phys, store, size):
    """True when a press writes a typing profile again (it is not typing_is_so) and can. Only reads."""
    if typing_is_so(k, ctx, phys):
        return False
    try:
        if next_clean_backup(store, ctx)[0] is None and not profile_whole(k, ctx, size):
            return False                         # Damaged: setup names it and leaves it
        km = read_or_refuse(k, ctx["keymap_fid"], "") if ctx["keymap_fid"] else None
        return km is not None and bool(typing_plan(km, phys, bp.parse_assignment_map(k.read_file(ctx["amap_fid"])))[1])
    except (Refused, TypeError, ValueError):
        return False


def check_choice(choice, n=5):
    """The user's choice {"standard": N, "racing": M or None} -> the same; Refused naming what is wrong (CQ7)."""
    if not isinstance(choice, dict) or set(choice) - {"standard", "racing"}:
        raise Refused("the choice must name standard and racing")
    std, rac = choice.get("standard"), choice.get("racing")
    for name, v in (("standard", std), ("racing", rac)):
        if v is None and name == "racing":
            continue
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= n:
            raise Refused(f"{name}: the profile must be a number from 1 to {n}" + (" or none" if name == "racing" else "")
                          + f", not {v!r}")
    if std == rac:
        raise Refused(f"standard and racing cannot both go on profile {std}")
    return {"standard": std, "racing": rac}


def write_dest(store, choice):
    write_json(os.path.join(store, DEST_FILE), choice)


def clear_dest(store):
    try:
        os.remove(os.path.join(store, DEST_FILE))
    except FileNotFoundError:
        pass


def read_before(store):
    """{layout name: profile} that BEFORE_FILE records (write_before); {} without a usable record."""
    try:
        with open(os.path.join(store, BEFORE_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    ok = isinstance(d, dict) and set(d) <= set(LAYOUT_NAMES) and all(type(p) is int for p in d.values()) \
        and len(set(d.values())) == len(d)
    return d if ok else {}


def write_before(k, plist, store, markers):
    """reset, before it writes a profile: record which profile has which layout (layout_names; two that fit: not
    recorded). What an earlier reset recorded and no setup has removed since stays, unless the layout or the profile has
    another place now: a reset that was cut off has taken some layouts off already."""
    known, now = {n: versions(n) for n in LAYOUT_NAMES}, {}
    for p in range(1, len(plist) + 1):
        try:
            ctx = profile_ctx(k, p)
        except Refused:
            continue
        names = layout_names(k, ctx, markers.get(ctx["fid"]), known)
        if len(names) == 1:
            now.setdefault(names[0], p)
    old = {n: p for n, p in read_before(store).items() if n not in now and p not in now.values()}
    if now:
        write_json(os.path.join(store, BEFORE_FILE), {**old, **now})


def clear_before(store):
    try:
        os.remove(os.path.join(store, BEFORE_FILE))
    except FileNotFoundError:
        pass


def layouts_on(k, plist):
    """{profile: shipped layout name} for each profile that carries one exactly (layout_on). Only reads."""
    wanted = {n: layout_targets(n) for n in LAYOUT_NAMES}
    out = {}
    for p in range(1, len(plist) + 1):
        try:
            name = layout_on(k, profile_ctx(k, p), wanted)
        except Refused:
            continue
        if name:
            out[p] = name
    return out


@tells_writes
def setup_run(choice=None, store=None, progress=None):
    """The one action: Standard and Racing go where the proposal says (proposal) or where the user chose
    (choice: {"standard": N, "racing": M or None}, recorded in destinations.json until reset); every other profile
    types, which gamepad mode's own flag does (PAD_ON): one without a layout is not written; gamepad mode is on. Before the first write: every profile file and map reads
    (unread_profiles) and each destination can get its layout (pad_preflight); else nothing is written. Gamepad mode,
    when on, is switched off right before the first write (PadOffGate) and on again only at the end, when the
    keyboard reads as set up with the layouts where they go (setup_verdict); a run that stops or is refused part-way
    leaves it off, so every profile types; a run that wrote nothing leaves it as it was. A keyboard that reads as set up
    then gets Game Mode's own settings switched off (game_off; a failure there is named, and the run stays recorded as
    unfinished: write_run). Order: the other profiles
    first (a gamepad of this tool that is not a destination, or a profile an interrupted run left, goes back to its
    original; this frees layout ids before the destinations take theirs), then Standard, then Racing
    (back to the original when it types or holds another layout of this tool, then apply). A profile already as
    the run would leave it (typing_is_so, pad_is_so) is skipped. A profile this tool changed earlier with no backup
    from before is taken as it is now (a copy as found is kept: take_found); an interrupted run no backup can put
    back is settled first (settle); a profile the one action cannot change is named (cannot_code).
    progress(step, total, text): called as each step starts (Steps). One read cache for the whole run.
    -> dict (setup_sentence and the details; "steps": each step's seconds and packets)."""
    store = store or osplat.data_dir()
    if choice is not None:
        choice = check_choice(choice)
    was_pad = usb_pid() == PID_PAD
    o = {"dest": {}, "pads": [], "typing": [], "found": [], "left": [], "nofree": None,
         "details": [], "wrote": False, "stopped": None, "failed": [], "mode": None, "choice": choice is not None,
         "restored": [], "stuck": False, "changed": False, "complete": False, "kinds": None, "mode_now": None,
         "steps": [], "since": [], "plain": [], "untyped": [], "silent": [], "far": [], "no_racing": None, "game": None}
    conn = PadOffSession(store)
    steps = Steps(progress, lambda: conn.sent)
    gate = None
    try:
        steps("Reading the keyboard")
        with conn as k:
            plist = profile_ctx(k, 1)["plist"]
            is_on = was_pad and pad_value(k) == PAD_ON   # else a finished run switches it on, also from value 1
            if choice is not None:
                check_choice(choice, len(plist))
            gate = PadOffGate(k, store, plist, was_pad, "setup")
            markers = read_markers(store)
            had_markers = bool(markers)
            o["wrote"] = had_markers             # an interrupted run: load what it wrote
            p = None
            try:
                if markers or host_left(store):
                    gate()
                raw = k.get(P_PHYS_LAYOUT)
                if raw is None:
                    raise Refused("cannot read the physical layout (property 0x0041); nothing written")
                size = keymap_size(k, plist)
                o["unread"] = unread_profiles(k, plist)
                if choice is not None:
                    where_to = choice
                elif not o["unread"]:
                    where_to = proposal(k, plist, store, markers)
                else:
                    where_to = {}
                o["dest"] = dest_of(where_to)
                o["stale"] = where_to.get("stale")
                if where_to.get("source") == "choice" and where_to["racing"] is None:     # the user's choice, kept
                    o["no_racing"] = [q for q in where_to["free"] if q not in o["dest"]]
                o["nofree"] = no_free(len(plist), where_to.get("stays")) if not o["unread"] and not o["dest"] else None
                if not o["unread"]:
                    for q in sorted(o["dest"]):
                        try:
                            pad_preflight(k, q, store, markers, size, load_layout(layout_file(o["dest"][q])))
                        except Refused as e:
                            o["failed"].append((q, why_refused(e)))
                            o["details"].append(f"profile {q} not changed, nor any other: {e}")
                go = not o["unread"] and not o["failed"] and bool(o["dest"])
                others = [q for q in range(1, len(plist) + 1) if q not in o["dest"]]
                pads = sorted(o["dest"], key=lambda q: LAYOUT_NAMES.index(o["dest"][q]))
                work, quiet = plan_work(k, others, pads, o["dest"], raw[0], store, markers, size) if go else ({}, set())
                # the user's choice holds until reset, also for a run cut short, and also when nothing is to be
                # written (M2 of an earlier review); a record that could not be used goes (L1)
                note = (lambda: (write_dest(store, choice), clear_before(store))) if choice is not None else \
                    (lambda: clear_dest(store)) if where_to.get("stale") else None
                if go and note:
                    if gate.done or not work:    # written already (an interrupted run's host mode), or nothing to write
                        note()
                    else:
                        gate.first = note
                if go:
                    steps.total = 1 + (1 if work and was_pad else 0) + len(work) + 1 + (1 if work or not is_on else 0)
                if work:
                    if was_pad:
                        steps("Switching gamepad mode off (the keyboard reconnects)")
                    gate()                       # checks for other programs, mode off: right before the writes
                for p in others if go else []:
                    if p in quiet:
                        o["typing"].append(p)
                        o["details"].append(f"profile {p}: types already, nothing written")
                        continue
                    if p in work:
                        steps(work[p])
                    setup_typing(k, p, raw[0], store, markers, gate, o, size)   # else: named, nothing written
                for p in pads if go else []:
                    name = o["dest"][p]
                    if p not in work:
                        o["pads"].append(p)
                        o["details"].append(f"profile {p} already carries layout {name}.json")
                        continue
                    steps(work[p])
                    setup_pad(k, p, load_layout(layout_file(name)), layout_file(name), store, markers, gate, o, size)
                o["since"] += [q for q in where_to.get("since", []) if q in o["pads"] and q not in o["since"]]
                if o["wrote"] and o["pads"] and had_markers:
                    # an interrupted run's files that its finishing run did not reuse (apply_one takes free ids)
                    try:
                        n = delete_orphans(k, plist, store, gate)
                        if n:
                            o["details"].append(f"deleted {n} unused files of this tool left by the interrupted run")
                    except Refused as e:
                        o["details"].append(f"unused files of this tool not checked: {e}")
            except ModeStuck as e:
                o["stuck"] = True
                o["details"].append(str(e))
            except (Interrupted, _Stop) as e:
                o["stopped"] = (p, str(e))
            except RuntimeError as e:            # Busy before the first write, or a read without an answer
                if not conn.wrote and not gate.done:     # nothing written yet: the plain error as it is
                    raise
                o["stopped"] = (p, str(e))
            if not o["stuck"] and o["dest"]:
                steps("Checking")
                try:
                    facts = setup_facts(k, plist, store)
                    o["kinds"] = [f[0] for f in facts]
                    o["silent"] = [q for q, f in enumerate(facts, 1) if f[1] == "silent"]
                    v = setup_verdict(True, o["kinds"], bool(read_markers(store)) or host_left(store),
                                      [f[1] for f in facts], o["dest"], layouts_on(k, plist), value=PAD_ON)
                    o["complete"] = v[0] == "set up" and sorted(o["pads"]) == sorted(o["dest"]) \
                        and not o["stopped"]
                    if o["complete"]:            # (no reconnect needed: a run with nothing else to write has its own gate)
                        o["game"] = game_off(k, store, gate if gate.done else WriteGate(k, store, plist, "setup"))
                        o["details"] += o["game"]["details"]
                except (Refused, RuntimeError, OSError) as e:
                    o["details"].append(f"the keyboard could not be read after the run: {e}")
    except BaseException:
        if conn.off and not conn.wrote:          # nothing written: gamepad mode back as it was
            mode_switch(1, store)
        if gate is not None and gate.undo and not conn.wrote and (usb_pid() == PID_PAD) == was_pad:
            gate.undo()                          # nothing was changed: no record of this run
        raise
    finally:
        steps.close()
        o["steps"] = steps.log
    o["changed"] = conn.wrote
    if gate is not None and gate.note:
        o["details"].insert(0, gate.note)
    if o.get("unread"):
        o["details"].append(f"not read cleanly: {listed(o['unread'], False)}; nothing written")
    if o["complete"]:
        if usb_pid() != PID_PAD or not is_on:
            steps("Switching gamepad mode on")
            gate.begin()
            o["mode"] = "on" if mode_switch(1, store) else "not on"
    elif conn.off and not conn.wrote:            # nothing written: gamepad mode back as it was
        steps("Switching gamepad mode back on")
        o["mode"] = "back on" if mode_switch(1, store) else "not back on"
    elif conn.off:
        o["mode"] = "left off"
    if o["complete"]:
        clear_before(store)
    if o["complete"] and o["mode"] != "not on":
        left_on = (o["game"] or {}).get("open")
        if left_on:
            write_run(store, "setup", left_on)   # so that status asks for setup again (game_left)
        else:
            clear_run(store)
    elif gate.undo and not conn.wrote and not o["stopped"] and usb_pid() == PID_PAD and was_pad:
        gate.undo()                              # nothing was changed: no record of this run
    steps.close()
    o["steps"] = steps.log
    o["mode_now"] = mode_word()
    return o


def plan_work(k, others, pads, dest, phys, store, markers, size):
    """What a run must change -> ({profile: step text} of the profiles it writes, {profiles already typing as the
    run would leave them}). Already so: a plain profile without a marker (never written, unless every key is off: is_silent); a typing profile without a marker that typing_is_so and whose original or
    copy as found exists; a destination without a marker that carries its layout exactly (pad_is_so). Neither: a
    profile setup_typing only names (another program's gamepad buttons, unreadable, cut short with no copy from
    before, or one the one action cannot change). Only reads."""
    work, quiet = {}, set()
    for p in others:
        ctx = profile_ctx(k, p)
        kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
        if markers.get(ctx["fid"]) is None:
            if kind == "plain" and is_silent(k.read_file, ctx["prof"]):
                work[p] = f"Profile {p}: switching its keys on again"
                continue
            if kind == "typing" and typing_is_so(k, ctx, phys) and (
                    next_clean_backup(store, ctx)[0] is not None or found_backup(store, ctx)[0] is not None):
                quiet.add(p)
                continue
            if kind == "plain":
                quiet.add(p)
                continue
            if kind in ("foreign", "unknown"):
                continue
            if tool_refs(ctx) and next_clean_backup(store, ctx)[0] is None and not profile_whole(
                    k, ctx, size, kind != "gamepad"):
                continue                         # Damaged: setup_typing names it
        work[p] = (f"Profile {p}: putting your own settings back" if kind == "gamepad"
                   else f"Profile {p}: setting up typing")
    for p in pads:
        ctx = profile_ctx(k, p)
        kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
        name = dest[p]
        if markers.get(ctx["fid"]) is None and kind == "gamepad" and pad_is_so(
                k, ctx, load_layout(layout_file(name))):
            continue
        work[p] = f"Profile {p}: writing {TITLE[name]}"
    return work, quiet


def mode_switch(v, store):
    try:
        return set_mode(v, store)
    except (RuntimeError, OSError) as e:
        settled(PID_PAD if v else PID_NORMAL, e)     # the caller then says what the mode is (mode_word)
        return False


def found_now(k, ctx, store, size):
    """True when the profile names files of this tool and no backup of it from before exists: it is taken as
    it is now (Damaged when it is not whole)."""
    if not tool_refs(ctx) or next_clean_backup(store, ctx)[0] is not None:
        return False
    check_whole(k, ctx, size)
    return True


def setup_typing(k, p, phys, store, markers, gate, o, size):
    """One profile without a layout: put back (to its original, else plain: put_back) when it is a gamepad of this tool,
    every key of it is off, or an interrupted run other than typing left it. One that is plain then (or was, with no
    marker) types by itself in gamepad mode (PAD_ON) and is not written further. typing_one only for what earlier
    versions left: a typing setup that is interrupted or damaged. Refused -> left as it is (named)."""
    try:
        ctx = profile_ctx(k, p)
        marker = markers.get(ctx["fid"])
        kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
        if marker is not None:
            marker = settle(k, ctx, marker, store, markers, o, size)
        code = cannot_code(k, ctx) if marker is None and kind == "unknown" else None
        if code:
            raise Cannot(p, code)
        if marker is None and kind in ("unknown", "foreign"):
            o["left"].append((p, "unread" if kind == "unknown" else "foreign"))
            return
        silent = marker is None and kind == "plain" and is_silent(k.read_file, ctx["prof"])
        if marker is None and kind == "plain" and not silent:
            o["typing"].append(p)
            return
        if silent or kind == "gamepad" or (marker is not None and marker.get("command") != "typing"):
            o["details"].append(put_back(k, ctx, marker, store, gate, o, size))
            o["wrote"] = True
            markers.pop(ctx["fid"], None)
            marker = None
            ctx = profile_ctx(k, p)
            kind = profile_kind(profile_word(k, ctx["prof"]), ctx["amap_fid"])
            if kind in ("unknown", "foreign"):
                o["left"].append((p, "unread" if kind == "unknown" else "foreign"))
                return
            if kind == "plain":
                if p in o["restored"] or p in o["untyped"]:          # else o["plain"] says it
                    o["typing"].append(p)
                return
        found = marker is None and found_now(k, ctx, store, size)
        had_copy = found and found_backup(store, ctx)[0] is not None
        text, w, bad = typing_one(k, ctx, phys, store, marker, gate, found)
    except Refused as e:
        o["left"].append((p, why_refused(e)))
        o["details"].append(f"profile {p} left as it is: {e}")
        return
    o["wrote"] |= w
    if bad:
        raise _Stop(f"{text}: readback mismatch in files {bad}")
    markers.pop(ctx["fid"], None)
    if found and not had_copy:                     # its copy as found was made by this run
        o["found"].append((p, found_date(found_backup(store, ctx)[0])))
    o["typing"].append(p)
    o["details"].append(text)


def setup_pad(k, p, layout, path, store, markers, gate, o, size):
    """Profile N: already so -> nothing; one that carries a layout of this tool and changes the user made since gets the
    layout in place, with them (but for the distances of its analog keys) and its original backup kept (in_place); else back to its original when it types, holds
    another layout of this tool, has every key off or an interrupted run other than apply left it; then apply_one with the original backup
    (typing_backup makes it when none from before exists). A profile this tool changed earlier with no backup
    from before gets the layout over how it is now (found_now, found_base). Refused -> o["failed"]."""
    ctx = profile_ctx(k, p)
    marker = markers.get(ctx["fid"])
    word = profile_word(k, ctx["prof"])
    kind = profile_kind(word, ctx["amap_fid"])
    try:
        if marker is not None:
            marker = settle(k, ctx, marker, store, markers, o, size)
        if marker is None and kind == "unknown":
            raise Refused(f"profile {p}: its assignments cannot be read; nothing written")
        if marker is None and kind == "gamepad" and pad_is_so(k, ctx, layout):
            o["pads"].append(p)
            o["details"].append(f"profile {p} already carries layout {os.path.basename(path)}")
            return
        found, over, kept, akeys = False, None, False, analog_keys(layout)
        hold = {key: d for key, d in marker_hold(marker).items() if key not in akeys}    # (an earlier version held those)
        if marker is None:
            silent = kind == "plain" and is_silent(k.read_file, ctx["prof"])
            found = found_now(k, ctx, store, size)
            if kind == "gamepad":
                orig = original_files(store, ctx)
                hold = held_keys(k, ctx, orig, layout)
                if orig is not None and in_place(k, ctx, layout, orig) and since_files(k, ctx, orig) != orig:
                    over = next_clean_backup(store, ctx)
                    kept = since_files(k, ctx, orig, akeys) != orig
            mine = {f for f in chain(k, ctx["prof"], f"profile {p}") if tool_id(f)}
            back = not found and over is None and (kind in ("gamepad", "typing") or bool(mine) or silent)
        else:                                     # an interrupted apply is finished by apply_one itself
            back = marker.get("command") != "apply"
        if back:
            o["details"].append(put_back(k, ctx, marker, store, gate, o, size, aside=akeys))
            o["wrote"] = True
            o["plain"] = [(q, *rest[:2], q == p or rest[2]) for q, *rest in o["plain"]]      # it gets a layout now
            if p in o["untyped"]:
                o["untyped"].remove(p)
                o["plain"].append((p, False, False, True))
            markers.pop(ctx["fid"], None)
            marker = None
            ctx = profile_ctx(k, p)
            found = found_now(k, ctx, store, size)   # put back to a copy as found
        if found:
            light = light_touch(k, ctx)
            bdir, made, copy = take_found(k, ctx, store)
            if made:
                if can_type(copy, ctx["fid"]):
                    o["found"].append((p, found_date(bdir)))
                else:
                    o["plain"].append((p, False, light, True))
                o["details"].append(f"copy of profile {p} as found in {bdir} (made now)")
            bfiles = found_base(collect(k.read_strict, ctx["plist"], p), ctx)
        elif over is not None:
            bdir, bfiles = over
        elif marker is None:
            bdir, made, bfiles = typing_backup(k, ctx, store, set(), None)
            if made:
                o["details"].append(f"backup of profile {p} in {bdir} (made now)")
        else:                                     # the interrupted run's backup (apply_one would take the same)
            bdir, bfiles = backup_for(store, ctx, marker, k)
            if is_found(bdir):
                bfiles = found_base(bfiles, ctx)
        text, bad = apply_one(k, ctx, layout, path, store, marker, gate, bdir, bfiles, hold, silence=True)
    except Refused as e:
        o["failed"].append((p, "unread" if marker is None and kind == "unknown" else why_refused(e)))
        o["details"].append(f"profile {p} not changed: {e}")
        return
    o["wrote"] = True
    if (kept or hold) and p not in o["since"]:
        o["since"].append(p)
    if bad:
        raise _Stop(f"apply on profile {p}: readback mismatch in files {bad}")
    o["pads"].append(p)
    if ACT_SAME in text:
        o["far"].append(p)
    o["details"].append(text)


CLI_WORDS = {"again": "run the same command again", "setup_again": "Run gamepad.py setup again",
             "back": "run gamepad.py reset to put everything back",
             "details": "the details follow", "again_back": "run gamepad.py reset again",
             "back_name": "gamepad.py reset", "other": "choose another profile with --standard N --racing M",
             "choose": "choose where they go: gamepad.py setup --standard N --racing M (M may be none)",
             "racing": "gamepad.py setup --standard {std} --racing {n}"}


def type_s(ns):
    return "types" if len(ns) == 1 else "type"


def setup_sentence(o, words=CLI_WORDS):
    """The result of setup_run in plain sentences for a newcomer (words: how to repeat and undo, for the
    terminal or the panel); first, when the user's recorded choice could not be used, why (L1)."""
    stale = f"Your earlier choice of profiles is not used: {o['stale']}. " if o.get("stale") else ""
    return stale + run_sentence(o, words)


def run_sentence(o, words):
    typing = list(o["typing"])
    out = []
    if o.get("unread"):
        return (f"{listed(o['unread'])} could not be read, so nothing was changed; {words['again']}, and if that does "
                f"not help, unplug and replug the keyboard first.")
    if o.get("nofree"):
        return (f"{o['nofree'][:1].upper()}{o['nofree'][1:]}, so nothing was changed; {words['choose']}. "
                f"A profile you choose is saved first and comes back with {words['back_name']}.")
    if o.get("stuck"):
        state = {"on": "it is still on", "off": "the keyboard now reports it off"}.get(
            o.get("mode_now"), "the keyboard is not found now")
        return f"Gamepad mode did not switch off, so nothing was changed; {state}; {words['again']}."
    complete = o.get("complete", False)
    dest = o["dest"]
    if o["stopped"]:
        p, _why = o["stopped"]
        out.append(f"The setup stopped half-way while changing profile {p}; {words['again']} to finish it, or "
                   f"{words['back']}.")
    elif o["failed"]:
        for ps, code in by_trouble(o["failed"]):
            why, _, word = code.partition(":")
            reason = CANNOT.get(word, CANNOT["missing"]) if why == "cannot" else left_why(code, words["again"], len(ps))
            tail = "" if why == "unread" else f"; {words['other'] if why in ('damaged', 'cannot', 'since') else words['details']}"
            titles = " and ".join(TITLE.get(dest.get(p), "its layout") for p in ps)
            out.append(f"{listed(ps)} could not get {titles}: {reason}{tail}.")
        done = {p: n for p, n in dest.items() if p in o["pads"]}
        if done:
            out.append(f"{where(done, 'is on')[:1].upper()}{where(done, 'is on')[1:]}.")
    else:                                         # (which profiles type: mode_sentence, once)
        still = not o["wrote"] and not o.get("changed")        # no file written: the layouts were there before
        already = still and o["mode"] is None
        same = already and not (o.get("game") or {}).get("done")
        unsure = o["mode"] == "not on" and o.get("mode_now") == "on"       # on, but its value was not read back (set_mode)
        if still and o["mode"] == "on" and o.get("mode_now") == "on":      # the way back, e.g. from Web Hub
            out.append("Gamepad mode is on again. The gamepad layouts are where they were.")
        else:
            head = where(dest, "is already on" if already else "is on" if still else "is now on")
            others = f", and {listed(typing, False)} {type_s(typing)} as before" if typing and complete and not unsure else ""
            out.append(head[:1].upper() + head[1:] + others + ("; nothing was changed." if same else "."))
            if complete:
                if "racing" not in dest.values() and not o.get("choice"):
                    out.append(racing_sentence(o, words))
                out.append("Switch profiles with Fn+Q to Fn+T.")
        if complete:
            if unsure:
                out.append(f"Gamepad mode is on, but whether the other keys type in it could not be checked; "
                           f"{words['again']}.")
            elif o["mode"] == "not on" or o.get("mode_now") != "on":
                out.append(f"Gamepad mode did not switch on; {words['again']}.")
    out += game_sentence(o.get("game"), f"Switched off the {{x}} of the {GAME_MODE} on every profile, because "
                         "with {them} on the gamepad profiles respond badly; putting the keyboard back restores {them}.",
                         f"The {{x}} of the {GAME_MODE} could not be switched off, so the gamepad profiles may respond "
                         "badly while it is on", f". {words['setup_again']}.",
                         words["setup_again"][:1].lower() + words["setup_again"][1:])
    for p in sorted(o["far"]):
        out.append(f"On profile {p} ({fn_key(p)}) the analog keys may react only at the keyboard's normal distance, not at a "
                   f"light touch: this tool could not change that setting there; {words['other']}.")
    if o.get("since"):
        out.append(since_sentence(sorted(o["since"])))
    for p, date in o["found"]:
        out.append(f"This tool had changed profile {p} earlier without keeping a copy of it from before, so putting "
                   f"the keyboard back returns it only to how it was on {date}.")
    out += [plain_sentence(*x) for x in o["plain"]] + untyped_sentence(o["untyped"])
    for ps, code in by_trouble(o["left"]):
        out.append(left_sentence(ps, code, words["again"], words["back_name"]))
    if not complete:
        out.append(mode_sentence(o))
        if not (o["stopped"] or o["failed"]):
            out.append(f"{words['again'][:1].upper()}{words['again'][1:]} to finish the setup.")
    return " ".join(out)


def game_sentence(game, done, failed, tail, again):
    """[at most one text each] on what setup or reset did to Game Mode's own settings (game_set's result). failed ends
    with tail, the plain way on, or names the other program that was in the way, then again."""
    if not game:
        return []
    other = game.get("other")
    if other is not None:
        who = f"Another program ({other}) is using the keyboard." if other else \
            "Another program is using the keyboard, for example Web Hub in a browser."
        tail = f". {who} Close it, then {again}."
    return [text.format(x=own_settings(game[key]), **({"them": "them", "are": "are"} if len(game[key]) > 1 else
                                                      {"them": "it", "are": "is"})) + end
            for key, text, end in (("done", done, ""), ("failed", failed, tail)) if game[key]]


def racing_sentence(o, words):
    """Why a setup without a new choice left Racing out: the user chose none earlier (o["no_racing"]: the profiles free
    for it now), or no profile is free."""
    if o["no_racing"] is None:
        return f"Racing has no free profile; {words['choose']}."
    text = "Racing is not set up, as you chose"
    if not o["no_racing"]:
        return text + "."
    n, std = o["no_racing"][0], next(iter(o["dest"]))
    return f"{text}; profile {n} ({fn_key(n)}) is free for it: {words['racing'].format(std=std, n=n)}."


def plain_sentence(p, silent, light, pad):
    """What make_plain did to profile p (o["plain"]); pad: it carries a layout now, so what reset will do."""
    why = (f"Every key of profile {p} was switched off and no copy of it from before that is left" if silent else
           f"No copy of profile {p} from before this tool changed it is left")
    if pad:
        return f"{why}, so putting the keyboard back makes {'its keys' if silent else 'it'} type, but not as it was."
    return (why + ("; its keys are switched on again" if silent else
                   ", so it is not back as it was: this tool's gamepad buttons were taken off it and its keys type again; "
                   "your own assignments on it stay")
            + ("; its former gamepad keys still react at a light touch." if light else "."))


def untyped_sentence(ps):
    """[one sentence] on the profiles whose typing setup of an earlier version make_plain took off, or []."""
    if not ps:
        return []
    it, one = ("it", True) if len(ps) == 1 else ("them", False)
    return [f"No copy of {listed(ps, False)} from before this tool changed {it} is left, so {'it is' if one else 'they are'} "
            f"not back exactly as {'it was' if one else 'they were'}: the typing setup an earlier version of this tool gave "
            f"{it} was taken off, the keys have their own functions again, and your own assignments on {it} stay."]


def since_sentence(ps):
    """'Profile 4 keeps the changes made to it outside this tool since this tool changed it.' (M1)"""
    it = "it" if len(ps) == 1 else "them"
    return (f"{listed(ps)} {'keeps' if len(ps) == 1 else 'keep'} the changes made to {it} outside this tool since this "
            f"tool changed {it}.")


def mode_sentence(o):
    """What gamepad mode is after a run that did not finish the setup, as the keyboard reports it (M1)."""
    now = o.get("mode_now")
    if not o.get("changed"):
        return f"Nothing was changed, and gamepad mode is {'still on' if now == 'on' else 'off' if now == 'off' else 'in a state this tool cannot see (the keyboard is not found now)'}."
    if now == "off":
        kinds = o.get("kinds") or []
        typ = sorted({p for p, w in enumerate(kinds, 1) if w in ("typing", "plain") and p not in o["silent"]
                      and not any(q == p and c.startswith("cannot") for q, c in o["left"])}
                     # a keyboard that stopped answering reads as unknown now; what the run saw before still holds
                     | {*o["typing"], *(q for q, _s, _l, pad in o["plain"] if not pad)})
        if kinds and len(typ) == len(kinds):
            return "Gamepad mode is off, so every profile types."
        if typ:
            return f"Gamepad mode is off, so {listed(typ, False)} {type_s(typ)}."
        return "Gamepad mode is off."
    if now == "on":
        return "Gamepad mode is on."
    return "The keyboard is not found now, so whether gamepad mode is on cannot be seen."


def setup_ok(o):
    return o.get("complete", False) and o["mode"] != "not on" and o.get("mode_now") == "on"


def cmd_setup(choice=None, store=None, timing=False):
    o = setup_run(choice, store)
    tail = o["details"] + ([f"stopped at profile {o['stopped'][0]}: {o['stopped'][1]}"] if o["stopped"] else []) \
        + ([f"gamepad mode {o['mode']}"] if o["mode"] else [])
    line = ("OK " if setup_ok(o) else "FAIL ") + setup_sentence(o) + (" Details: " + "; ".join(tail) if tail else "")
    return line + "".join("\n  " + t for t in timing_lines(o["steps"])) if timing else line


@tells_writes
def reset_run(store=None, progress=None):
    """Every profile this tool changed (changed_by_tool) goes back to its original backup, else to its copy as found,
    and one with a layout or with every key off that has no copy that types is made to type (put_back); then each
    profile is checked for whether it types (typing_states), which the result says; files of this tool that no profile names are
    deleted; gamepad mode is switched off first (once no other program is found: WriteGate.check), so that every profile types while the profiles go back.
    Game Mode's own settings go back to what setup found (game_back; a failure there is only named).
    An interrupted run no backup can put back is settled first (settle). Where the layouts were is recorded before the
    first write of a profile (write_before): a later setup proposes the same places. progress(step, total, text) as in
    setup_run. -> dict ("steps": each step's seconds and packets)."""
    store = store or osplat.data_dir()
    o = {"restored": [], "found": [], "left": [], "details": [], "deleted": 0, "stopped": None, "mode": None,
         "steps": [], "since": [], "plain": [], "untyped": [], "states": None, "game": None}
    sent = {"k": None, "before": 0}
    steps = Steps(progress, lambda: sent["before"] + (sent["k"].sent if sent["k"] else 0), 3)
    o["steps"] = steps.log
    if usb_pid() == PID_PAD:
        with Session() as k:                     # another program is looked for before the mode is touched
            gate = WriteGate(k, store, profile_ctx(k, 1)["plist"], "reset")
            gate.check()
            gate.begin()
        steps.total = 4
        steps("Switching gamepad mode off (the keyboard reconnects)")
        o["mode"] = "off" if mode_switch(0, store) else "not off"
        if o["mode"] == "not off":               # profiles put back while the mode is on would type nothing
            o["mode_now"] = mode_word()
            o["details"].append(f"the switch of gamepad mode failed (gamepad mode now: {o['mode_now']}); no profile written")
            steps.close()
            return o
    steps("Reading the keyboard")
    with Session() as k:
        k.use_cache()                            # one run's reads; its writes and deletes update it
        sent["k"] = k
        plist = profile_ctx(k, 1)["plist"]
        gate = WriteGate(k, store, plist, "reset")
        markers = read_markers(store)
        if markers or host_left(store):
            gate()
        size = keymap_size(k, plist)
        o["unread"] = unread_profiles(k, plist)
        p = None
        todo = [] if o["unread"] else [q for q in range(1, len(plist) + 1) if changed_by_tool(k, q, store, markers)]
        steps.total = len(steps.log) + len(todo) + 1
        if any(find_backups(store, plist[q - 1]) if q in o["unread"] else changed_by_tool(k, q, store, markers)
               for q in range(1, len(plist) + 1) if o["unread"]):
            gate.begin()                         # it changes nothing, but what the user asked for is still to do
        if todo:
            write_before(k, plist, store, markers)
        try:
            for p in range(1, len(plist) + 1) if not o["unread"] else []:
                try:
                    ctx = profile_ctx(k, p)
                    marker = markers.get(ctx["fid"])
                    if marker is not None:
                        marker = settle(k, ctx, marker, store, markers, o, size)
                    if marker is None and not to_put_back(k, ctx, store):
                        continue
                    steps(f"Profile {p}: putting it back")
                    o["details"].append(put_back(k, ctx, marker, store, gate, o, size, reset=True))
                except Refused as e:
                    o["left"].append((p, why_refused(e)))
                    o["details"].append(f"profile {p} left as it is: {e}")
                    if o["left"][-1][1] == "unread":
                        gate.begin()
            p = None
            steps("Deleting files of this tool no profile uses")
            try:
                o["deleted"] = delete_orphans(k, plist, store, gate) if not o["unread"] else 0
            except Refused as e:
                o["details"].append(f"unused files of this tool not checked: {e}")
        except (Interrupted, _Stop) as e:
            o["stopped"] = (p, str(e))
        except RuntimeError as e:
            if not gate.done:
                if todo:
                    gate.begin()
                raise
            o["stopped"] = (p, str(e))
        if not o["stopped"] and not o["unread"]:
            o["game"] = game_back(k, store, gate)
            o["details"] += o["game"]["details"]
        if not o["stopped"]:                      # (stopped: the keyboard may not answer; nothing is claimed then)
            o["states"] = typing_states(k, plist, size)
        sent["before"], sent["k"] = k.sent, None
    steps.close()
    if gate.note:
        o["details"].insert(0, gate.note)
    if reset_ok(o):
        clear_dest(store)                         # the user's choice of destinations goes with the setup
    if o["game"] and o["game"]["failed"]:
        write_run(store, "reset")                 # so that status and panel still offer reset
    elif not o["stopped"] and not o["unread"] and not read_markers(store) and "unread" not in dict(o["left"]).values():
        clear_run(store)
    return o


def changed_by_tool(k, p, store, markers):
    """True when reset puts profile p back: a marker names it or to_put_back. Only reads."""
    try:
        ctx = profile_ctx(k, p)
        return ctx["fid"] in markers or to_put_back(k, ctx, store)
    except Refused:
        return True


def to_put_back(k, ctx, store):
    """True for a profile without a marker that names files of this tool or has every key off (is_silent); not for one
    that make_plain left with the user's own assignments in a map of this tool (nothing better exists). Only reads."""
    mine = {f for f in chain(k, ctx["prof"], f"profile {ctx['profile']}") if tool_id(f)}
    if mine == {ctx["amap_fid"]} and profile_word(k, ctx["prof"]) == "plain":
        return next_clean_backup(store, ctx)[0] is not None
    return bool(mine) or is_silent(k.read_file, ctx["prof"])


def typing_states(k, plist, size):
    """Per profile 1..n, with gamepad mode off: "types", "silent" (it carries a layout of this tool, or every key is off)
    or "unknown" (a file of it is missing, cut short or gives no clean answer). Only reads."""
    out = []
    for p in range(1, len(plist) + 1):
        try:
            ctx = profile_ctx(k, p)
            word = profile_word(k, ctx["prof"])
            known = word != "unknown" and k.read_file(ctx["keymap_fid"] or 0) is not None \
                and profile_whole(k, ctx, size, False)
            out.append("unknown" if not known else "silent" if profile_kind(word, ctx["amap_fid"]) == "gamepad"
                       or is_silent(k.read_file, ctx["prof"]) else "types")
        except (Refused, RuntimeError, OSError):
            out.append("unknown")
    return out


def typing_sentence(states):
    """What reset says about typing, from typing_states (None: not checked)."""
    if states is None:
        return "Gamepad mode is off; whether every profile types could not be checked."
    silent, unknown = ([p for p, s in enumerate(states, 1) if s == w] for w in ("silent", "unknown"))
    if not silent and not unknown:
        return "Gamepad mode is off, so the keyboard types normally."
    text = "Gamepad mode is off"
    if silent:
        text += (f", but {listed(silent, False)} {'does' if len(silent) == 1 else 'do'} not type normally; Fn+Q to Fn+T "
                 f"switches to another one")
    if unknown:
        text += f"; whether {listed(unknown, False)} {type_s(unknown)} could not be checked"
    return text + "."


def delete_orphans(k, plist, store, gate):
    """Delete the files of this tool that no profile names (left by another program's rewrite or an
    interrupted run). Refused when any profile's files are unknown. -> how many."""
    named = set()
    for i, fid in enumerate(plist):
        prof = k.read_file(fid)
        if prof is None:
            raise Refused(f"cannot read profile file {fid} to see which files it uses ({UNKNOWN_HINT})")
        named |= chain(k, prof, f"profile {i + 1}")
    named |= lighting_files(k, plist)
    try:
        orphans = [f for f in TOOL_IDS if f not in named and k.file_exists(f)]
    except bp.Unreadable as e:
        raise Refused(f"{e} ({UNKNOWN_HINT})")
    if orphans:
        gate()
        with HostMode(k, store, run=gate.run):
            for f in orphans:
                delete(k, f)
    return len(orphans)


def reset_sentence(o, words=CLI_WORDS):
    out = []
    r, found = o["restored"], o["found"] + o["plain"] + o["untyped"]
    if o.get("mode_now"):                         # the switch of the mode failed: no profile was written
        if o["mode_now"] == "off":                # it did after all, only its answer was lost
            return f"Gamepad mode is off now, but no profile was put back yet; {words['again_back']}."
        if o["mode_now"] == "unknown":
            return f"The keyboard is not found now, so no profile was put back. Plug it in, then {words['again_back']}."
        return ("Gamepad mode did not switch off, so no profile was put back: gamepad mode is still on and every "
                f"profile is as it was; {words['again_back']}.")
    if o.get("unread"):
        out.append(f"{listed(o['unread'])} could not be read, so no profile was put back; {words['again_back']}, and if "
                   f"that does not help, unplug and replug the keyboard first.")
    elif o["stopped"]:
        out.append(f"Putting the keyboard back stopped half-way; {words['again_back']} to finish it.")
    elif (o["left"] or found) and r:
        out.append(f"{listed(r)} {'is' if len(r) == 1 else 'are'} back as {'it was' if len(r) == 1 else 'they were'}.")
    elif (r or o["deleted"]) and not found:
        out.append("Every profile this tool changed is back as it was.")
    elif not (o["left"] or found or (o.get("game") or {}).get("done") or (o.get("game") or {}).get("failed")):
        out.append("Nothing to put back: no profile holds changes of this tool.")
    for p, date in o["found"]:
        out.append(f"Profile {p} is back as it was on {date}; this tool had changed it earlier without keeping a "
                   f"copy of it from before.")
    out += [plain_sentence(*x) for x in o["plain"]] + untyped_sentence(o["untyped"])
    if o.get("since"):
        out.append(since_sentence(o["since"]))
    out += game_sentence(o.get("game"), f"The {{x}} of the {GAME_MODE} {{are}} back as before the setup.",
                         f"The {{x}} of the {GAME_MODE} could not be put back", f"; {words['again_back']}.",
                         words["again_back"])
    left = [left_sentence(ps, code, words["again_back"]) for ps, code in by_trouble(o["left"])]
    typing = [typing_sentence(o["states"])]
    return " ".join(out + typing + left if out else left + typing)         # what was not done never without its reason


def reset_ok(o):
    return not o["stopped"] and not o["left"] and not o.get("unread") and o["mode"] != "not off"


def cmd_reset(store=None):
    o = reset_run(store)
    tail = o["details"] + ([f"deleted {o['deleted']} unused files of this tool"] if o["deleted"] else []) \
        + ([f"stopped: {o['stopped'][1]}"] if o["stopped"] else []) + ([f"gamepad mode {o['mode']}"] if o["mode"] else [])
    return ("OK " if reset_ok(o) else "FAIL ") + reset_sentence(o) + (" Details: " + "; ".join(tail) if tail else "")


# ---------------------------------------------------------------- destinations (S4 of the design notes)
LAYOUT_NAMES = ("standard", "racing")            # the two shipped layouts, in the order setup writes them
TITLE = {"standard": "Standard", "racing": "Racing"}
DEST_FILE = "destinations.json"                  # the user's own choice (setup --standard/--racing); reset deletes it
BEFORE_FILE = "layouts-before-reset.json"        # where the layouts were (write_before): no choice, a proposal; setup deletes it
# The keyboard's default actuation settings (Web Hub's default primary file 28005, and all values of profiles 3 and 4,
# which were never customized): (flag, distance in 0.1 mm) of every entry of each file; rapid trigger off.
ACT_DEFAULT = {"primary": (1, 20), "secondary": (0, 30), "primary reset": (1, 19), "secondary reset": (0, 29)}
# What makes a profile the user's own (custom_of), in words for status and the panel
CUSTOM = {"keys": "key assignments", "keyoff": "keys switched off", "actuation": "actuation",
          "unknown": "actuation file not known", "unread": "could not be read",
          "nocopy": "changed by this tool earlier, no copy from before",
          "since": "changed outside this tool since this tool changed it"}


def layout_file(name):
    return os.path.join(layouts_dir(), name + ".json")


def actuation_ids(prof):
    """{name: file id} of a profile's actuation files: primary (offset 24), secondary (26), and after the name the
    primary reset, secondary reset and rapid-trigger files (the research notes). Absent: 0."""
    f = lambda o: int.from_bytes(prof[o:o + 2], "little") if o + 2 <= len(prof) else 0
    ne = 33 + f(30) if len(prof) >= 32 else len(prof)
    return {"primary": f(24), "secondary": f(26), "primary reset": f(ne), "secondary reset": f(ne + 2),
            "rapid trigger": f(ne + 4)}


def act_default(d, want):
    """An actuation or reset file [hdr 2][count][key, flag, distance]*count: True when every entry has (flag,
    distance) want (the entry count does not matter); False when one differs; None when it is not that form."""
    try:
        bp.actuation_entries(d)
    except (ValueError, TypeError):
        return None
    return all((d[i + 1], d[i + 2]) == want for i in range(3, len(d), 3))


def act_left(d):
    """True for a primary actuation file that is the default but for the analog keys of a layout of this tool, all of
    them at its distance: what make_plain leaves on a profile without a copy from before (custom_of asks only for a
    profile that had a layout: layout_was)."""
    try:
        pos = bp.actuation_entries(d)
    except (ValueError, TypeError):
        return False
    near = {key for key, i in pos.items() if d[i] == ANALOG_DISTANCE}
    sets = [set(analog_keys(t.items())) & set(pos) for name in LAYOUT_NAMES for t in versions(name)]
    return near <= known_analog() and any(near >= s for s in sets) \
        and act_default(bp.actuation_file(d, sorted(near), ACT_DEFAULT["primary"][1])[0], ACT_DEFAULT["primary"])


def rt_default(d):
    """A rapid-trigger file [hdr 2][count][key, flag, 3 bytes]*count: True when every flag is 0 (off; values behind
    a flag 0 do not count); None when it is not that form."""
    if d is None or len(d) < 3 or (len(d) - 3) % 5 or d[2] != (len(d) - 3) // 5:
        return None
    return all(d[i + 1] == 0 for i in range(3, len(d), 5))


def layout_was(store, ctx):
    """True when the profile's copy as found carries a layout of this tool: only then can its actuation be what this tool
    left there (act_left)."""
    files = found_backup(store, ctx)[1]
    return files is not None and bp.field(files[ctx["fid"]], bp.AMAP_OFS) in bp.OWN


def custom_of(files, pfid, left=False):
    """The user's own key settings in a profile as it was before this tool changed it ({fid: bytes}: a backup's files
    or the keyboard's): [] when none, else CUSTOM codes. K1 any assignment; K2 a key whose normal function is off
    (bit 0 of its key-mapping byte; other bits are rewritten by Web Hub on any save, so they do not count); K3 an
    actuation, reset or rapid-trigger setting that is not the default (ACT_DEFAULT). Lighting never counts. A file
    that is missing or not understood is not known to be default ("unknown"): never overwritten by error.
    left: this tool had a layout on it without a copy from before (layout_was): the distances that leaves do not count."""
    prof = files.get(pfid)
    if prof is None or len(prof) < 32:
        return ["unread"]
    out = []
    amap = bp.field(prof, bp.AMAP_OFS)
    if amap:
        try:
            if bp.parse_assignment_map(files[amap]):
                out.append("keys")
        except (KeyError, TypeError, ValueError):
            out.append("keys")                 # a map that cannot be read is not known to be empty
    km = files.get(bp.field(prof, bp.KEYMAP_OFS))
    if km is None:
        out.append("unread")
    elif any(b and not b & 1 for b in km[2:]):
        out.append("keyoff")
    act = []
    for name, fid in actuation_ids(prof).items():
        d = files.get(fid) if fid else None
        ok = rt_default(d) if name == "rapid trigger" else act_default(d, ACT_DEFAULT[name])
        act.append(True if ok is False and name == "primary" and left and act_left(d) else ok)
    if None in act:
        out.append("unknown")
    elif not all(act):
        out.append("actuation")
    return out


def present_files(k, ctx):
    """The files of a profile custom_of judges, as the keyboard has them now -> {fid: bytes}; Refused when one gives
    no clean answer (a file the keyboard says does not exist is left out)."""
    prof = ctx["prof"]
    out = {ctx["fid"]: prof}
    ids = [bp.field(prof, bp.AMAP_OFS), bp.field(prof, bp.KEYMAP_OFS), *actuation_ids(prof).values()]
    for fid in ids:
        if fid and fid not in out:
            d = read_or_refuse(k, fid, f"profile {ctx['profile']}")
            if d is not None:
                out[fid] = d
    return out


def ref_fields(prof):
    """Every file-id field of a profile file in order, zeros included (the places bp.profile_refs reads), but the
    lighting list's: this tool does not touch it, so it may change at any time."""
    offs = list(bp.PROFILE_FIELDS)
    if len(prof) >= 32:
        ne = 33 + int.from_bytes(prof[30:32], "little")
        offs += [ne + 2 * i for i in range(4)]
    return [bp.field(prof, o) for o in offs if o != bp.LIGHTING_OFS]


def is_analog(remap):
    """True for a gamepad remap file (bp.remap_file) whose control is analog (ANALOG)."""
    t = bp.remap_target(remap)
    return t is not None and t[0] == bp.R_GAMEPAD and t[1] in ANALOG


def since_files(k, ctx, files, aside=None):
    """A profile this tool changed, as putting it back should leave it: its original (files: the backup from before
    this tool changed it) with every change made outside this tool since (M1 of an earlier review)
    -> {fid: bytes}, what put_back writes and original_custom judges; None when the two cannot be told apart safely
    (put_back then leaves the profile as it is). Only reads; Refused when a read gives no clean answer.
    Taken from the original, because this tool changes exactly these (apply_one, typing_one): the profile file's
    cookie and map pointer (bytes 2-7); the assignments of a key that carries a layout action (bp.OWN) of this tool and
    none of the user's now (a layout drops the user's action on its keys); bit 0 / bit 1 of the key-mapping byte of a
    key with this tool's flag-0 / Fn action, and, on a profile with a layout, bit 0 of every key without an assignment
    (setup switches those off: loose_keys; one the user switched off since reads the same and counts as the tool's, so
    that no key stays dead after reset); the primary actuation distance of a key with an analog layout action
    that is at ANALOG_DISTANCE: it gets the one distance every other key has now, when the user gave them that one since
    (no other key had it in the original), else the original's. At another distance it stays; with aside (keys that a
    layout makes or will make analog; () for those of the present one) it counts as this tool's at any: setup writes it
    anyway, so it is no change to keep. A profile with every key off and no assignment (is_silent: other software took this
    tool's assignments away) counts as one with a layout on every key. Everything else as the keyboard has it now. None when: a file-id field of the profile
    file differs (the files would no longer match), the key-mapping file changed length, the primary actuation file cannot be read as one, or
    assignments must be kept and the original has no assignment map of the user's to hold them."""
    pfid, prof, who = ctx["fid"], ctx["prof"], f"profile {ctx['profile']}"
    bprof = files.get(pfid)
    if bprof is None or len(prof) < 8 or len(bprof) < 8:
        return None
    out = dict(files)
    out[pfid] = mprof = bprof[:8] + prof[8:]
    if ref_fields(mprof) != ref_fields(bprof):
        return None
    amf = bp.field(bprof, bp.AMAP_OFS)
    if amf and (tool_id(amf) or amf not in files):
        return None
    try:
        before_entries = bp.parse_assignment_map(files[amf]) if amf else []
        raw = read_or_refuse(k, ctx["amap_fid"], who) if ctx["amap_fid"] else b""
        now = bp.parse_assignment_map(raw) if raw else []
    except (ValueError, TypeError):
        return None
    if ctx["amap_fid"] and raw is None:
        return None
    ours, layout, analog, theirs, before = {}, set(), set(), {}, {}
    silent = is_silent(k.read_file, prof)
    if silent:
        layout, analog = {key for key, _a in before_entries}, known_analog()
    for key, acts in now:
        for a in acts:
            if tool_id(a[1]):
                ours.setdefault(key, set()).add(a[0])
                if a[1] in bp.OWN:
                    layout.add(key)
                    if a[0] == 0 and is_analog(k.read_file(a[1])):
                        analog.add(key)
            else:
                theirs.setdefault(key, []).append(a)
    for key, acts in before_entries:
        before.setdefault(key, []).extend(acts)
    merged = []
    for key in dict.fromkeys([key for key, _a in before_entries] + [key for key, _a in now]):
        acts = theirs.get(key) or (before.get(key, []) if key in layout else [])
        if acts:
            merged.append((key, acts))
    if merged != [(key, acts) for key, acts in before.items() if acts]:
        if not amf or amf not in bp.PROFILE_REGION:
            return None
        out[amf] = bp.assignment_map([], merged)
    kfid = bp.field(bprof, bp.KEYMAP_OFS)
    kb = files.get(kfid)
    km = read_or_refuse(k, kfid, who) if kfid else None
    if kb is None or km is None or len(km) != len(kb):
        return None
    m = bytearray(km)
    for key, flags in ours.items():
        mask = (1 if 0 in flags else 0) | (2 if FLAG_FN in flags else 0)
        if 2 + key < len(m):
            m[2 + key] = (m[2 + key] & ~mask) | (kb[2 + key] & mask)
    if layout or silent:
        for key in loose_keys(km, now):
            m[2 + key] |= kb[2 + key] & 1
    out[kfid] = bytes(m)
    afid = bp.field(bprof, bp.ACTUATION_OFS)
    if afid and afid in files and afid not in lighting_files(k, ctx["plist"]):
        a, ab = read_or_refuse(k, afid, who), files[afid]
        if a is None:
            return None
        anyway = set() if aside is None else set(aside) or set(analog)       # at any distance
        analog |= anyway
        if a != ab and analog:
            try:
                pa, pb = bp.actuation_entries(a), bp.actuation_entries(ab)
            except ValueError:
                return None
            m = bytearray(a)                     # Web Hub writes it with fewer keys than the keyboard's own default
            now = {a[i] for key, i in pa.items() if key not in analog}
            one = now.pop() if len(now) == 1 else None
            if one in {ab[i] for key, i in pb.items() if key not in analog}:
                one = None
            for key in analog & set(pa):
                if (one is not None or key in pb) and (key in anyway or m[pa[key]] == ANALOG_DISTANCE):
                    m[pa[key]] = ab[pb[key]] if one is None else one
            a = bytes(m)
        out[afid] = a
    for name, fid in actuation_ids(mprof).items():   # never written by this tool: as they are now
        if name != "primary" and fid and fid not in (pfid, kfid, amf):
            d = read_or_refuse(k, fid, who)
            if d is None:
                out.pop(fid, None)
            else:
                out[fid] = d
    return out


def original_custom(k, ctx, store, marker):
    """custom_of the profile's original: when this tool changed it (it names files of this tool, or an interrupted
    run's marker), the backup reset writes back (original_backup: the interrupted run's, else the newest complete
    clean one) with the changes made outside this tool since (since_files, no distance of an analog key of its layout;
    ["since"] when they cannot be told apart);
    else the keyboard's files. ["nocopy"] when this tool changed it and no backup from before exists or the only one
    is a copy as found; ["unread"] when a read gives no clean answer. A profile with every key off (is_silent) is judged
    by its backup too, when it has one."""
    try:
        if marker is not None or tool_refs(ctx) or (is_silent(k.read_file, ctx["prof"])
                                                     and next_clean_backup(store, ctx)[0] is not None):
            try:
                d = original_backup(store, ctx, marker, k)
            except Refused:
                d = None
            if d is None or is_found(d):
                return ["nocopy"]
            files = read_backup(d, ctx["profile"])[1]
            if marker is None:
                files = since_files(k, ctx, files, ())
                if files is None:
                    return ["since"]
            return custom_of(files, ctx["fid"], layout_was(store, ctx))
        return custom_of(present_files(k, ctx), ctx["fid"], layout_was(store, ctx))
    except Refused:
        return ["unread"]


def layout_targets(name):
    """{key index: (remap type, code)} of a shipped layout."""
    return dict(load_layout(layout_file(name)))


# The layouts of earlier versions, so that a profile that carries one stays that layout's profile (M1 of
# an earlier review). A change of layouts/*.json adds the version it replaces here.
LAYOUT_V1 = dict(w="ls_up", a="ls_left", s="ls_down", d="ls_right", i="rs_up", j="rs_left", k="rs_down", l="rs_right",
                 lshift="lt", semicolon="rt", space="a", enter="a", backspace="b", r="y", f="x", c="b", q="lb", e="rb",
                 lctrl="ls_click", m="rs_click", tab="back", esc="start", lwin="guide", rshift="dpad_up",
                 ralt="dpad_left", menu="dpad_down", rctrl="dpad_right")
RACING_0_2_0 = {"w": "rt", "s": "lt", "a": "ls_left", "d": "ls_right", "space": "a", "enter": "a", "backspace": "b",
                "f": "x", "r": "y", "q": "lb", "e": "rb", "tab": "back", "esc": "start", "i": "rs_up", "k": "rs_down",
                "j": "rs_left", "l": "rs_right", "1": "dpad_up", "2": "dpad_down", "3": "dpad_left", "4": "dpad_right",
                "c": "ls_click", "v": "rs_click"}
LAYOUT_V2 = {**{key: c for key, c in LAYOUT_V1.items() if key not in ("lshift", "e", "lctrl")},     # left Alt unbound
             "capslock": "lt", "o": "rb", "x": "ls_click"}
EARLIER = {"standard": (LAYOUT_V2, LAYOUT_V1),
           "racing": ({**LAYOUT_V2, "w": "rt", "s": "lt"}, {**LAYOUT_V1, "w": "rt", "s": "lt"}, RACING_0_2_0)}


def versions(name):
    """layout_targets of every version of a shipped layout, the present one first."""
    return [layout_targets(name)] + [{KEYS[key]: (bp.R_GAMEPAD, CONTROLS[c]) for key, c in old.items()}
                                     for old in EARLIER[name]]


def known_analog():
    """The keys that any version of a shipped layout makes analog."""
    return {key for name in LAYOUT_NAMES for t in versions(name) for key in analog_keys(t.items())}


def layout_kin(k, ctx, known):
    """The names of the layouts whose profile this is, of any version (known: {name: versions}), also when the user took
    some of its keys for something else since: every key that this tool's files give a target is one of the
    layout's, and most of the layout's are there. Two names when what tells them apart is gone; [] when none. Only
    reads."""
    sent = sent_keys(k, ctx)
    if not sent:
        return []
    gone = {}
    for name, all_ in known.items():
        fits = [len(t) - len(sent) for t in all_ if sent.items() <= t.items() and 2 * len(sent) > len(t)]
        if fits:
            gone[name] = min(fits)
    return [n for n in LAYOUT_NAMES if n in gone and gone[n] == min(gone.values())]


def layout_names(k, ctx, marker, known):
    """The names of the layouts whose profile this is: the one an interrupted apply was writing (marker), else the one it
    carries exactly, else layout_kin's (known as there). Only reads."""
    if marker_layout(marker):
        return [marker_layout(marker)]
    name = layout_on(k, ctx, {n: v[0] for n, v in known.items()})
    return [name] if name else layout_kin(k, ctx, known)


def layout_key_taken(k, ctx, names):
    """True when a key of these layouts has an assignment of the user's now, which writing the layout would replace; also
    when the map cannot be read. Only reads."""
    keys = {key for n in names for key in layout_targets(n)}
    try:
        entries = bp.parse_assignment_map(k.read_file(ctx["amap_fid"]))
    except (TypeError, ValueError):
        return True
    return any(key in keys and not tool_id(a[1]) for key, acts in entries for a in acts)


def layout_on(k, ctx, wanted):
    """The name of the shipped layout (wanted: {name: {key: target}}) whose keys this profile's map sends through
    files of this tool exactly (the gamepad part of its map), else None. Only reads."""
    sent = sent_keys(k, ctx)
    return next((n for n, t in wanted.items() if t == sent), None)


def sent_keys(k, ctx):
    """{key: target} of the keys a profile's map sends through layout files of this tool (bp.OWN); None when it carries
    no layout of this tool or it cannot be read as one. Only reads."""
    fid = ctx["amap_fid"]
    if fid not in bp.OWN:
        return None
    try:
        amap = k.read_strict(fid)
        entries = bp.parse_assignment_map(amap) if amap else []
    except (bp.Unreadable, ValueError):
        return None
    sent = {}
    for key, acts in entries:
        for flag, f, _o, _d in acts:
            if f in bp.OWN:
                t = bp.remap_target(k.read_file(f))
                if flag != 0 or t is None:
                    return None
                sent[key] = t
    return sent


def read_dest(store):
    """The user's own choice (setup --standard N --racing M|none) as recorded -> ({"standard": N, "racing": M or None}
    or None, why it cannot be used or None). (None, None): there is none."""
    try:
        with open(os.path.join(store, DEST_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        return None, "it could not be read"
    num = lambda v: isinstance(v, int) and not isinstance(v, bool)
    if not isinstance(d, dict) or set(d) != {"standard", "racing"} or not num(d["standard"]) \
            or not (d["racing"] is None or num(d["racing"])):
        return None, "it could not be read"
    return {"standard": d["standard"], "racing": d["racing"]}, None


def dest_problem(k, plist, chosen):
    """Why a recorded choice cannot be used now (L1 of an earlier review: checked on every use, by the
    rules a new choice meets, check_choice), or None. Only reads."""
    std, rac = chosen["standard"], chosen["racing"]
    for v in (std, rac):
        if v is not None and not 1 <= v <= len(plist):
            return f"profile {v} is not on this keyboard"
    if std == rac:
        return f"it names profile {std} for both layouts"
    for v in (std, rac):
        if v is not None:
            try:
                code = cannot_code(k, profile_ctx(k, v))
            except Refused:
                return f"profile {v} could not be read"
            if code:
                return f"profile {v} {CANNOT[code][3:]}"
    return None


def proposal(k, plist, store, markers=None):
    """Where the two layouts go, from reads only -> {"standard": N or None, "racing": M or None, "source": "choice"
    (the user's, destinations.json) | "proposal", "free": [profiles of 2..n without the user's own key settings],
    "custom": {profile: [CUSTOM codes]} for every profile, "on": {profile: layout name it carries now}, "now": the same
    and the profiles with an earlier or changed version of one}.
    The proposal: a profile of 2..n that carries Standard (Racing) of this tool, of any version (layout_kin), keeps it
    when its original (the backup from before this tool changed it) has no own key settings but distances (MERGED), also when the user changed it in other
    software since (B4 of an earlier review: that change is kept, the layout stays), and so does one
    on which writing it was interrupted, or that has no copy from before, unless an assignment of the user's is on a key
    of the layout now (layout_key_taken); otherwise the profile a reset took it from (read_before; not 1), when its own
    key settings are none but distances; otherwise Standard goes on the first free profile of 2..n, Racing on the next
    (a profile with own key settings is never chosen as a new destination). When only Racing has a profile, neither is
    proposed: it is not replaced by Standard, whose place the user chooses ("stays": Racing's profile then, else None).
    Profile 1 is never proposed (the keyboard starts on it; new users type there). "stale": why a recorded choice is
    not used (dest_problem), or None. "since": the destinations that carry their layout and keep changes made outside
    this tool since."""
    markers = read_markers(store) if markers is None else markers
    wanted = {n: layout_targets(n) for n in LAYOUT_NAMES}
    known = {n: versions(n) for n in LAYOUT_NAMES}
    custom, on, now, later, held, kin = {}, {}, {}, set(), set(), {}
    for p in range(1, len(plist) + 1):
        try:
            ctx = profile_ctx(k, p)
        except Refused:
            custom[p] = ["unread"]
            continue
        custom[p] = original_custom(k, ctx, store, markers.get(ctx["fid"]))
        marker = markers.get(ctx["fid"])
        name = layout_on(k, ctx, wanted)
        if name:
            on[p] = name
        names = layout_names(k, ctx, marker, known)
        if name or (marker is None and len(names) == 1):
            now[p] = name or names[0]
        if names and marker is None:
            if held_keys(k, ctx, original_files(store, ctx), layout_targets(names[0]).items()):
                held.add(p)
            first = first_custom(k, ctx, store)
            if custom[p] and set(custom[p]) <= LATER and first is not None and set(first) <= MERGED:
                later.add(p)
                if set(custom[p]) - set(first):
                    held.add(p)
        # without a copy from before (the data folder is gone, another computer) the keyboard itself tells
        alone = marker is None and custom[p] == ["nocopy"] and not layout_key_taken(k, ctx, names)
        if names and (marker_layout(marker) or not custom[p] or p in later or alone):
            kin[p] = names
    free = [p for p in range(2, len(plist) + 1) if not custom[p]]
    chosen, stale = read_dest(store)
    stale = stale or (dest_problem(k, plist, chosen) if chosen else None)
    out = {"standard": None, "racing": None, "source": "proposal", "free": free, "custom": custom, "on": on, "now": now,
           "stale": stale, "stays": None}
    if chosen and not stale:
        out.update(source="choice", **chosen)
    else:
        # kept where it is: the present layout before an earlier or changed one, that before one that could be either
        for fits in (lambda p, n: on.get(p) == n, lambda p, n: kin[p] == [n], lambda p, n: n in kin[p]):
            for name in LAYOUT_NAMES:
                if out[name] is None:
                    out[name] = next((p for p in range(2, len(plist) + 1) if p in kin and fits(p, name)
                                      and p not in (out["standard"], out["racing"])), None)
        for name, p in read_before(store).items():     # a reset took them off (cut off: some of them) and no setup since
            if out[name] is None and 2 <= p <= len(plist) and p not in kin and set(custom[p]) <= MERGED \
                    and p not in (out["standard"], out["racing"]):
                out[name] = p
        for name in LAYOUT_NAMES:
            if out[name] is None:
                out[name] = next((p for p in free if p not in (out["standard"], out["racing"])
                                  and p not in kin), None)
        if out["standard"] is None:
            if out["racing"] in kin:
                out["stays"] = out["racing"]
            else:                                    # (only recorded, not on it: Standard goes first)
                out["standard"] = next((p for p in free if p not in kin), None)
            out["racing"] = None
    out["since"] = sorted(p for p in held if on.get(p) == dest_of(out).get(p))
    return out


# What custom_of may find on a profile that carries a layout of this tool because of the user's later change (a key
# assignment, a key switched off, an actuation) or a change since_files cannot tell apart ("since"); not: a file not
# read or not understood, no copy from before.
LATER = {"keys", "keyoff", "actuation", "since"}


# What it may find on a profile's original without another profile being proposed for a layout: setup writes only the
# distances of the layout's analog keys and leaves the others as the user has them; reset brings all back.
MERGED = {"actuation"}


def first_custom(k, ctx, store):
    """custom_of the original of a profile this tool changed (its newest complete clean backup, original_backup); None
    when there is none or it cannot be read."""
    try:
        d = original_backup(store, ctx, None, k)
        return None if d is None or is_found(d) else custom_of(
            read_backup(d, ctx["profile"])[1], ctx["fid"], layout_was(store, ctx))
    except (Refused, OSError, ValueError):
        return None


def dest_of(pr):
    """A proposal -> {profile: layout name} where the layouts go."""
    return {pr[n]: n for n in LAYOUT_NAMES if pr.get(n)}


def proposal_text(pr):
    """'standard=3 racing=4; own key settings: 2 (key assignments), 5 (actuation file not known); 1 never proposed'"""
    where = " ".join(f"{n}={pr[n] if pr[n] else 'none'}" for n in LAYOUT_NAMES)
    own = [f"{p} ({', '.join(CUSTOM[c] for c in cs)})" for p, cs in sorted(pr["custom"].items()) if cs and p != 1
           and not (cs == ["nocopy"] and p in pr["on"])]      # a layout of this tool is none of the user's settings
    src = " (your choice)" if pr["source"] == "choice" else \
        f" (your earlier choice is not used: {pr['stale']})" if pr.get("stale") else ""
    return (f"{where}{src}; own key settings: {', '.join(own) if own else 'none'}; 1 never proposed")


# ---------------------------------------------------------------- CLI
def build_parser():
    ap = argparse.ArgumentParser(prog="gamepad.py",
                                 description="Analog gamepad mode for the Corsair Clipper Pro Mini 60 HE. "
                                 "One command does everything: gamepad.py setup puts the Standard and the Racing "
                                 "gamepad layout on the first two profiles that carry none of your own key settings "
                                 "(status shows them; --standard N --racing M chooses), makes every other profile "
                                 "type as before, and switches gamepad mode on; "
                                 "the backups it needs are made by themselves. gamepad.py reset puts the keyboard "
                                 "back as it was. Switch profiles on the keyboard with Fn+Q to Fn+T.",
                                 epilog="The other commands are the separate steps that setup and reset run, for "
                                 "the terminal: in gamepad mode the keys without a gamepad function keep typing on "
                                 "every profile; on the two layout profiles they do nothing. 'webhub' switches the "
                                 "mode off for Corsair's Web Hub, and setup switches it on again. By hand: "
                                 "gamepad.py backup --profile N, apply LAYOUT --profile N, then: gamepad.py on. "
                                 "Each command explains itself: gamepad.py <command> --help")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    prof = argparse.ArgumentParser(add_help=False)
    prof.add_argument("--profile", type=int, choices=range(1, 6), metavar="N",
                      help="profile 1-5 (default: the active one)")
    su = sub.add_parser("setup", help="the two gamepad layouts on two profiles, the others type (the one command)",
                        description="Put the Standard and the Racing gamepad layout on two profiles and make every "
                        "other profile type as before, then switch gamepad mode on. Without options the layouts go "
                        "where they were before the last reset, else on the first two profiles of 2 to 5 that carry "
                        "none of your own key settings (status shows this proposal); --standard N --racing M chooses instead (M may be none) and is kept until "
                        "reset. Your own assignments on those profiles are merged; analog keys always get "
                        f"{ANALOG_DISTANCE / 10} mm, whatever other software set, the other keys keep yours. A profile "
                        "that was a gamepad before goes back to how it was, then types. The backups it needs are "
                        "made by itself. Every key of those two profiles that has no assignment is "
                        "switched off (reset switches it on again); its Fn combination is not changed. Run it again at any time: when all is so it changes nothing, after an "
                        "interruption it finishes. A profile it cannot change safely is left as it is and named. "
                        "Also switches off the press-depth (actuation) and Rapid Trigger settings of the "
                        "keyboard's own Game Mode (Fn+G), on every profile, because with them on the gamepad "
                        "profiles respond badly. "
                        "Switch profiles with Fn+Q to Fn+T. Undo: gamepad.py reset")
    su.add_argument("--standard", type=int, choices=range(1, 6), metavar="N",
                    help="the profile that gets the Standard layout, 1-5 (with --racing)")
    su.add_argument("--racing", choices=[str(i) for i in range(1, 6)] + ["none"], metavar="M",
                    help="the profile that gets the Racing layout, 1-5, or none (with --standard)")
    su.add_argument("--timing", action="store_true",
                    help="after the result, one line per step: its seconds and packets sent to the keyboard")
    sub.add_parser("reset", help="put the keyboard back as it was (undoes setup)",
                   description="Put every profile this tool changed back as it was before (from the backups "
                   "setup made), delete this tool's files on the keyboard, put the settings of the keyboard's own Game "
                   "Mode (Fn+G) back as setup found them, and switch gamepad mode off. "
                   "A gamepad profile without a backup is made to type again instead, and named. "
                   "Safe to run again. The backups stay in the tool's data folder.")
    sub.add_parser("status", parents=[prof], help="mode, profile and layout",
                   description="Show the mode, the active profile, the layout of a profile, and one word per "
                   "profile: gamepad (a layout from apply), typing (made by 'typing') or plain. Warns when "
                   "gamepad mode is on without the setting that keeps plain profiles typing. "
                   "Only reads; nothing on the keyboard changes.")
    sub.add_parser("on", help="step: gamepad mode on (the keyboard re-enumerates as 1b1c:2b53)",
                   description="Switch the keyboard to gamepad mode. It reconnects as a game controller "
                   "(1b1c:2b53), which takes a few seconds. Profiles without a gamepad layout keep typing. "
                   "If the keyboard does not keep the setting for that, the mode is switched off again and this "
                   "fails. Undo: gamepad.py off")
    sub.add_parser("off", help="step: gamepad mode off (normal keyboard)",
                   description="Switch the keyboard back to normal mode, so that typing works again. "
                   "It reconnects as a keyboard (1b1c:2b31), which takes a few seconds.")
    sub.add_parser("webhub", help="gamepad mode off, to use Corsair Web Hub (back: gamepad.py setup)",
                   description="Corsair's Web Hub does not list the keyboard while gamepad mode is on. This switches the "
                   "mode off, so that Web Hub finds it. When you are done, close Web Hub and run gamepad.py setup: it "
                   "switches gamepad mode on again and repairs what Web Hub reset.")
    t = sub.add_parser("toggle", help="step: switch between the two modes",
                       description="Switch to the other mode: see 'on --help' and 'off --help'.")
    t.add_argument("--notify", action="store_true", help="show a desktop notification")
    sub.add_parser("keys", help="list key and control names",
                   description="List the key names, gamepad control names, keyboard targets (key:<name>) and "
                   "keyboard shortcuts (keys:<modifier>+<key>) a layout file may use. "
                   "Does not touch the keyboard.")
    b = sub.add_parser("backup", parents=[prof], help="step: save a profile's files",
                       description="Save a profile's files from the keyboard into a folder (default: a new "
                       "backup folder in the tool's data folder). Nothing on the keyboard changes. "
                       "'apply' needs a backup of the profile first.")
    b.add_argument("dir", nargs="?")
    a = sub.add_parser("apply", help="step: merge a layout into a profile",
                       description="Merge a layout file (default: layouts/racing.json) into a profile on the "
                       "keyboard: the keys the layout names become gamepad controls, keyboard keys or shortcuts, the profile's other keys "
                       "stay as they are. Keys mapped to an analog control (triggers, stick directions) get the "
                       "shortest actuation point, 0.2 mm, in the profile's actuation file, because the analog "
                       "value starts at that point. Refused unless a backup of that profile exists "
                       "(gamepad.py backup --profile N). Undo: gamepad.py restore --profile N (also puts the "
                       "actuation file back)")
    a.add_argument("layout", nargs="?", default=DEFAULT_LAYOUT)
    a.add_argument("--profile", type=int, choices=range(1, 6), metavar="N", required=True,
                   help="profile 1-5 (required)")
    ty = sub.add_parser("typing", help="step: make profiles type while gamepad mode is on",
                        description="Not needed for setup: in gamepad mode a profile without a gamepad "
                        "layout types by itself. This older step gives every key of a profile an "
                        "assignment that sends the key itself, so the profile also types with the setting "
                        "earlier versions used for gamepad mode. The keyboard's own Fn keys that send a key "
                        "are set again: Fn+1 .. Fn+= send F1-F12, Fn+Backspace Delete, Fn+Esc `, Fn+I Insert, "
                        "Fn+O Scroll Lock, Fn+P Print Screen, Fn+[ Home, Fn+] End, Fn+\\ (ISO: Fn+#) Page Up, "
                        "Fn+Enter Page Down, Fn+Right Alt/Menu/Right Shift/Right Ctrl the arrows left/down/up/right. "
                        "Media, lighting and other Fn functions are not assigned. "
                        "Your own assignments on that profile stay and win, for each key's plain and Fn action apart. Without --profile: every profile "
                        "without a gamepad layout. A profile with a layout from 'apply' is refused. A backup of "
                        "each profile is made first when there is none from before. "
                        "Undo: gamepad.py restore --profile N")
    ty.add_argument("--profile", type=int, choices=range(1, 6), metavar="N",
                    help="profile 1-5 (default: every profile without a gamepad layout)")
    r = sub.add_parser("restore", parents=[prof], help="step: write a backup back",
                       description="Write a backup of a profile back to the keyboard, replacing the profile's "
                       "current layout or typing assignments. Default: the newest backup of that profile from "
                       "before this tool changed it (else the oldest); give a backup folder to choose another. "
                       "Its lighting, name and other settings this tool does not make stay as they are now.")
    r.add_argument("dir", nargs="?")
    ci = sub.add_parser("clear-interrupted", help="step: forget an interrupted run nothing can undo",
                        description="When a run of apply, typing or restore on a profile was interrupted and "
                        "the backup it used is gone, with no other backup of that profile from before this "
                        "tool changed it, nothing can put the profile back as it was: the other commands "
                        "refuse it and say so. This deletes the tool's record of that run, so the profile "
                        "stays as it is now and 'backup' works for it again. Refused while a backup can still "
                        "put it back (use restore then). Only reads the keyboard; nothing on it changes.")
    ci.add_argument("--profile", type=int, choices=range(1, 6), metavar="N", required=True,
                    help="profile 1-5 (required)")
    sub.add_parser("install-shortcuts", help="desktop entry that runs toggle",
                   description="Add a desktop menu entry that switches gamepad mode on or off. "
                   "Nothing on the keyboard changes. Undo: gamepad.py uninstall-shortcuts")
    sub.add_parser("uninstall-shortcuts", help="remove the desktop entries",
                   description="Remove the desktop menu entries that install-shortcuts added. "
                   "Nothing on the keyboard changes.")
    return ap


def run(a):
    c = a.cmd
    if c == "setup":
        if (a.standard is None) != (a.racing is None):
            raise Refused("give --standard N and --racing M (M may be none) together, or neither")
        choice = None if a.standard is None else {
            "standard": a.standard, "racing": None if a.racing == "none" else int(a.racing)}
        return cmd_setup(choice, None, a.timing)
    if c == "reset":
        return cmd_reset()
    if c == "status":
        return cmd_status(a.profile)
    if c in ("on", "off"):
        return cmd_switch(c == "on")
    if c == "webhub":
        return cmd_switch(False, True)
    if c == "toggle":
        return cmd_toggle(a.notify)
    if c == "keys":
        return cmd_keys()
    if c == "backup":
        return cmd_backup(a.dir, a.profile)
    if c == "apply":
        return cmd_apply(a.layout, a.profile)
    if c == "restore":
        return cmd_restore(a.dir, a.profile)
    if c == "typing":
        return cmd_typing(a.profile)
    if c == "clear-interrupted":
        return cmd_clear_interrupted(a.profile)
    if c == "install-shortcuts":
        return cmd_install_shortcuts()
    return cmd_uninstall_shortcuts()


def main(argv):
    try:
        a = build_parser().parse_args(argv[1:])
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    try:
        msg = run(a)
    except (Refused, Busy, NoAnswer, NoAccess, NotFound, Interrupted, bp.Unreadable, osplat.Unsupported) as e:
        msg = with_writes(f"FAIL {e}", e)
    except Exception as e:
        msg = with_writes(f"FAIL {type(e).__name__}: {e}", e)
    print("gamepad:", msg)
    return 0 if msg.startswith("OK") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
