"""Clipper Gamepad: Decky backend for the analog gamepad mode of the Corsair Clipper Pro Mini 60 HE.

A thin wrapper around tools/gamepad.py (copied into py_modules/ by build.sh): every packet still goes
through tools/bragi_proto.py's whitelist. Each method returns a dict with "ok" and a readable
"message"; no exception reaches the panel. Device work runs in a worker thread, one job at a time."""
import asyncio
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(HERE, "py_modules"), os.path.join(os.path.dirname(HERE), "tools")):
    if os.path.isfile(os.path.join(_p, "gamepad.py")) and _p not in sys.path:
        sys.path.insert(0, _p)          # py_modules in the zip; the repo's tools/ in a checkout

import decky                            # noqa: E402  (provided by Decky Loader)
import gamepad                          # noqa: E402

PROFILES = range(1, 6)
PROFILE_KEYS = "QWERT"                  # Fn+Q..Fn+T select profiles 1-5 on the keyboard

# Panel texts. tools/gamepad.py speaks to a terminal user (file ids, paths, CLI hints); the panel
# speaks to a Steam Deck user, so every message the panel shows is written here (or in decky/src).
MSG_ABSENT = "Keyboard not found. Plug it in."
MSG_IO = "Could not talk to the keyboard. Replug it."
# The keyboard is there, but this user may not open it: what to do depends on where this backend runs (desktop/bridge.py).
MSG_ACCESS = getattr(decky, "ACCESS_HELP", MSG_IO)
LOG = getattr(decky, "LOG_NAME", "the Decky log")        # where the details are, in a text
MSG_NO_ANSWER = "The keyboard does not answer. Replug it, then try again."
MSG_SESSION = "Another program is using the keyboard, for example Web Hub in a browser. Close it."
MSG_OTHER = ("Another program ({}) is using the keyboard. Close it when you are done with it: until then Clipper Gamepad "
             "leaves the keyboard alone.")
MSG_GONE = "The keyboard did not come back after the switch of Gamepad mode. Try again."
MSG_PAD_ON = "Gamepad mode on: profiles without a gamepad layout type."
MSG_PAD_OFF = "Gamepad mode off: profiles without a gamepad layout type."
MSG_PAD_UNSURE = "Gamepad mode is on, but whether the other keys type in it could not be checked. Try again."
# gamepad.web_hub_text's words (the status line above it says that gamepad mode is off)
WEB_HUB_WORDS = {"off": "", "back": 'press "Set up the gamepad profiles"'}
MSG_WEB_HUB_FAILED = "Gamepad mode is still on, so Web Hub does not find the keyboard. Try again."
MSG_WEB_HUB_UNSURE = "Whether Gamepad mode is off could not be confirmed. Try again."
MSG_STILL_ON = "Gamepad mode did not switch off; it is still on. Try again."
MSG_STILL_OFF = "Gamepad mode did not switch on; it is off. Try again."
MSG_PAD_SILENT = "Gamepad mode is on, but the other keys do not type in it. Try again."
MSG_NO_LAYOUTS = "No layouts installed. Reinstall the plugin."
CYCLE_FAILED = "gamepad mode cycle failed"   # tools/gamepad.py cycle_if_pad: the write itself landed
HALF_WAY = "stopped half-way"                # tools/gamepad.py interrupted(): a write stopped after it began
CUT_OFF = "may be cut off"                   # interrupted(): a file rewritten in place stopped part-way
OTHER_PROGRAM = "another program was talking to the keyboard"
NO_BACKUP_LEFT = "changed by this tool, no backup from before"   # cmd_typing's "left alone" reason
# What a failed action did to the keyboard, as far as the tool tells (W4). cmd_backup only reads the
# keyboard and writes its folder last; a Refused stops a command before it changes anything (gamepad.Refused).
# An error of the mode switch does not tell whether the switch landed: after_switch reads the keyboard.
NOT_SAVED = "No backup was saved; the keyboard was not changed."
NOT_SWITCHED = "Gamepad mode was not switched."
UNCHANGED = "Nothing on the keyboard was changed."
LAYOUT_DIR = next((d for d in (os.path.join(HERE, "layouts"), os.path.join(os.path.dirname(HERE), "layouts"))
                   if os.path.isdir(d)), os.path.join(HERE, "layouts"))   # the zip's copy, else the repo's


class BadArg(gamepad.Refused):
    """A call of the panel with an argument this backend does not take (its own check, before the tool)."""


def user_home():
    return os.environ.get("DECKY_USER_HOME") or os.path.expanduser("~")


def store():
    """Backups live where the command-line tool keeps them, so both see the same ones."""
    return os.path.join(user_home(), ".local", "share", "clipper-gamepad")


def applied_path():
    d = os.environ.get("DECKY_PLUGIN_SETTINGS_DIR") or store()
    return os.path.join(d, "applied.json")


def read_applied():
    try:
        with open(applied_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_applied(d):
    p = applied_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)


def mode_of(pid):
    return {gamepad.PID_PAD: "gamepad", gamepad.PID_NORMAL: "normal"}.get(pid, "unknown")


def plain(v):
    """A value from the panel in plain words for a message (no Python quotes)."""
    return "nothing" if v is None or v == "" else str(v)


def check_profile(profile):
    if isinstance(profile, bool) or not isinstance(profile, int) or profile not in PROFILES:
        raise BadArg(f"The profile must be a number from 1 to 5, not {plain(profile)}.")
    return profile


def layout_path(name):
    """Only names list_layouts() offers; no paths."""
    names = {e["name"] for e in list_layouts_sync()["layouts"]}
    if not isinstance(name, str) or name not in names:
        raise BadArg(f"There is no layout named {plain(name)}. Choose one of: {', '.join(sorted(names)) or 'none'}.")
    return os.path.join(LAYOUT_DIR, name + ".json")


def list_layouts_sync():
    out = []
    try:
        files = sorted(f for f in os.listdir(LAYOUT_DIR) if f.endswith(".json"))
    except OSError as e:
        decky.logger.error("clipper-gamepad: cannot list %s: %s", LAYOUT_DIR, e.strerror)
        return {"ok": False, "message": MSG_NO_LAYOUTS, "layouts": []}
    for f in files:
        name = f[:-5]
        try:
            out.append({"name": name, "keys": len(gamepad.load_layout(os.path.join(LAYOUT_DIR, f))),
                        "error": None})
        except gamepad.Refused as e:
            out.append({"name": name, "keys": None, "error": str(e)})
    usable = [e for e in out if e["error"] is None]
    return {"ok": True, "message": f"{len(usable)} layout(s)", "layouts": out}


def describe(lay, applied, word=None):
    """Text for one profile's layout; an unknown key count stays 'unknown'. A typing profile is "typing"."""
    if lay is None:
        return "unknown"
    if word == "typing":
        return "typing"
    if lay["kind"] == "none":
        return "none"
    n = "unknown" if lay["keys"] is None else lay["keys"]
    if lay["kind"] == "other":
        return "other (not made by this tool)"
    if applied and applied.get("map") == lay["map"] and applied.get("keys") == lay["keys"]:
        return f"{applied['name']} ({n} keys)"
    return f"ours ({n} keys)"


def backup_date(found):
    """'YYYY-MM-DD HH:MM' of the backup restore writes back (gamepad.find_backups()[0]); None if unreadable."""
    try:
        with open(os.path.join(found[0], "manifest.json"), encoding="utf-8") as f:
            created = json.load(f).get("created")
        return created[:16].replace("T", " ") if isinstance(created, str) and len(created) >= 16 else None
    except (IndexError, OSError, ValueError, AttributeError):
        return None


def short_time(iso):
    """'YYYY-MM-DDTHH:MM...' -> 'YYYY-MM-DD HH:MM'; None when it is not that form."""
    return iso[:16].replace("T", " ") if isinstance(iso, str) and len(iso) >= 16 and iso[10:11] == "T" else None


def interrupted_list(fids=None):
    """Interrupted writes of this tool (gamepad.read_markers: the pending-*.json files in the data folder,
    the same ones `gamepad.py status` reports as "interrupted: ..."), oldest profile first.
    -> [{"profile": 1-5 or None (unknown), "command": "typing"|"apply"|"restore"|"unknown", "started": str|None}].
    fids: {profile file id: profile} read from the keyboard, for a marker that names no profile.
    "blocked": no backup can put the profile back (gamepad.Blocked), so neither Restore nor a rerun helps;
    None while the profile is unknown (a marker that names none, read without fids). Reads files only, so
    the 2 s poll computes it too."""
    out = []
    for fid, m in sorted(gamepad.read_markers(store()).items()):
        p = m.get("profile")
        if isinstance(p, bool) or p not in PROFILES:
            p = (fids or {}).get(fid)
        c = m.get("command")
        blocked = None
        if p is not None and hasattr(gamepad, "Blocked"):
            try:
                gamepad.backup_for(store(), {"profile": p, "fid": fid}, m)
                blocked = False
            except gamepad.Blocked:
                blocked = True
            except gamepad.Refused:      # a backup exists but is incomplete: restore says so
                blocked = False
        out.append({"profile": p, "command": c if c in ("typing", "apply", "restore") else "unknown",
                    "started": short_time(m.get("started")), "blocked": blocked})
    return out


def profiles_sync(k):
    """Layout and backup state of each profile, read in the open session k. "kept": gamepad.setup_facts'
    (None, "found": holds this tool's changes without a backup from before, "damaged": cut short as well, "silent":
    every key off)."""
    applied = read_applied()
    out, facts = {}, None
    for p in PROFILES:
        try:
            ctx = gamepad.profile_ctx(k, p)
        except gamepad.Refused as e:
            out[str(p)] = {"layout": "unknown", "kind": "unknown", "keys": None, "word": "unknown", "setup_kind": "unknown",
                           "backup": None, "backup_date": None, "error": str(e), "fid": None, "kept": None}
            continue
        if facts is None:
            try:
                facts = gamepad.setup_facts(k, ctx["plist"], store())
            except gamepad.Refused:
                facts = []
        lay = gamepad.layout_of(k, ctx)
        word = gamepad.profile_word(k, ctx["prof"])     # gamepad, typing, plain or unknown
        found = gamepad.find_backups(store(), ctx["fid"])
        out[str(p)] = {"layout": describe(lay, applied.get(str(p)), word), "kind": lay["kind"],
                       "keys": lay["keys"], "word": word, "backup": bool(found),
                       "setup_kind": gamepad.profile_kind(word, ctx["amap_fid"]),
                       "backup_date": backup_date(found) if found else None,
                       # the backup Restore uses holds none of this tool's files (gamepad.clean_backup)
                       "backup_before": gamepad.clean_backup(gamepad.manifest(found[0]) or {}) if found else None,
                       "error": None, "fid": ctx["fid"],
                       "kept": facts[p - 1][1] if p <= len(facts) else None}
    return out


def sentence(clause):
    return f"{clause[:1].upper()}{clause[1:]}." if clause else ""


def where(dest):
    """{3: "standard", 4: "racing"} -> 'Standard on profile 3 (Fn+E), Racing on 4 (Fn+R)'."""
    order = sorted(dest.items(), key=lambda x: (gamepad.LAYOUT_NAMES.index(x[1]) if x[1] in gamepad.LAYOUT_NAMES
                                                else 9, x[0]))
    return ", ".join(f"{gamepad.TITLE.get(n, 'A gamepad layout')} on {'profile ' if i == 0 else ''}{p} ({fn_key(p)})"
                     for i, (p, n) in enumerate(order))


def setup_line(state, dest, why, note):
    """The panel's one status sentence for a verdict (gamepad.setup_verdict): what is so, and the one thing
    that helps, which is always one of the panel's two actions or a replug; a note (profiles left as they are
    for good) is said as a fact, with no button promised for it."""
    if state == "set up":
        rest = f"{sentence(note)[:-1]}; the other profiles type." if note else "The other profiles type."
        return f"{where(dest)}. {rest} Switch profiles with Fn+Q to Fn+T."
    if state == "not set up":
        return f"Not set up. {sentence(note)}" if note else "Not set up yet."
    step = gamepad.next_action((state, dest, why, note))
    act = {"replug": "Unplug and replug the keyboard, then press the button again.",
           "choose": "Press Change to choose " + ("another profile." if " cannot get " in why else "where the layouts go."),
           "finish setup": "Press the button to finish it.",
           "finish reset": 'Press "Put the keyboard back as it was" to finish it; "Set up the gamepad profiles" sets them '
                           'up again instead.'}.get(step, "Press the button to fix it.")
    if why == gamepad.MODE_OFF:
        act = "Press the button to switch it on."
    return f"{sentence(why)} {act}" + (f" {sentence(note)}" if note else "")


def setup_of(res):
    """Whether the keyboard is as one setup leaves it, for the panel: {"state": "set up" | "not set up" |
    "needs the button again", "layouts": {"3": "standard", ...} on the keyboard now, wherever a press would put them
    (gamepad.proposal "now"), "reason": one plain sentence or "", "note": one
    plain sentence or "" (profiles left as they are for good), "line": the one status sentence to show
    (setup_line), "action": what brings the keyboard on, so that the panel can name the right button: "none" | "setup" |
    "finish setup" | "mode on" | "repair" (all: the main button) | "finish reset" ("Put the keyboard back as it was") |
    "choose" (Change) | "replug" (gamepad.next_action)}; None while the profiles are not read (keyboard absent, another program has it, no full
    status yet). The mode and the interrupted runs are the result's own (a poll's), the profiles' kinds those
    of the last full read."""
    profs, pr = res.get("profiles"), res.get("proposal")
    if res.get("pid") is None or not profs or not pr:
        return None
    kinds = [(profs.get(str(p)) or {}).get("setup_kind", "unknown") for p in PROFILES]
    kept = [(profs.get(str(p)) or {}).get("kept") for p in PROFILES]
    dest = {pr[n]: n for n in gamepad.LAYOUT_NAMES if pr.get(n)}
    on = {int(p): n for p, n in (res.get("on") or {}).items()}
    v = gamepad.setup_verdict(res["pid"] == gamepad.PID_PAD, kinds,
                              bool(res.get("interrupted")) or gamepad.host_left(store()), kept, dest, on, pr.get("since") or (),
                              res.get("press"), res.get("value"), gamepad.read_run(store()), res.get("game_mode") or (),
                              res.get("game_left") or ())
    state, _d, why, note = v
    return {"state": state, "layouts": pr.get("now") or {}, "reason": sentence(why),
            "note": sentence(note), "line": setup_line(*v), "action": gamepad.next_action(v, dest)}


def proposal_of(pr, cut=False):
    """gamepad.proposal -> what the panel shows before the press: {"standard", "racing": profile or None,
    "standard_key", "racing_key": "Fn+E" or None, "source": "proposal" | "choice" (the user's, kept until reset),
    "free": [profiles of 2..5 without the user's own key settings], "free_count", "custom": {"2": "key
    assignments, keys switched off", ...} (profile 1 included), "stale": why a recorded choice is not used, or
    None, "since": [destinations that carry their layout and keep changes made outside this tool since], "now":
    {"3": "standard", ...}: the profiles that carry a layout now, "line": plain text on where the layouts are and where a
    press puts them (it starts with the stale clause when there is one)}. cut: a setup did not finish, so that a keyboard
    without a layout is worth a word."""
    std, rac, choice, now = pr["standard"], pr["racing"], pr["source"] == "choice", pr.get("now") or {}
    is_s, is_r = ("is" if p and now.get(p) == n else "goes" for p, n in ((std, "standard"), (rac, "racing")))
    if std is None:
        line = f"{sentence(gamepad.no_free(len(PROFILES), pr.get('stays')))} Choose where the layouts go."
    elif rac is None:
        line = (f"Standard {is_s} on profile {std} ({fn_key(std)}); no Racing, as you chose." if choice else
                f"Standard {is_s} on profile {std} ({fn_key(std)}). Racing has no free profile: press Change to pick one.")
    else:
        line = (f"Standard {is_s} on profile {std} ({fn_key(std)}), Racing {'' if is_s == is_r else is_r + ' '}on {rac} "
                f"({fn_key(rac)}){', as you chose' if choice else ''}.")
    other = {p: n for p, n in now.items() if n in gamepad.LAYOUT_NAMES and gamepad.dest_of(pr).get(p) != n}
    if other:
        line += f" Now {gamepad.where(other, 'is on')}."
    elif cut and not now:
        line += " No profile carries a complete layout now."
    if pr.get("stale"):                 # a recorded choice that cannot be used now (gamepad.proposal, L1)
        line = f"Your earlier choice is not used: {pr['stale']}. {line}"
    return {"standard": std, "racing": rac, "standard_key": fn_key(std) if std else None,
            "racing_key": fn_key(rac) if rac else None, "source": pr["source"], "free": pr["free"],
            "free_count": len(pr["free"]),
            "custom": {str(p): ", ".join(gamepad.CUSTOM[c] for c in cs) for p, cs in sorted(pr["custom"].items()) if cs},
            "stale": pr.get("stale"), "since": pr.get("since", []),
            "now": {str(p): n for p, n in now.items()}, "line": line}


PHYSICAL = {1: "ansi", 2: "iso"}       # property 0x0041 (tools/gamepad.py P_PHYS_LAYOUT); 3, 4: not drawn


def physical_of(raw):
    """The keyboard's physical layout for the picture: "ansi", "iso", or "unknown" (not read, or a layout the
    picture has no shape for). One GET of property 0x0041 per full status read."""
    return PHYSICAL.get(raw[0], "unknown") if raw else "unknown"


def known_fids(status):
    """{profile file id: profile} from a full status (None: none read yet)."""
    return {i["fid"]: int(p) for p, i in ((status or {}).get("profiles") or {}).items() if i.get("fid")}


def status_sync(full, fids=None):
    """fids: the last full status's profile files (known_fids), for a poll: a marker that names no profile
    is still placed, and "blocked" is known on every poll, not only on a full read (H1).
    "game_mode": Game Mode's own settings that are on now (gamepad.game_on; setup then asks for the button);
    "game_left": those the last setup could not switch off and that cannot be read since (gamepad.game_left; the same);
    "value": property 0x011a as read now (gamepad.pad_value): 0 off, 9 on with the other keys typing, 1 on as an
    earlier version set it (setup then asks for the button), None not read."""
    pid = gamepad.usb_pid()
    res = {"ok": True, "pid": pid, "mode": mode_of(pid), "active_profile": None, "profiles": None, "proposal": None,
           "on": None, "press": None, "physical": None, "value": None,
           "game_mode": [], "game_left": [],
           "interrupted": interrupted_list(fids), "message": "", "reachable": False, "setup": None}
    if pid is None:
        return dict(res, ok=False, mode="absent", message=MSG_ABSENT)
    holders = gamepad.osplat.vendor_holders()      # reads /proc only (another program, e.g. gamepad.py in a terminal)
    if holders:
        names = ", ".join(sorted({re.sub(r" \(pid \d+\)", "", x) for x in holders}))
        return dict(res, ok=False, other=True, message=MSG_OTHER.format(names))
    with gamepad.Session() as k:
        act = k.get(gamepad.P_ACTIVE)
        res["active_profile"] = act[0] + 1 if act else None
        res["value"] = gamepad.pad_value(k)
        game = gamepad.game_values(k)
        res["game_mode"], res["game_left"] = gamepad.game_on(game), gamepad.game_left(store(), game)
        if full:
            k.use_cache()                          # only reads: each file once
            res["profiles"] = profiles_sync(k)
            res["interrupted"] = interrupted_list(known_fids(res))
            plist = gamepad.profile_ctx(k, 1)["plist"]
            pr = gamepad.proposal(k, plist, store())
            res["proposal"] = proposal_of(pr, gamepad.read_run(store()) == "setup")
            res["on"] = {str(p): n for p, n in pr["on"].items()}
            res["press"] = gamepad.press_facts(k, plist, store(), gamepad.dest_of(pr))
            res["physical"] = physical_of(k.get(gamepad.P_PHYS_LAYOUT))
    res["reachable"] = True
    res["setup"] = setup_of(res)
    res["message"] = f"{res['mode']}, profile {res['active_profile'] or 'unknown'}"
    return res


def outcome(msg):
    """gamepad.cmd_* text -> "ok", "landed" (written, but the gamepad mode cycle failed) or "fail".
    The command-line text itself goes to the Decky log, not to the panel."""
    decky.logger.info("clipper-gamepad: %s", msg)
    if msg.startswith("OK"):
        return "ok"
    return "landed" if CYCLE_FAILED in msg else "fail"


def fn_key(profile):
    return f"Fn+{PROFILE_KEYS[profile - 1]}"


def set_mode_sync(on):
    if not isinstance(on, bool):
        raise BadArg(f"Gamepad mode must be set on or off (true or false), not {plain(on)}.")
    pid = gamepad.usb_pid()
    if pid is None:
        return {"ok": False, "message": MSG_ABSENT}
    done = {"ok": True, "message": MSG_PAD_ON if on else MSG_PAD_OFF}
    if (pid == gamepad.PID_PAD) == on:
        if not on:
            return done
        with gamepad.Session() as k:             # on already: with the other keys typing, or as an earlier version set it
            if gamepad.pad_value(k) == gamepad.PAD_ON:
                return done
    if outcome(gamepad.cmd_onoff(1 if on else 0)) == "ok":
        return done
    return after_switch(set_mode_sync, on)


def web_hub_sync():
    """The "Use Corsair Web Hub" button: gamepad mode off (gamepad.cmd_webhub), the state in which Web Hub lists the
    keyboard. The way back is the main button (setup)."""
    if gamepad.usb_pid() is None:
        return {"ok": False, "message": MSG_ABSENT}
    msg = gamepad.cmd_webhub(**WEB_HUB_WORDS)
    if outcome(msg) == "ok":
        return {"ok": True, "message": msg.removeprefix("OK ")}
    return after_switch(web_hub_sync)


def after_switch(fn, on=False, e=None):
    """The result of a mode switch (set_mode_sync, web_hub_sync) that failed, from what the keyboard reads now
    (gamepad.switch_state). It landed after all: the success message. e: the error that stopped it, None when the tool
    reported the failure."""
    hub = fn is web_hub_sync
    state = gamepad.switch_state(on, hub, e)
    if state == "done":
        return {"ok": True, "message": gamepad.web_hub_text(**WEB_HUB_WORDS) if hub else MSG_PAD_ON if on else MSG_PAD_OFF}
    if state == "gone":
        return {"ok": False, "message": MSG_GONE}
    fact = {"stayed": MSG_WEB_HUB_FAILED if hub else MSG_STILL_OFF if on else MSG_STILL_ON,
            "unread": MSG_PAD_UNSURE if on else MSG_WEB_HUB_UNSURE, "silent": MSG_PAD_SILENT}[state]
    if e is None:
        return {"ok": False, "message": fact}
    cause = busy_text(str(e)) if isinstance(e, gamepad.Busy) else MSG_NO_ANSWER if isinstance(e, gamepad.NoAnswer) else \
        MSG_IO if isinstance(e, (OSError, RuntimeError, gamepad.Refused)) else \
        f"Unexpected error ({type(e).__name__}); details are in {LOG}."
    if cause == MSG_NO_ANSWER:
        fact = fact.removesuffix(" Try again.")      # said already
    return {"ok": False, "message": f"{cause} {fact}"}


def backup_sync(profile):
    check_profile(profile)
    if outcome(gamepad.cmd_backup(None, profile, store())) != "ok":     # cmd_backup has no FAIL text today
        return {"ok": False, "message": f"Backup of profile {profile} failed. Try again. {NOT_SAVED}"}
    return {"ok": True, "message": f"Backup of profile {profile} saved"}


def clear_sync(profile):
    """Keep a blocked profile as it is now (gamepad.cmd_clear_interrupted: only reads the keyboard and deletes
    the tool's record of the interrupted run; refused while a backup can still put the profile back)."""
    check_profile(profile)
    try:
        msg = gamepad.cmd_clear_interrupted(profile, store())
    except gamepad.Refused as e:
        if "can still put profile" in str(e):
            decky.logger.warning("clipper-gamepad: clear refused: %s", e)
            return {"ok": False, "profile": profile, "message": f"Profile {profile} can still be put back: press "
                    f"Restore profile {profile}. {UNCHANGED}"}
        raise
    outcome(msg)
    if "nothing to clear" in msg:
        return {"ok": True, "message": f"Profile {profile} had no interrupted change to forget. {UNCHANGED}"}
    w = re.search(r"reads as (\w+)", msg)
    now = f": it {WORD_NOW[w.group(1)]}" if w and w.group(1) in WORD_NOW else ""
    cut = (" Its key mapping may have been cut short by the interrupted change; this plugin cannot repair that, "
           "because Restore and the typing button need a backup from before, and none is left."
           if "cannot be told" in msg else "")
    return {"ok": True, "message": f"Profile {profile} is kept as it is now{now}. {UNCHANGED}{cut} Back up works for "
                                   "it again and saves it as it is now."}


READBACK = "the keyboard did not read back what was written"


def fallback(msg):
    """The tool's fallback_note ("..., so backup D (made T) was used") -> a panel sentence, else ""."""
    m = re.search(r"could not be used, so backup .* \(made ([^)]*)\) was used", msg)
    if not m:
        return ""
    when = short_time(m.group(1))
    return (f" It used the backup {'from ' + when if when else 'of unknown date'}, because the one the "
            "interrupted change used is gone.")


def partly(p, why=None):
    """A write that did not read back the same: the profile may be half changed; Restore puts it back."""
    return f"Profile {p} may be only partly changed{': ' + why if why else ''}. Press Restore profile {p} to put it back."


def no_backup(e):
    return str(e).startswith("no backup of profile")


def record_applied(name, profile):
    """Remember which layout this plugin wrote, so the panel can name it (map id and key count match)."""
    try:
        with gamepad.Session() as k:
            lay = gamepad.layout_of(k, gamepad.profile_ctx(k, profile))
        d = read_applied()
        d[str(profile)] = {"name": name, "map": lay["map"], "keys": lay["keys"]}
        write_applied(d)
        return True
    except (gamepad.Refused, OSError, RuntimeError) as e:
        decky.logger.warning("clipper-gamepad: layout name not recorded: %s", e)
        return False


def forget_applied(profile):
    d = read_applied()
    if d.pop(str(profile), None) is not None:
        write_applied(d)


def apply_sync(name, profile):
    check_profile(profile)
    path = layout_path(name)
    keys = len(gamepad.load_layout(path))
    try:
        msg = gamepad.cmd_apply(path, profile, store())
        out = outcome(msg)
    except gamepad.Refused as e:
        if no_backup(e):
            return {"ok": False, "message": f"Back up profile {profile} first. {UNCHANGED}"}
        raise
    if out == "fail":                    # cmd_apply's only FAIL: "readback mismatch"
        return {"ok": False, "profile": profile, "message": partly(profile, READBACK)}
    record_applied(name, profile)        # also when only the gamepad mode cycle failed: the layout is on the keyboard
    what = f"{name} applied to profile {profile} ({keys} keys)"
    if out == "landed":
        return {"ok": False, "landed": True,
                "message": f"{what}, but gamepad mode did not restart. Turn Gamepad mode off and on.{fallback(msg)}"}
    return {"ok": True, "message": f"{what}. Switch the keyboard to profile {profile} ({fn_key(profile)}) to use "
                                   f"it.{fallback(msg)}"}


def restore_sync(profile):
    check_profile(profile)
    try:
        msg = gamepad.cmd_restore(None, profile, store())
        out = outcome(msg)
    except gamepad.Refused as e:
        if no_backup(e):
            return {"ok": False, "message": f"No backup of profile {profile} to restore. {UNCHANGED}"}
        raise
    if out == "fail":
        return {"ok": False, "profile": profile,
                "message": f"Profile {profile} may be only partly restored: {READBACK}. Press Restore profile "
                           f"{profile} again."}
    forget_applied(profile)
    if out == "landed":
        return {"ok": False, "landed": True, "message": f"Profile {profile} restored, but gamepad mode did not "
                                                        f"restart. Turn Gamepad mode off and on.{fallback(msg)}"}
    if fallback(msg):
        return {"ok": True, "message": f"Profile {profile} restored from its backup.{fallback(msg)}"}
    return {"ok": True, "message": f"Profile {profile} restored from its backup"}


def listed(ns):
    """[1, 3, 4] -> 'Profiles 1, 3 and 4'; [2] -> 'Profile 2'."""
    ns = [str(n) for n in ns]
    if len(ns) == 1:
        return f"Profile {ns[0]}"
    return f"Profiles {', '.join(ns[:-1])} and {ns[-1]}"


def were(ns):
    return "was" if len(ns) == 1 else "were"


def interrupted_text(command, n, other, cut=False):
    """A write that stopped after it began (gamepad.Interrupted, "stopped half-way"): the profile may be
    half changed. One thing to press: the same button again (typing), else Restore of that profile;
    Restore always when a file may be cut off (the tool: "File N may be cut off ... restore repairs it").
    -> (what happened, what to press)."""
    cause = " (another program was using the keyboard)" if other else ""
    press = "Close the other program, then press" if other else "Press"
    if cut:
        return (f"Profile {n} may be only partly changed{cause}: one of its files may be cut off.",
                f"{press} Restore profile {n} to repair it.")
    if command == "typing":
        act = f"{press} the same button again to finish."
    elif command == "restore":
        act = f"{press} Restore profile {n} again to finish."
    else:
        act = f"{press} Restore profile {n} to put it back."
    return f"Profile {n} may be only partly changed{cause}.", act


def busy_text(e):
    """gamepad.Busy (another program holds the keyboard, or it was left in its writing mode; nothing written) -> one
    panel sentence."""
    m = re.search(r"busy with another program \((.*) has it open\)", e)
    if m:
        names = ", ".join(sorted({re.sub(r" \(pid \d+\)", "", x) for x in m.group(1).split(", ")}))
        return f"Another program ({names}) is using the keyboard. Close it, then try again. Nothing was written."
    if "Web Hub" in e:
        return ("Another program is using the keyboard, for example Web Hub in a browser. Close it, then try "
                "again. Nothing was written.")
    if "still in its writing mode" in e:          # no other program was found: none is blamed
        return ("The keyboard is still in its writing mode; an interrupted change may have left it so. Unplug and "
                "replug the keyboard, then try again. Nothing was written.")
    return MSG_SESSION


def keep_label(n):
    """The button of a blocked profile (decky/src/model.ts keepLabel says the same)."""
    return f"Keep profile {n} as it is"


WORD_NOW = {"plain": "types only with Gamepad mode off", "typing": "types in Gamepad mode",
            "gamepad": "holds a gamepad layout"}
DOING = {"typing": "making it type", "apply": "applying a layout to it", "restore": "restoring it"}


def blocked_text(e, alone=True):
    """gamepad.Blocked: an interrupted run's backup is gone and no other backup from before exists, so
    nothing can put the profile back. Its state now and the way out (the panel's Keep button, which runs
    the tool's clear-interrupted) in plain words, no command line.
    alone: the whole command wrote nothing (not one profile among others that were written)."""
    m = re.search(r"profile (\d) may be half-written: (\w+) on profile", e)
    n, c = (m.group(1), m.group(2)) if m else ("?", "unknown")
    w = re.search(r"Now profile \d reads as (\w+)", e)
    now = f" Now it {WORD_NOW[w.group(1)]}." if w and w.group(1) in WORD_NOW else ""
    return (f"Profile {n} may be only partly changed: {DOING.get(c, 'a change to it')} was interrupted earlier, "
            f"and no backup of it from before this tool changed it is left, so it cannot be put back.{now} "
            + ("Nothing was written. " if alone else "") + f'To go on, press "{keep_label(n)}" under profile {n}.')


def typing_refused(e, profile):
    """A refusal of gamepad.cmd_typing -> a panel sentence (no file id, path or command-line hint)."""
    if "may be half-written" in e and "clear-interrupted" in e:      # gamepad.Blocked
        return blocked_text(e)
    m = re.search(r"profile (\d)", e)
    n = m.group(1) if m else None
    if "is a gamepad profile" in e:
        return f"Profile {n} has a gamepad layout. Open profile {n} in the list and press Restore first. {UNCHANGED}"
    if "physical layout" in e:
        return ("Could not tell whether the keyboard is ANSI or ISO, so nothing was written. Try again."
                if "cannot read" in e else "This keyboard's key layout is not known to this plugin; nothing written.")
    if "holds files of this tool" in e:
        return f"Profile {n} was left as it is: {NO_BACKUP_SENTENCE}"
    what = f"Profile {n}" if n else "The profiles"
    return (f"{what} could not be made to type (details are in the Decky log). "
            + ("Nothing was written." if "nothing written" in e else "The profile list shows what changed."))


NO_BACKUP_SENTENCE = ("this plugin changed it earlier without a backup from before, so it cannot safely change it again. "
                      "Use it as it is now; its line below says what it does.")
TYPING_ENDS = ("; not done: ", "; left alone: ", "; not reached: ", "; done: ", "; run the same command again",
               ", gamepad mode cycled", ", but the " + CYCLE_FAILED)


def segment(msg, start):
    """msg from start up to the next clause of cmd_typing's line (TYPING_ENDS)."""
    ends = [i for i in (msg.find(t, start) for t in TYPING_ENDS) if i >= 0]
    return msg[start:min(ends)] if ends else msg[start:]


def typing_parts(head):
    """The finished profiles of cmd_typing's line -> (written, already so). Each part starts with
    "profile N: K keys type"; one ends where the next starts (a backup path may hold "; ")."""
    starts = list(re.finditer(r"profile (\d): \d+ keys type", head))
    new, same = [], []
    for i, m in enumerate(starts):
        part = head[m.start():starts[i + 1].start() if i + 1 < len(starts) else len(head)]
        (same if "already so: nothing written" in part else new).append(int(m.group(1)))
    return new, same


def typing_sync(profile=None):
    """Make every profile without a gamepad layout type (profile None), or only that profile.
    The result names each profile's outcome: done, not done (and why), not reached, left alone (and why)."""
    if profile is not None:
        check_profile(profile)
    try:
        msg = gamepad.cmd_typing(profile, store())
    except gamepad.Refused as e:
        decky.logger.warning("clipper-gamepad: typing refused: %s", e)
        return {"ok": False, "message": typing_refused(str(e), profile)}
    out = outcome(msg)
    i = msg.find("not done: ")
    new, same = typing_parts(msg[:i] if i >= 0 else msg)
    k = msg.find("left alone: ")
    left = re.findall(r"(\d) \(([^)]*)\)", segment(msg, k + len("left alone: "))) if k >= 0 else []
    pads = [n for n, why in left if why == "gamepad"]
    unread = [n for n, why in left if why == "unknown"]
    kept = [n for n, why in left if why == NO_BACKUP_LEFT]
    parts = []
    if new:
        parts.append(f"{listed(new)} now type{'s' if len(new) == 1 else ''}"
                     + (f"; {', '.join(map(str, same))} already did." if same else "."))
    elif same:
        parts.append(f"{listed(same)} already type{'s' if len(same) == 1 else ''}"
                     + ("." if i >= 0 else "; nothing written."))
    elif i < 0:
        parts.append("No profile to make type.")
    res = {"ok": bool(new or same)}
    act = None
    if i >= 0:                  # cmd_typing's "not done: N (why)": each blocked profile, then the one it stopped at
        rest = re.search(r"; not reached: ([\d, ]+)", msg)
        rest = rest.group(1).split(", ") if rest else []
        stops = [m.start() for m in re.finditer(r"not done: \d", msg)]
        ns = [int(msg[j + len("not done: ")]) for j in stops]
        res = {"ok": False, "profile": ns[0], "profiles": ns}
        for n, j in zip(ns, stops):
            why = segment(msg, j)
            if HALF_WAY in why:
                res["interrupted"] = True
                state, act = interrupted_text("typing", n, OTHER_PROGRAM in why, CUT_OFF in why)
                parts.append(state)
            elif "may be half-written" in why and "clear-interrupted" in why:     # gamepad.Blocked
                parts.append(blocked_text(why, alone=False))
            elif "readback mismatch" in why:
                parts.append(f"Profile {n} may be only partly changed: {READBACK}.")
                act = f"Press Restore profile {n} to put it back."
            elif "keyboard is busy with another program" in why:          # gamepad.Busy, not UNKNOWN_HINT
                parts.append(f"Profile {n} was not changed: another program is using the keyboard.")
                act = "Close it, then press the same button again to finish."
            else:
                parts.append(f"Profile {n} could not be made to type (details are in the Decky log)"
                             + ("; it was not changed." if "nothing written" in why else "."))
                act = "Press the same button again to finish." if rest else None
        if rest:
            parts.append(f"{listed(rest)} {were(rest)} not reached.")
    if pads:
        parts.append(f"{listed(pads)} keep{'s' if len(pads) == 1 else ''} the gamepad layout.")
    if unread:
        parts.append(f"{listed(unread)} could not be read and stay{'s' if len(unread) == 1 else ''} as "
                     f"{'it is' if len(unread) == 1 else 'they are'}.")
    if kept:
        one = len(kept) == 1
        parts.append(f"{listed(kept)} {were(kept)} left as {'it is' if one else 'they are'}: "
                     + (NO_BACKUP_SENTENCE if one else NO_BACKUP_SENTENCE.replace("change it again", "change them again")
                        .replace("Use it as it is now; its line", "Use them as they are now; their lines")
                        .replace("what it does", "what they do")))
    if act:
        parts.append(act)
    starts = list(re.finditer(r"profile (\d): \d+ keys type", msg))
    for x, m in enumerate(starts):                                     # a part that used a fallback backup
        f = fallback(segment(msg[:starts[x + 1].start()] if x + 1 < len(starts) else msg, m.start()))
        if f:
            parts.append(f"Profile {m.group(1)}:{f.replace(' It used', ' it used', 1)}")
    text = " ".join(parts)
    if out == "landed":                            # written, but the gamepad mode restart failed
        if i < 0:
            return dict(res, ok=False, landed=True,
                        message=f"{text} But gamepad mode did not restart. Turn Gamepad mode off and on.")
        text += " Then turn Gamepad mode off and on."
    return dict(res, message=text)


PANEL_WORDS = {"again": "press the button again", "setup_again": "Press the button again",
               "back": 'press "Put the keyboard back as it was" to undo it',
               "details": f"the details are in {LOG}",
               "again_back": 'press "Put the keyboard back as it was" again',
               "back_name": '"Put the keyboard back as it was"', "other": "press Change to choose another profile",
               "choose": "press Change to choose where they go",
               "racing": "press Change to put it there"}


def check_choice(choice):
    """The panel's Change dialog -> {"standard": 1-5, "racing": 1-5 or None}; BadArg in plain words (CQ7)."""
    if not isinstance(choice, dict) or set(choice) != {"standard", "racing"}:
        raise BadArg(f"The choice must name a profile for Standard and one (or none) for Racing, not {plain(choice)}.")
    std, rac = choice["standard"], choice["racing"]
    if isinstance(std, bool) or not isinstance(std, int) or std not in PROFILES:
        raise BadArg(f"Standard's profile must be a number from 1 to 5, not {plain(std)}.")
    if rac is not None and (isinstance(rac, bool) or not isinstance(rac, int) or rac not in PROFILES):
        raise BadArg(f"Racing's profile must be a number from 1 to 5 or none, not {plain(rac)}.")
    if std == rac:
        raise BadArg(f"Standard and Racing cannot both go on profile {std}.")
    return {"standard": std, "racing": rac}


def setup_sync(choice=None, progress=None):
    """The one action: Standard and Racing on the proposed profiles (choice None) or on the user's choice
    ({"standard": N, "racing": M or None}, kept until reset); every other profile types; gamepad mode on
    (gamepad.setup_run; progress(step, total, text) as each step starts). The panel gets the tool's plain
    sentence with the panel's words."""
    if choice is not None:
        choice = check_choice(choice)
    o = gamepad.setup_run(choice, store(), progress)
    decky.logger.info("clipper-gamepad: setup steps: %s", "; ".join(gamepad.timing_lines(o["steps"])))
    ok = gamepad.setup_ok(o)
    outcome(("OK " if ok else "FAIL ") + gamepad.setup_sentence(o) + " Details: " + "; ".join(o["details"]))
    for p in o["restored"] + [q for q, *_x in o["plain"]] + o["untyped"]:
        forget_applied(p)
    if o["wrote"]:
        for p in o["pads"]:
            record_applied(o["dest"][p], p)
    res = {"ok": ok, "message": gamepad.setup_sentence(o, PANEL_WORDS),
           "layouts": {str(p): o["dest"][p] for p in sorted(o["pads"])}, "left": [p for p, _why in o["left"]]}
    if o["stopped"]:
        res.update(interrupted=True, profile=o["stopped"][0])
    return res


def reset_sync(progress=None):
    """Put the keyboard back as it was (gamepad.reset_run): every profile this tool changed from its backup,
    the tool's files on the keyboard deleted, gamepad mode off."""
    o = gamepad.reset_run(store(), progress)
    decky.logger.info("clipper-gamepad: reset steps: %s", "; ".join(gamepad.timing_lines(o["steps"])))
    ok = gamepad.reset_ok(o)
    outcome(("OK " if ok else "FAIL ") + gamepad.reset_sentence(o) + " Details: " + "; ".join(o["details"]))
    for p in o["restored"] + [q for q, _d in o["found"]] + [q for q, *_x in o["plain"]] + o["untyped"]:
        forget_applied(p)
    res = {"ok": ok, "message": gamepad.reset_sentence(o, PANEL_WORDS), "left": [p for p, _why in o["left"]]}
    if o["stopped"]:
        res.update(interrupted=True)
    return res


def layouts_sync():
    """{"ok", "layouts": [{"name": "standard", "title": "Standard", "keys": {"w": "ls_up", ...}, "analog": ["w",
    ...]}, ...]} in the order setup writes them; each file is checked by gamepad.load_layout (what setup applies)."""
    out = []
    for name in gamepad.LAYOUT_NAMES:
        path = gamepad.layout_file(name)
        lay = gamepad.load_layout(path)                  # Refused for a broken file: guarded says so
        with open(path, encoding="utf-8") as f:
            keys = json.load(f)
        analog = {gamepad.KEYS[k] for k in keys} & set(gamepad.analog_keys(lay))
        out.append({"name": name, "title": gamepad.TITLE[name], "keys": keys,
                    "analog": [k for k in keys if gamepad.KEYS[k] in analog]})
    return {"ok": True, "message": f"{len(out)} layouts", "layouts": out}


def after_failure(fn, args, refused=False):
    """One sentence: what a failed action did to the keyboard, from the tool's own guarantees. Read-only
    calls (status, layouts) get none. A write of apply, restore or typing writes the tool's pending marker
    before its first write (gamepad.write_marker after HostMode): no marker of the profile means no write
    of it began; a marker means it may be partly changed (the status warning then names it)."""
    if fn is backup_sync:
        return NOT_SAVED
    if fn in (set_mode_sync, web_hub_sync):       # an argument refused; every other failure: after_switch
        return NOT_SWITCHED if refused else ""
    if fn not in (apply_sync, restore_sync, typing_sync, clear_sync, setup_sync, reset_sync):
        return ""
    if refused or fn is clear_sync:
        return UNCHANGED
    one = fn in (setup_sync, reset_sync)          # the one action writes every profile, not only args[-1]
    try:
        marked = sorted({m.get("profile") for m in gamepad.read_markers(store()).values()
                         if m.get("profile") in PROFILES
                         and (one or not args or args[-1] in (None, m.get("profile")))})
    except OSError:
        return ""
    if not marked:
        return UNCHANGED
    if fn is setup_sync:
        return f"{listed(marked)} may be only partly changed; press the button again to finish it."
    if fn is reset_sync:
        return f'{listed(marked)} may be only partly changed; press "Put the keyboard back as it was" again to finish it.'
    return f"{listed(marked)} may be only partly changed; the warning above says what to press."


def with_fact(msg, fn, args, refused=False):
    fact = after_failure(fn, args, refused)
    return f"{msg} {fact}" if fact and fact not in msg else msg


def with_writes(msg, e, fn):
    """msg, true about what a failed setup or reset had sent to the keyboard by then (gamepad.tells_writes): "nothing"
    stays only when it sent no write."""
    if not (getattr(e, "files", False) or getattr(e, "sets", False)):
        return msg
    again = 'press "Put the keyboard back as it was" again' if fn is reset_sync else "press the button again"
    out = f"The keyboard may be only partly changed; {again} to finish it." if e.files else "No profile was changed."
    state = "" if e.mode_now is None else f" Gamepad mode is {e.mode_now} now." if e.mode_now != "unknown" else \
        " The keyboard is not found now, so whether Gamepad mode is on cannot be seen."
    for claim in ("Nothing was written.", UNCHANGED):
        if claim in msg:
            return msg.replace(claim, out + state)
    return msg                                    # it names the profile already (after_failure)


def guarded(fn, *args):
    """Run fn; any error becomes {"ok": False, "message": <a sentence for the panel>}; details go to the log.
    A failed action also says what it did to the keyboard (after_switch, after_failure, with_writes)."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - the panel must get a message, never a crash
        if fn in (set_mode_sync, web_hub_sync) and not isinstance(e, BadArg):
            decky.logger.exception("clipper-gamepad: %s failed", fn.__name__)
            return after_switch(fn, *args, e=e)
        r = failed(e, fn, args)
        return dict(r, message=with_writes(r["message"], e, fn))


def failed(e, fn, args):
    """guarded's result for the error e of fn(*args)."""
    try:
        raise e
    except gamepad.Refused:
        decky.logger.warning("clipper-gamepad: %s refused: %s", getattr(fn, "__name__", fn), e)
        if gamepad.usb_pid() is None:
            return {"ok": False, "message": with_fact(MSG_ABSENT, fn, args, True)}
        if isinstance(e, getattr(gamepad, "Blocked", ())):
            m = re.search(r"profile (\d) may be half-written", str(e))
            return dict({"profile": int(m.group(1))} if m else {}, ok=False, message=blocked_text(str(e)))
        if isinstance(e, BadArg) or not after_failure(fn, args, True):
            return {"ok": False, "message": with_fact(str(e), fn, args, True)}
        return {"ok": False, "message": with_fact(f"A safety check stopped it (details are in {LOG}).",
                                                  fn, args, True)}
    except gamepad.Interrupted:                   # a write stopped after it began: the profile may be half changed
        decky.logger.error("clipper-gamepad: %s interrupted: %s", getattr(fn, "__name__", fn), e)
        m = re.match(r"(\w+) of profile (\d) " + HALF_WAY, str(e))
        if not m:
            return {"ok": False, "interrupted": True, "message": "A write to the keyboard was interrupted "
                    f"(details are in {LOG}). Choose the profile it named and press Restore."}
        n = int(m.group(2))
        return {"ok": False, "interrupted": True, "profile": n,
                "message": " ".join(interrupted_text(m.group(1), n, OTHER_PROGRAM in str(e), CUT_OFF in str(e)))}
    except (OSError, RuntimeError):
        decky.logger.exception("clipper-gamepad: %s failed", getattr(fn, "__name__", fn))
        if isinstance(e, gamepad.Busy):           # another program holds the keyboard: nothing written
            t = busy_text(str(e))
            return {"ok": False, "message": t if "Nothing was written" in t else with_fact(t, fn, args)}
        return {"ok": False, "message": with_fact(MSG_ABSENT if gamepad.usb_pid() is None else
                                                  MSG_NO_ANSWER if isinstance(e, gamepad.NoAnswer) else
                                                  MSG_ACCESS if isinstance(e, gamepad.NoAccess) else MSG_IO, fn, args)}
    except Exception:  # noqa: BLE001 - the panel must get a message, never a crash
        decky.logger.exception("clipper-gamepad: %s failed", getattr(fn, "__name__", fn))
        return {"ok": False, "message": with_fact(f"Unexpected error ({type(e).__name__}); details are in "
                                                  f"{LOG}.", fn, args)}


MSG_BUSY = "Clipper Gamepad is still busy with the keyboard. Try again in a moment. Nothing was written."
POLL_WAIT = 30                  # s a press waits for the plugin's own status read (a full one reads 5 profiles)


class Plugin:
    def __init__(self):
        self.lock = threading.Lock()
        self.holder = None          # "poll" or "write": what holds the lock
        self.writes = 0             # presses that took the lock so far
        self.last = None            # last full status, returned while a job runs
        self.dirty = True           # profiles may have changed since self.last: next status reads them
        self.step = None            # the running setup's or reset's step: {"job", "step", "total", "text"}

    def _progress(self, job):
        """A callback for gamepad.setup_run / reset_run: keeps the step that just started (a plain assignment of a
        new dict, so progress() never sees half of one)."""
        def keep(step, total, text):
            self.step = {"job": job, "step": step, "total": total, "text": text}
        return keep

    async def _wait_lock(self, poll):
        """Take the lock. A press that lands during the plugin's own status read waits for it (up to
        POLL_WAIT); a poll, or a press while another press runs, does not wait."""
        if self.lock.acquire(blocking=False):
            return True
        if poll or self.holder != "poll":
            return False
        loop = asyncio.get_running_loop()
        end = loop.time() + POLL_WAIT
        seen = self.writes
        while loop.time() < end:
            await asyncio.sleep(0.05)
            if self.writes != seen:             # another press got in first (a double tap): only one runs
                return False
            if self.lock.acquire(blocking=False):
                return True
        return False

    async def _job(self, fn, *args, poll=False):
        if not await self._wait_lock(poll):
            if poll and self.last is not None:
                return dict(self.last, busy=True, progress=self.step)
            return {"ok": False, "busy": True, "message": MSG_BUSY}
        self.holder = "poll" if poll else "write"
        self.writes += 0 if poll else 1
        if not poll:
            self.step = None                    # a new write job: no step of an earlier one is shown
        try:
            fut = asyncio.get_running_loop().run_in_executor(None, guarded, fn, *args)
        except BaseException:
            self.holder = None
            self.lock.release()
            raise
        # The lock lives as long as the worker thread: a cancelled call (the panel closed, Decky unloading)
        # must not let a second job talk to the keyboard while the first one still writes.
        def done(_f):
            if not poll:
                self.step, self.dirty = None, True   # the worker has ended (also after a cancelled call)
            self.holder = None
            self.lock.release()
        fut.add_done_callback(done)
        return await asyncio.shield(fut)

    async def _write(self, fn, *args):
        r = await self._job(fn, *args)
        if not r.get("busy"):
            self.dirty = True
        return r

    async def status(self, full: bool = False):
        """Mode and active profile; with full (or after a write) also each profile's layout and backup."""
        full = bool(full) or self.dirty
        r = await self._job(status_sync, full, known_fids(self.last), poll=True)
        if not r.get("busy"):
            if r.get("profiles") is None and self.last is not None and r.get("ok"):
                for key in ("profiles", "proposal", "on", "press", "physical"):
                    r[key] = self.last.get(key)
            if r.get("profiles") is not None and r.get("reachable"):
                r["setup"] = setup_of(r)            # this read's mode and markers, the last full read's profiles
            if r.get("ok") and r.get("profiles") is not None:
                self.last = r
                self.dirty = self.dirty and not full
            r.setdefault("busy", False)
        return r

    async def setup(self, choice=None):
        """The one button: Standard and Racing where the proposal says (no choice) or where the Change dialog chose
        ({"standard": N, "racing": M or None}); the others type; gamepad mode on."""
        return await self._write(setup_sync, choice, self._progress("setup"))

    async def reset(self):
        """Put the keyboard back as it was: every changed profile from its backup, gamepad mode off."""
        return await self._write(reset_sync, self._progress("reset"))

    async def progress(self):
        """The running setup's or reset's step, for the panel's progress line (poll it about every 0.5 s while the
        button's call runs). Takes no lock and talks to no keyboard: {"busy": a write job runs, "progress":
        {"job": "setup" | "reset", "step": n, "total": m, "text": "Profile 3: writing Standard"} or None}."""
        return {"busy": self.holder == "write", "progress": self.step}

    async def layouts(self):
        """The two shipped layouts as data for the keyboard picture, from the same files setup applies (no keyboard
        access)."""
        return guarded(layouts_sync)

    async def set_mode(self, on: bool):
        return await self._write(set_mode_sync, on)

    async def web_hub(self):
        """Gamepad mode off, so that Corsair's Web Hub finds the keyboard; its message says how to come back."""
        return await self._write(web_hub_sync)

    async def list_layouts(self):
        return guarded(list_layouts_sync)

    async def backup(self, profile: int):
        return await self._write(backup_sync, profile)

    async def apply(self, layout_name: str, profile: int):
        return await self._write(apply_sync, layout_name, profile)

    async def restore(self, profile: int):
        return await self._write(restore_sync, profile)

    async def clear_interrupted(self, profile: int):
        """Keep a blocked profile as it is now: forgets the interrupted run; nothing on the keyboard changes."""
        return await self._write(clear_sync, profile)

    async def typing(self, profile=None):
        """No profile: every profile without a gamepad layout; else only that one."""
        return await self._write(typing_sync, profile)

    async def _main(self):
        decky.logger.info("clipper-gamepad: loaded, layouts in %s, backups in %s", LAYOUT_DIR, store())

    async def _unload(self):
        decky.logger.info("clipper-gamepad: unloaded")
