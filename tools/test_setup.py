"""The one action (the design): `setup --profile N` from every starting state and `reset`, on
the fake keyboard holding a keyboard dump (tools/test_gamepad.FileDevice through the real bp.Kb and its
whitelist), plus the interruption walk over both (tools/test_faults.Walk)."""
import contextlib
import json, os, re, shutil, sys, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bragi_proto as bp
import gamepad
import test_faults as tf
import test_gamepad as tg

PROFILE_FIDS = [28000, 28010, 28020, 28030, 28040]
WAY = "Switch profiles with Fn+Q to Fn+T"
NOTHING = "OK Nothing to put back: no profile holds changes of this tool. Gamepad mode is off, so the keyboard types normally."


REAL_SET_MODE = gamepad.set_mode


def sends(files, pfid, value):
    """What each key of a profile sends, alone and with Fn, at property 0x011a = value: a model of the keyboard as
    observed on the device (docs/protocol.md, the research notes) -> {key: target, (key, "Fn"): target},
    target (remap type, code) or None. An assignment sends its target (a gamepad control only while the mode is on);
    without one a key does its own function when its key-mapping bit (0 alone, 1 with Fn) is set and the mode is off
    or the value has bit 3; in gamepad mode a key with a gamepad assignment has no other output (bit 2 is not set).
    That bit 1 alone decides about Fn while bit 0 is clear and the key has no assignment is inferred, not seen."""
    prof = files[pfid]
    km, amap = files[bp.field(prof, bp.KEYMAP_OFS)], bp.field(prof, bp.AMAP_OFS)
    acts = {}
    for key, entry in bp.parse_assignment_map(files[amap]) if amap else []:
        for flag, fid, _o, _d in entry:
            acts[key, flag] = bp.remap_target(files[fid])
    own, out = value == 0 or bool(value & 8), {}
    for key, usage in gamepad.typing_keys(km, 2):
        pad = value and acts.get((key, 0), (0,))[0] == bp.R_GAMEPAD
        for name, flag, code in ((key, 0, usage), ((key, "Fn"), 1, gamepad.FN_TARGETS.get(key))):
            t = acts.get((key, flag))
            if t is None and own and not pad and km[2 + key] & (1 << flag) and code is not None:
                t = (bp.R_KEYBOARD, code)
            out[name] = None if t and t[0] == bp.R_GAMEPAD and not value else t
    return out


class SetupBase(tf.FaultBase):
    """FaultBase with gamepad mode as state: set_mode switches what usb_pid answers and property 0x011a."""
    def setUp(self):
        super().setUp()
        self.pid = gamepad.PID_NORMAL
        p = mock.patch.object(gamepad, "usb_pid", lambda: self.pid)
        p.start()
        self.addCleanup(p.stop)

    def set_mode(self, v, store=None):
        bp.WRITES["props"] += 1                 # the real one sends a SET
        self.cycles.append(v)
        self.pid = gamepad.PID_PAD if v else gamepad.PID_NORMAL
        self.dev.props[gamepad.P_GAMEPAD] = gamepad.PAD_ON if v else 0
        return True

    def setup(self, n=None, racing=None):
        """setup with Standard on n (and Racing on racing), the user's choice; n None: the proposal."""
        choice = None if n is None else {"standard": n, "racing": racing}
        return self.run_cmd(gamepad.cmd_setup, choice, self.store)

    def reset(self):
        return self.run_cmd(gamepad.cmd_reset, self.store)

    def earlier(self, standard=3, racing=4):
        """The keyboard as the earlier versions' one action left it: the layouts with every other key as it was, the
        typing setup on every other profile, gamepad mode on with value 1."""
        for p, name in ((standard, "standard"), (racing, "racing")):
            if p:
                self.ok(gamepad.cmd_backup(None, p, self.store))
                self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.layout_file(name), p, self.store))
        self.ok(self.typing())
        self.set_mode(1)
        self.dev.props[gamepad.P_GAMEPAD] = 1
        self.cycles.clear()
        self.dev.written.clear()

    def kinds(self):
        f = self.dev.files
        with gamepad.Session() as k:
            return [gamepad.profile_kind(gamepad.profile_word(k, f[p]), bp.field(f[p], bp.AMAP_OFS))
                    for p in PROFILE_FIDS]

    def assert_layout_keys(self, p, name):
        """Profile p in gamepad mode: each key of the layout sends its control, every other key without an assignment
        of the user's nothing; no Fn function changed (bit 1 of every key, every bit of the Fn key and unknown keys)."""
        f, pfid = self.dev.files, PROFILE_FIDS[p - 1]
        now, want = sends(f, pfid, gamepad.PAD_ON), gamepad.layout_targets(name)
        amap = bp.parse_assignment_map(f[bp.field(f[pfid], bp.AMAP_OFS)])
        user = {key for key, acts in amap if any(not bp.owned(a[1]) for a in acts)}
        self.assertEqual({k: t for k, t in now.items() if isinstance(k, int) and t and k not in user}, want)
        kfid = bp.field(f[pfid], bp.KEYMAP_OFS)
        self.assertTrue(all(a & 0xfe == b & 0xfe for a, b in zip(f[kfid], self.orig[kfid])))
        self.assertEqual(f[kfid][2 + 122], self.orig[kfid][2 + 122])

    def assert_set_up(self, n, racing=None, typing=(), lost=()):
        """typing: the profiles that carry the typing setup of an earlier version; the rest are plain. lost: of those,
        the ones whose own assignments an earlier run lost (no copy from before): every key types."""
        layouts = {n: "standard", **({racing: "racing"} if racing else {})}
        self.assertEqual(self.kinds(), ["gamepad" if p in layouts else "typing" if p in typing else "plain"
                                        for p in range(1, 6)])
        for p, pfid in enumerate(PROFILE_FIDS, 1):
            if p in layouts:
                self.assert_layout_keys(p, layouts[p])
            elif p in lost:
                self.assertNotIn(None, [t for k, t in sends(self.dev.files, pfid, 9).items() if isinstance(k, int)])
            else:                                 # types in gamepad mode as it did before the tool
                self.assertEqual(sends(self.dev.files, pfid, self.dev.props[gamepad.P_GAMEPAD]),
                                 sends(self.orig, pfid, 0), p)
        self.assertEqual((self.pid, self.dev.props[gamepad.P_GAMEPAD]), (gamepad.PID_PAD, 9))
        self.assertEqual(gamepad.read_markers(self.store), {})
        self.assertEqual(self.dev.props[3], 1)
        where = f"Standard on profile {n} ({gamepad.fn_key(n)})" + (
            f" and Racing on profile {racing} ({gamepad.fn_key(racing)})" if racing else "")
        self.assertIn(f"; setup: set up ({where}", gamepad.cmd_status(None, self.store))

    def assert_back(self):
        """reset returns every file byte for byte, none of the tool's files, no marker, mode off."""
        msg = self.reset()
        self.assertTrue(msg.startswith("OK "), msg)
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.tool_files(), [])
        self.assertEqual(gamepad.read_markers(self.store), {})
        self.assertFalse(gamepad.host_left(self.store))
        self.assertEqual(self.pid, gamepad.PID_NORMAL)
        self.assertEqual(self.dev.props[3], 1)
        self.assertTrue(gamepad.cmd_status(None, self.store).endswith("; setup: not set up"))
        return msg

    def ok(self, msg, what=""):
        self.assertTrue(msg.startswith("OK"), f"{what}: {msg}")

    def verdict(self):
        return gamepad.cmd_status(None, self.store)

    def verdict_part(self):
        v = self.verdict()
        return v.split("; setup: ", 1)[1].split("; interrupted: ")[0].split("; warning: ")[0]

    def assert_written_ok(self, foreign=frozenset()):
        """Every file written is one of this tool's (bp.OWN, bp.POOL) or a profile's own profile, key-mapping or
        actuation file (the whitelist bp.Kb enforces), and none of `foreign`."""
        f, allowed = self.orig, set()
        for pfid in PROFILE_FIDS:
            allowed |= {pfid, bp.field(f[pfid], bp.KEYMAP_OFS), bp.field(f[pfid], bp.ACTUATION_OFS)}
        written = set(self.dev.written)
        self.assertEqual(sorted({x for x in written if not bp.owned(x) and x not in allowed} | (written & foreign)), [])

    def assert_files(self, found, pfid):
        """The keyboard holds the original dump, except that profile file pfid and every file it names are as in
        `found` (its copy as found), and no other file of this tool exists."""
        want = dict(self.orig)
        names = set(bp.profile_refs(found[pfid])) | {pfid}
        amap = bp.field(found[pfid], bp.AMAP_OFS)
        if amap in found:
            names |= {a for _k, acts in bp.parse_assignment_map(found[amap]) for _f, a, _o, _d in acts}
        want.update({f: found[f] for f in names if f in found})
        f = self.dev.files
        self.assertEqual(sorted(x for x in set(want) | set(f) if want.get(x) != f.get(x)), [])

    def unnamed(self):
        """Files of this tool on the keyboard that no profile names (a finished setup leaves none)."""
        f, named = self.dev.files, set()
        for pfid in bp.parse_profiles_list(f[15]):
            named |= set(bp.profile_refs(f[pfid]))
            amap = bp.field(f[pfid], bp.AMAP_OFS)
            if amap in f:
                named |= {a for _k, acts in bp.parse_assignment_map(f[amap]) for _fl, a, _o, _d in acts}
        return sorted(x for x in f if bp.owned(x) and x not in named)


class Setup(SetupBase):
    def test_from_nothing_set_up_then_reset(self):
        msg = self.setup(2)
        self.assertTrue(msg.startswith(
            f"OK Standard is now on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type as before. {WAY}. Details: "), msg)
        # S3: the d-pad (right Shift, right Alt, Menu, right Ctrl) takes the keys of 4 own arrow remaps on
        # profile 2; reset brings them back (assert_back)
        self.assertIn("layout standard.json (28 keys) on profile 2: 26 remap files (26 new, 0 shared), map 28126, kept 0 "
                      "of your assignments", msg)
        self.assertIn("analog keys at 0.2 mm", msg)
        self.assertTrue(msg.endswith("; gamepad mode on"), msg)
        self.assertEqual(self.cycles, [1])                        # off before: switched on once, at the end
        self.assert_set_up(2)
        self.assertTrue(self.assert_back().startswith(
            "OK Every profile this tool changed is back as it was. Gamepad mode is off, so the keyboard types "
            "normally. Details: "))
        self.assertEqual(self.cycles, [1, 0])                     # reset: off first

    def test_reset_from_nothing_and_twice(self):
        self.assertEqual(self.reset(), NOTHING)
        self.assertEqual(self.changed(), [])
        self.ok(self.setup(4))
        self.ok(self.reset())
        written = list(self.dev.written)
        self.assertEqual(self.reset(), NOTHING)
        self.assertEqual(self.dev.written, written)               # the second reset writes nothing
        self.assertEqual(self.changed(), [])

    def test_already_so_writes_nothing(self):
        self.ok(self.setup(2))
        written, cycles = list(self.dev.written), list(self.cycles)
        msg = self.setup(2)
        self.assertTrue(msg.startswith(f"OK Standard is already on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type "
                                       f"as before; nothing was changed. {WAY}."), msg)
        self.assertIn("profile 2 already carries layout standard.json", msg)
        self.assertEqual(self.dev.written, written)
        self.assertEqual(self.cycles, cycles)                     # mode on and nothing written: no cycle
        self.assert_back()

    def test_another_profile_was_the_gamepad(self):
        self.ok(self.setup(3))
        msg = self.setup(2)
        self.assertTrue(msg.startswith("OK Standard is now on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type as before."), msg)
        self.assertIn("profile 3 restored from", msg)            # the old gamepad back to its original first
        self.assertIn("backup of profile 2 in ", msg)             # N was never written: its backup is made now
        self.assertEqual(self.cycles, [1, 0, 1])                  # on, then one cycle for the second run
        self.assert_set_up(2)
        self.assert_back()

    def test_present_state_made_by_the_separate_steps(self):
        """A keyboard made by backup, apply, typing, on: setup sees it as set up; then another N."""
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 2, self.store))
        self.ok(self.typing())
        self.set_mode(1)
        # the earlier version's layout (one gamepad): set up as it is, until a press puts the new layouts on
        self.assertIn("; setup: needs gamepad.py setup again (profile 2 is a gamepad but not one of the profiles "
                      "chosen for the layouts)", gamepad.cmd_status(None, self.store))
        self.assertTrue(self.setup(5).startswith("OK Standard is now on profile 5 (Fn+T)"))
        self.assert_set_up(5, typing=(1, 3, 4))
        self.assert_back()

    def test_another_layout_of_this_tool_on_n_is_replaced(self):
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        self.ok(self.apply('{"w": "rt", "s": "lt"}', 2))
        msg = self.setup(2)
        self.assertTrue(msg.startswith("OK Standard is now on profile 2 (Fn+W)"), msg)
        self.assertIn("profile 2 restored from", msg)
        self.assertIn("layout standard.json (28 keys) on profile 2", msg)
        self.assert_set_up(2)
        self.assert_back()

    def test_changed_keymap_or_actuation_on_n_is_set_again(self):
        """Another program (Web Hub) changed the gamepad profile's key mapping, or put all of its actuation back to the
        original: not "already so". (One distance of the user's own is kept: ReviewLayouts4.test_l1_*.)"""
        for fid in (28013, 28015):                                         # w's bit 0 set again; the original file
            with self.subTest(fid=fid):
                self.ok(self.setup(2))
                f = self.dev.files
                good = f[fid]
                b = bytearray(good)
                b[2 + 26] |= 1
                f[fid] = bytes(b) if fid == 28013 else self.orig[fid]
                msg = self.setup(2)
                self.assertTrue(msg.startswith("OK Standard is now on profile 2 (Fn+W)"), msg)
                self.assertEqual(f[fid], good)
                self.assert_back()

    def test_restore_of_the_old_gamepad_stopped_at_its_deletes_is_finished(self):
        """The old gamepad's restore stopped after its profile write (marker "restore", profile plain): the
        rerun finishes the restore (its deletes) before typing, so no file of this tool is left unnamed."""
        self.ok(self.setup(3))
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_DELETE and f in bp.OWN)
        self.assertIn("stopped half-way while changing profile 3", self.setup(2))
        self.dev.heal()
        self.assertEqual([m["command"] for m in gamepad.read_markers(self.store).values()], ["restore"])
        self.ok(self.setup(2))
        self.assertEqual(self.unnamed(), [])
        self.assert_set_up(2)
        self.assert_back()

    def test_single_step_apply_finishing_an_interrupted_run_deletes_its_files(self):
        """apply stopped at its profile write (its remap files and map written, the pointer not moved); the same
        apply again takes free ids, so the first run's files are named by no profile: it deletes them."""
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28010)
        self.assertIn("stopped half-way", self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 2, self.store))
        self.dev.heal()
        self.assertNotEqual(self.unnamed(), [])
        msg = self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 2, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("unused files of this tool left by the interrupted run", msg)
        self.assertEqual(self.unnamed(), [])
        self.assertTrue(self.restore(2).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_reset_deletes_files_of_this_tool_no_profile_names(self):
        f = self.dev.files
        f[28140] = bp.remap_file(bp.R_GAMEPAD, 3)
        f[31100] = bp.remap_file(bp.R_KEYBOARD, 4)
        msg = self.reset()
        self.assertTrue(msg.startswith("OK Every profile this tool changed is back as it was."), msg)
        self.assertIn("deleted 2 unused files of this tool", msg)
        self.assertEqual(self.changed(), [])

    def test_mode_on_before_one_cycle_at_the_end(self):
        self.set_mode(1)
        self.cycles.clear()
        self.ok(self.setup(1))
        self.assertEqual(self.cycles, [0, 1])
        self.assert_set_up(1)

    def test_order_the_old_layout_back_first_the_new_one_last_then_the_mode(self):
        self.ok(self.setup(3))
        self.dev.written.clear()
        order = []
        real_set = self.set_mode

        def mark(v, store=None):
            order.append((v, len(self.dev.written)))
            return real_set(v, store)
        with mock.patch.object(gamepad, "set_mode", mark):
            self.ok(self.setup(2))
        w = self.dev.written
        self.assertLess(max(i for i, x in enumerate(w) if x == 28020), w.index(28010))   # 3 done before 2 changes
        self.assertEqual({28000, 28030, 28040} & set(w), set())   # profiles without a layout are not written
        self.assertEqual(order, [(0, 0), (1, len(w))])            # off before the first write, on after the last

    # ---- the four cases the panel's two actions must resolve or state (an earlier review)
    def test_case1_foreign_gamepad_profile_counts_as_set_up_and_is_named(self):
        f = self.dev.files
        f[28095] = bp.remap_file(bp.R_GAMEPAD, 0)
        f[28096] = bp.assignment_map([(4, 28095)])
        f[28030] = bp.profile_file(f[28030], 28096)
        self.orig = dict(f)
        self.assertEqual(self.verdict_part(), "not set up")
        msg = self.setup(2)
        self.assertTrue(msg.startswith(f"OK Standard is now on profile 2 (Fn+W), and profiles 1, 3 and 5 type as "
                                       f"before. {WAY}. Profile 4 was left as it is: it has gamepad "
                                       f"buttons that this tool did not make. Details: "), msg)
        self.assertEqual(self.verdict_part(), "set up (Standard on profile 2 (Fn+W); profile 4 keeps its own gamepad "
                                              "buttons)")
        self.assert_written_ok(foreign={28030, 28033, 28035, 28095, 28096})
        self.assertTrue(self.setup(2).startswith("OK Standard is already on profile 2"))
        self.assertTrue(self.assert_back().startswith("OK Every profile this tool changed is back as it was."))
        self.assert_written_ok(foreign={28030, 28033, 28035, 28095, 28096})

    def test_case2_two_gamepads_one_without_copy(self):
        """Profile 2 made the gamepad, its backups gone, then profile 3 made a gamepad with the single steps:
        "profiles 2 and 3 are all gamepads". One press makes 3 the gamepad and 2 type by itself, and says that it is
        not as it was (an earlier review M1); reset then puts 3 back and leaves 2 typing."""
        self.ok(self.setup(2))
        for d in gamepad.find_backups(self.store, 28010):
            shutil.rmtree(d)
        self.ok(gamepad.cmd_backup(None, 3, self.store))
        self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 3, self.store))
        # the user's choice (Standard on 2) holds: profile 3, a gamepad of the single steps, is not chosen
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profile 3 is a gamepad but not one of the "
                                              "profiles chosen for the layouts)")
        msg = self.setup(3)
        self.assertRegex(msg, r"^OK Standard is now on profile 3 \(Fn\+E\), and profiles 1, 4 and 5 type as before\. "
                         + re.escape(f"{WAY}. {WayBack.plain_text(None, 2)} Details: "))
        # the layout had taken the keys of 4 own arrow remaps and no copy from before is left: none to keep
        self.assertIn("kept 0 of your assignments", msg.split("profile 2: ")[1])
        self.assertEqual(self.unnamed(), [])                      # the old layout's files are deleted
        self.assert_set_up(3, lost=(2,))
        self.assert_written_ok()
        self.assertEqual(len([d for d in gamepad.find_backups(self.store, 28010) if gamepad.is_found(d)]), 1)
        self.assertTrue(self.setup(3).startswith("OK Standard is already on profile 3"))   # no second copy, no clause
        self.ok(self.reset())
        WayBack.assert_plain(self, 28010)
        self.assertEqual(self.verdict_part(), "not set up")
        self.assertEqual(self.reset(), NOTHING)
        self.ok(self.setup(5))                                    # and the press after it works from there
        self.assert_set_up(5, lost=(2,))
        self.assert_written_ok()

    def test_case2_picked_profile_without_copy_that_types(self):
        """The picked profile was made to type by the single step and its backup is gone: the layout goes over how
        it is now; keys the layout does not use get their own function back (the bits typing had cleared), so the
        profile ends as a setup from its original leaves it."""
        self.ok(self.setup(2))
        clean = {f: self.dev.files[f] for f in (28013, 28015)}   # key mapping and actuation of a setup from the original
        self.ok(self.reset())
        self.ok(self.typing(2))
        for d in gamepad.find_backups(self.store, 28010):
            shutil.rmtree(d)
        found = dict(self.dev.files)
        self.assertEqual(self.verdict_part(), "not set up (profile 2 keeps the typing setup this tool gave it earlier, "
                                              "as no copy from before is left)")
        msg = self.setup(2)
        self.assertRegex(msg, r"^OK Standard is now on profile 2 \(Fn\+W\), and profiles 1, 3, 4 and 5 type as before\. "
                         + re.escape(WAY) + r"\. This tool had changed profile 2 earlier without keeping a copy of "
                         r"it from before, so putting the keyboard back returns it only to how it was on ")
        self.assertEqual({f: self.dev.files[f] for f in clean}, clean)
        self.assert_set_up(2)
        self.assert_written_ok()
        self.assertTrue(self.reset().startswith("OK Profile 2 is back as it was on "))
        self.assert_files(found, 28010)
        self.assertEqual(self.verdict_part(), "not set up (profile 2 keeps the typing setup this tool gave it earlier, "
                                              "as no copy from before is left)")

    def stop_typing_at_keymap(self, mode="kill", times=1, cmd=bp.C_WBEGIN):
        """typing of profile 1 stopped at its key-mapping file (28003), then every backup of profile 1 deleted."""
        self.dev.fault(lambda c, f, s: c == cmd and f == 28003, mode, times)
        self.assertIn("stopped half-way", self.typing(1))
        self.dev.heal()
        for d in gamepad.find_backups(self.store, 28000):
            shutil.rmtree(d)

    def test_case3_interrupted_without_backup_whole_is_resolved_by_the_press(self):
        """typing of profile 1 stopped after its pointer moved (before its key mapping), its backup gone: the
        status asks for the button; one press deletes the record and takes profile 1 as it is now."""
        self.stop_typing_at_keymap()
        half = dict(self.dev.files)
        self.assertEqual(list(gamepad.read_markers(self.store)), [28000])
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (a change to the keyboard was interrupted)")
        msg = self.setup(2)
        self.assertRegex(msg, r"^OK Standard is now on profile 2 \(Fn\+W\), and profiles 1, 3, 4 and 5 type as before\. "
                         + re.escape(WAY) + r"\. This tool had changed profile 1 earlier without keeping a copy "
                         r"of it from before, so putting the keyboard back returns it only to how it was on ")
        self.assertIn("profile 1: no backup can put back the interrupted typing, so its record was deleted", msg)
        self.assert_set_up(2, typing=(1,))
        self.assert_written_ok()
        self.assertFalse(gamepad.host_left(self.store))
        self.assertTrue(self.reset().startswith("OK Profile 2 is back as it was. Profile 1 is back as "
                                                "it was on "))
        self.assert_files(half, 28000)
        self.assertEqual(self.verdict_part(), "not set up (profile 1 keeps the typing setup this tool gave it earlier, "
                                              "as no copy from before is left)")

    def test_case3_interrupted_without_backup_cut_short_is_named_for_good(self):
        """typing of profile 1 stopped part-way through its key mapping (the file cut short), its backup gone:
        one press deletes the record, leaves profile 1 and says so; reset leaves it too; the status names it as
        a fact, not as a reason to press."""
        self.stop_typing_at_keymap(mode="drop", times=None, cmd=bp.C_WCHUNK)
        self.assertLess(len(self.dev.files[28003]), len(self.orig[28003]))
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (a change to the keyboard was interrupted)")
        cut = dict(self.dev.files)
        msg = self.setup(2)
        self.assertTrue(msg.startswith(
            f"OK Standard is now on profile 2 (Fn+W), and profiles 3, 4 and 5 type as before. {WAY}. "
            f"Profile 1 was left as it is: an earlier change to it was interrupted and cut part of its settings short, "
            f"and no copy of it from before is left, so it could not be repaired. As far as this tool can tell, it now "
            f"types, also in gamepad mode; gamepad.py reset leaves it so. Details: "), msg)
        self.assertEqual(gamepad.read_markers(self.store), {})
        for f in (28000, 28003, 28005):
            self.assertEqual(self.dev.files[f], cut[f])
        self.assertEqual(self.verdict_part(), "set up (Standard on profile 2 (Fn+W); profile 1 could not be repaired "
                                              "after an interrupted change and stays as it is)")
        written = list(self.dev.written)
        self.assertIn("Standard is already on profile 2", self.setup(2))    # no loop: nothing left to do
        self.assertEqual(self.dev.written, written)
        msg = self.reset()
        self.assertTrue(msg.startswith(
            "FAIL Profile 2 is back as it was. Gamepad mode is off; whether profile 1 types could not be checked. "
            "Profile 1 was left as it is: an earlier change to it was interrupted and cut part of its settings short, "
            "and no copy of it from before is left, so it could not be repaired. As far as this tool can tell, it now "
            "types, also in gamepad mode. Details: "), msg)
        for f in (28000, 28003, 28005):
            self.assertEqual(self.dev.files[f], cut[f])
        self.assert_written_ok()
        self.assertEqual(self.verdict_part(), "not set up (profile 1 could not be repaired after an interrupted change "
                                              "and stays as it is)")

    def test_case4_profile_that_cannot_be_read(self):
        """A profile's map that does not answer: the status names it and says to replug; the press writes nothing
        and says the same; after the replug (the fault healed) the press works."""
        self.dev.fault(lambda c, f, s: c == bp.C_OPEN and f == 28050, "drop", None)       # profile 2's own map
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profile 2 could not be read; unplug and "
                                              "replug the keyboard first)")
        msg = self.setup(3)
        self.assertTrue(msg.startswith("FAIL Profile 2 could not be read, so nothing was changed; run the same command "
                                       "again, and if that does not help, unplug and replug the keyboard first. Details: "),
                        msg)
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.cycles, [])
        msg = self.reset()
        self.assertTrue(msg.startswith("FAIL Profile 2 could not be read, so no profile was put back; run gamepad.py "
                                       "reset again, and if that does not help, unplug and replug the keyboard first. "
                                       "Gamepad mode is off"), msg)
        self.assertEqual(self.changed(), [])
        self.assertIsNone(gamepad.read_run(self.store))           # neither changed anything
        self.dev.heal()
        self.ok(self.setup(3))
        self.assert_set_up(3)
        self.assert_back()

    def test_interrupted_then_finished_then_reset(self):
        self.dev.fault(tf.at_step(60))
        first = self.setup(2)
        self.assertIn("The setup stopped half-way while changing profile ", first)
        self.assertIn("; run the same command again to finish it, or run gamepad.py reset to put everything back.",
                      first)
        self.assertEqual(self.cycles, [])                         # mode not switched on after a stop
        self.dev.heal()
        self.assertIn("setup: needs gamepad.py setup again (a change to the keyboard was interrupted)",
                      gamepad.cmd_status(None, self.store))
        self.ok(self.setup(2))
        self.assert_set_up(2)
        self.assert_back()

    def test_busy_before_the_first_write_is_the_plain_busy_line(self):
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
            msg = self.setup(2)
        self.assertEqual(msg, "RAISED Busy: the keyboard is busy with another program (brave (pid 7) has it open); "
                              "close it and try again; nothing written")
        self.assertEqual(self.changed(), [])
        self.assertEqual(gamepad.read_markers(self.store), {})

    def test_cli(self):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(gamepad.osplat, "data_dir", lambda: self.store):
            self.assertEqual(gamepad.main(["gamepad.py", "setup", "--standard", "3", "--racing", "none"]), 0)
            self.assertEqual(gamepad.main(["gamepad.py", "reset"]), 0)
            self.assertFalse(os.path.exists(os.path.join(self.store, gamepad.DEST_FILE)))   # reset forgets the choice
            self.assertEqual(gamepad.main(["gamepad.py", "setup"]), 0)                     # the proposal: 3 and 4
            self.assertEqual(gamepad.main(["gamepad.py", "reset"]), 0)
            written = list(self.dev.written)
            for bad in (["--profile", "3"], ["--standard", "0", "--racing", "4"], ["--standard", "3", "--racing", "x"],
                        ["--standard", "3", "--racing"], ["layouts/racing.json"]):
                self.assertEqual(gamepad.main(["gamepad.py", "setup", *bad]), 2, bad)
            self.assertEqual(gamepad.main(["gamepad.py", "setup", "--standard", "3"]), 1)   # one without the other
            self.assertEqual(gamepad.main(["gamepad.py", "setup", "--racing", "4"]), 1)
            self.assertEqual(gamepad.main(["gamepad.py", "setup", "--standard", "3", "--racing", "3"]), 1)
            self.assertEqual(gamepad.main(["gamepad.py", "reset", "extra"]), 2)
            self.assertEqual(self.dev.written, written)                                    # none of them wrote
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("gamepad: OK Standard is now on profile 3 (Fn+E), and profiles 1, 2, 4 and 5 "
                                            "type as before. Switch profiles"), lines[0])
        self.assertTrue(lines[2].startswith("gamepad: OK Standard is now on profile 3 (Fn+E) and Racing is now on "
                                            "profile 4 (Fn+R), and profiles 1, 2 and 5 type as before."), lines[2])
        self.assertIn("gamepad: FAIL give --standard N and --racing M (M may be none) together, or neither", lines)
        self.assertIn("gamepad: FAIL standard and racing cannot both go on profile 3", lines)
        self.assertEqual(self.changed(), [])


def no_keymap(prof):
    """A profile file whose key-mapping field is empty."""
    b = bytearray(prof)
    b[bp.KEYMAP_OFS:bp.KEYMAP_OFS + 2] = bytes(2)
    return bytes(b)


class Review3(SetupBase):
    """An earlier review M1-M3, L1, L2, L3 (each failed before its fix)."""
    def assert_promise(self, before, first, n):
        """M1: with gamepad mode on, every profile that typed before the run still types, or is the gamepad of a
        finished run; the result states the mode as it is."""
        now = self.kinds()
        if self.pid == gamepad.PID_PAD:
            for p, w in enumerate(before, 1):
                if w == "typing":
                    want = ("typing", "gamepad") if p == n and first.startswith("OK") else ("typing",)
                    self.assertIn(now[p - 1], want, (p, now, first))
            self.assertNotIn("Gamepad mode is off", first)
        else:
            self.assertFalse(first.startswith("OK"), first)
            if not first.startswith("RAISED"):
                self.assertIn("Gamepad mode is off", first)

    def test_m1_refused_gamepad_profile_leaves_the_mode_off_and_says_so(self):
        self.ok(self.setup(2))
        before = self.kinds()
        with mock.patch.object(gamepad, "apply_one", side_effect=gamepad.Refused("planted: no free ids")):
            msg = self.setup(3)
        self.assertTrue(msg.startswith(
            "FAIL Profile 3 could not get Standard: this tool cannot change it safely; the details follow. "
            "Gamepad mode is off, so every profile types. Details: "), msg)
        self.assertEqual(self.pid, gamepad.PID_NORMAL)
        self.assertEqual(self.cycles, [1, 0])                     # off before the first write, not on again
        self.assert_promise(before, msg, 3)
        self.assertEqual(self.verdict_part(), "not set up")       # 2 is back as it was, 3 was not changed
        self.ok(self.setup(3))
        self.assert_set_up(3)
        self.assert_back()

    def walk_promise(self, mode):
        def run():
            self.fresh()
            self.ok(self.setup(2), "setup 2")
            before = self.kinds()
            self.dev.steps = 0
            return before
        run()
        self.ok(self.setup(3), "clean run")
        total = self.dev.steps
        self.assertGreater(total, 100)
        stride = SetupWalk.STRIDE
        for n in [n for n in range(1, total + 1) if n % stride == 0 or n <= 8 or n > total - 16]:
            with self.subTest(mode=mode, step=n, of=total):
                before = run()
                self.dev.fault(tf.at_step(n), mode)
                first = self.setup(3)
                self.dev.heal()
                self.assert_promise(before, first, 3)
                self.ok(self.setup(3), f"rerun after {first}")
                self.assert_set_up(3)
                self.ok(self.reset(), "reset")
                self.assertEqual(self.changed(), [])

    def fresh(self):
        tf.Walk.fresh(self)
        self.pid = gamepad.PID_NORMAL

    def test_m1_walk_setup_3_after_2_kill(self):
        with mock.patch.object(bp.Kb, "TIMEOUT", 0.001):
            self.walk_promise("kill")

    def test_m1_walk_setup_3_after_2_drop(self):
        with mock.patch.object(bp.Kb, "TIMEOUT", 0.001):
            self.walk_promise("drop")

    def test_m2_profile_without_key_mapping_file_is_left_alone(self):
        f = self.dev.files
        f[28030] = no_keymap(f[28030])
        self.orig = dict(f)
        self.assertEqual(self.verdict_part(), "not set up")
        self.ok(self.setup(2))                                    # nothing is to be changed on 4: not named
        self.assertEqual(self.verdict_part(), "set up (Standard on profile 2 (Fn+W))")
        msg = self.setup(4)
        self.assertTrue(msg.startswith("FAIL Profile 4 could not get Standard: it has no key-mapping file; choose another "
                                       "profile with --standard N --racing M. "), msg)
        self.assert_back()

    def test_m1_setup_writes_nothing_when_the_mode_does_not_switch_off(self):
        self.ok(self.setup(3))
        written, real = list(self.dev.written), self.set_mode
        with mock.patch.object(gamepad, "set_mode", lambda v, store=None: False if v == 0 else real(v, store)):
            msg = self.setup(2)
        self.assertTrue(msg.startswith("FAIL Gamepad mode did not switch off, so nothing was changed; it is still on; "
                                       "run the same command again. Details: "), msg)
        self.assertEqual(self.dev.written, written)
        self.assert_set_up(3)

    def late_holder(self):
        """Another program that opens the keyboard while it reconnects: not there at the first check."""
        seen = []
        return mock.patch.object(gamepad.osplat, "vendor_holders",
                                 lambda: ["brave (pid 7)"] if seen or seen.append(1) else [])

    def test_another_program_is_found_before_the_mode_is_touched(self):
        """setup and reset with another program at the keyboard (it is open, its packets arrive, or it left the
        writing mode): no reconnect, so "nothing written" holds for gamepad mode too."""
        self.ok(self.setup(3))
        written = list(self.dev.written)
        self.cycles.clear()
        for case, p in (("open", mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"])),
                        ("packets", mock.patch.object(bp.Kb, "listen", lambda k, seconds=None: 1)),
                        ("writing mode", mock.patch.dict(self.dev.props, {gamepad.P_MODE: 2}))):
            for run in (lambda: self.setup(2), self.reset):
                with self.subTest(case), p:
                    msg = run()
                    self.assertTrue(msg.startswith("RAISED Busy: the keyboard is "), msg)
                    self.assertTrue(msg.endswith("; nothing written"), msg)
                    self.assertEqual((self.dev.written, self.cycles, self.pid), (written, [], gamepad.PID_PAD))
        self.assert_set_up(3)
        self.assert_back()

    def cli_fails(self, *argv):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(gamepad.osplat, "data_dir", lambda: self.store):
            self.assertEqual(gamepad.main(["gamepad.py", *argv]), 1)
        return out.getvalue().strip()

    def test_a_stop_after_the_switch_off_says_that_the_mode_is_off(self):
        self.ok(self.setup(3))
        written = list(self.dev.written)
        with self.late_holder():
            msg = self.cli_fails("reset")
        self.assertEqual(msg, "gamepad: FAIL the keyboard is busy with another program (brave (pid 7) has it open); close "
                              "it and try again; no profile was changed, but gamepad mode is off now")
        self.assertEqual((self.dev.written, self.pid), (written, gamepad.PID_NORMAL))
        self.ok(self.setup(3))
        real = self.set_mode
        with self.late_holder(), mock.patch.object(gamepad, "set_mode", lambda v, store=None: not v and real(v, store)):
            msg = self.cli_fails("setup", "--standard", "2", "--racing", "none")     # the mode does not come back on
        self.assertTrue(msg.endswith("; no profile was changed, but gamepad mode is off now"), msg)
        self.assertEqual((self.dev.written, self.pid), (written, gamepad.PID_NORMAL))

    def switch_fault(self, fault):
        """The real mode switch on the fake keyboard; fault "lost": the SET is carried out and its answer lost, "gone":
        USB disappears with it, "unread": carried out, then property 0x011a gives no answer. -> the state to look at."""
        at, real = {"gone": False, "unread": False}, self.dev.write

        def write(p):
            if p[3] == bp.C_GET and p[4] | p[5] << 8 == gamepad.P_GAMEPAD and at["unread"]:
                return
            real(p)
            if p[3] == bp.C_SET and p[4] | p[5] << 8 == gamepad.P_GAMEPAD:
                self.pid = gamepad.PID_PAD if self.dev.props[gamepad.P_GAMEPAD] else gamepad.PID_NORMAL
                self.dev.out.pop()
                at[fault] = True
        for q in (mock.patch.object(gamepad, "set_mode", REAL_SET_MODE), mock.patch.object(self.dev, "write", write),
                  mock.patch.object(gamepad, "usb_pid", lambda: None if at["gone"] else self.pid),
                  mock.patch.object(gamepad, "wait_for", lambda want, timeout=20: gamepad.usb_pid() == want),
                  mock.patch.object(gamepad.time, "sleep")):
            q.start()
            self.addCleanup(q.stop)

    def renew(self):
        """A fresh fake keyboard without the fault, for the next case."""
        self.doCleanups()
        self.setUp()

    def test_f1_put_back_says_the_mode_it_reads_after_a_failed_switch(self):
        for fault, said in (("lost", "Gamepad mode is off now, but no profile was put back yet; run gamepad.py reset again."),
                            ("gone", "The keyboard is not found now, so no profile was put back. Plug it in, then run "
                                     "gamepad.py reset again.")):
            with self.subTest(fault):
                self.ok(self.setup(3))
                self.dev.written.clear()
                self.switch_fault(fault)
                msg, written = self.cli_fails("reset"), list(self.dev.written)
                self.renew()
                self.assertTrue(msg.startswith(f"gamepad: FAIL {said} Details: "), msg)
                self.assertEqual(written, [])

    def test_f2_f3_the_command_line_says_what_the_mode_is_after_a_failed_switch(self):
        gone = "FAIL the keyboard is not found now; plug it in, then run the same command again"
        for cmd, start, fault, said in (
                ("webhub", 1, "lost", "OK Now open Corsair's Web Hub page"), ("webhub", 1, "gone", gone),
                ("webhub", 1, "unread", "FAIL whether gamepad mode is off could not be confirmed; run the same command again"),
                ("off", 1, "lost", "OK pid=2b31 mode=normal"), ("off", 1, "gone", gone),
                ("toggle", 1, "lost", "OK pid=2b31 mode=normal"), ("toggle", 1, "gone", gone),
                ("on", 0, "lost", "OK pid=2b53 mode=gamepad"), ("on", 0, "gone", gone),
                ("on", 0, "unread", "FAIL gamepad mode is on, but whether the other keys type in it could not be checked; "
                                    "run the same command again")):
            with self.subTest(cmd=cmd, fault=fault):
                self.set_mode(start)
                self.switch_fault(fault)
                try:
                    msg = gamepad.run(gamepad.build_parser().parse_args([cmd]))
                except RuntimeError as e:
                    msg = f"RAISED {e}"
                finally:
                    self.renew()
                self.assertTrue(msg.startswith(said), msg)

    def test_f3_a_switch_that_did_not_land(self):
        """The keyboard drops the SET: the mode is as it was, in a plain sentence."""
        for cmd, start, said in (("off", 1, "gamepad mode did not switch off; it is still on"),
                                 ("on", 0, "gamepad mode did not switch on; it is off"),
                                 ("webhub", 1, "gamepad mode did not switch off, so Web Hub does not find the keyboard")):
            self.set_mode(start)
            with mock.patch.object(gamepad, "set_mode", side_effect=RuntimeError("SET 0x11a=0 failed: timeout")), \
                 mock.patch.object(gamepad, "wait_for", return_value=False):
                self.assertEqual(self.cli_fails(cmd), f"gamepad: FAIL {said}; run the same command again")
        with mock.patch.object(gamepad, "usb_pid", lambda: None):
            self.assertEqual(gamepad.mode_text(), "pid=None mode=unknown")

    def test_f4_another_program_only_when_one_was_found(self):
        self.set_mode(1)
        self.dev.dead = True                      # connected, answers nothing
        no_answer = "gamepad: FAIL the keyboard does not answer; unplug and replug it, then try again"
        with mock.patch.object(gamepad, "set_mode", REAL_SET_MODE):
            for cmd in ("setup", "reset", "status", "off", "on", "webhub", "backup"):
                self.assertEqual(self.cli_fails(cmd), no_answer, cmd)
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
            self.assertEqual(self.cli_fails("status"), "gamepad: FAIL " + gamepad.BUSY)

    def test_f5_the_program_in_the_way_of_the_game_mode_settings_is_named(self):
        self.ok(self.setup(3))
        ec = 0x00ec
        for found, who in ((mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]),
                            "Another program (brave) is using the keyboard."),
                           (mock.patch.object(bp.Kb, "listen", lambda k, seconds=None: 1),
                            "Another program is using the keyboard, for example Web Hub in a browser.")):
            self.set_mode(0)
            self.dev.props[ec] = 1
            with found:
                msg = self.setup(3)
            self.assertIn(f"while it is on. {who} Close it, then run gamepad.py setup again.", msg)
        self.dev.fault(lambda c, f, s: c == bp.C_SET and f == ec, "drop", None)      # no other program: as before
        self.assertIn("while it is on. Run gamepad.py setup again.", self.setup(3))

    def test_the_command_line_says_nothing_written_only_when_nothing_was(self):
        gone = gamepad.Refused("a map cannot be read; nothing written")
        with mock.patch.object(gamepad, "keymap_size", side_effect=gone):       # before any write
            self.assertEqual(self.cli_fails("reset"), f"gamepad: FAIL {gone}")
        self.ok(self.setup(3))
        self.set_mode(0)
        with mock.patch.object(gamepad, "typing_states", side_effect=gone):     # after the profiles went back
            self.assertEqual(self.cli_fails("reset"), "gamepad: FAIL a map cannot be read; the keyboard may be only partly "
                                                      "changed, run the same command again to finish it")

    def test_m1_busy_after_the_switch_off_puts_the_mode_back(self):
        self.ok(self.setup(3))
        written = list(self.dev.written)
        self.cycles.clear()
        with self.late_holder():
            msg = self.setup(2)
        self.assertTrue(msg.startswith("RAISED Busy: the keyboard is busy with another program"), msg)
        self.assertEqual((self.dev.written, self.cycles), (written, [0, 1]))
        self.assert_set_up(3)

    def test_m3_reset_writes_nothing_when_the_mode_stays_on(self):
        self.ok(self.setup(2))
        written = list(self.dev.written)
        real = self.set_mode

        def stuck(v, store=None):
            return False if v == 0 else real(v, store)
        with mock.patch.object(gamepad, "set_mode", stuck):
            msg = self.reset()
        self.assertTrue(msg.startswith(
            "FAIL Gamepad mode did not switch off, so no profile was put back: gamepad mode is still on and every "
            "profile is as it was; run gamepad.py reset again. Details: "), msg)
        self.assertEqual(self.dev.written, written)
        self.assertTrue(self.verdict_part().startswith("needs gamepad.py reset again (putting the keyboard back was"))
        self.ok(self.setup(2))                    # the other command instead: nothing to write, and the record goes
        self.assertEqual(self.dev.written, written)
        self.assert_set_up(2)
        self.assert_back()

    def test_l1_gamepad_profile_is_checked_before_the_first_write(self):
        self.ok(self.setup(3))
        written, cycles = list(self.dev.written), list(self.cycles)
        f = self.dev.files
        f[28010] = no_keymap(f[28010])
        msg = self.setup(2)
        self.assertTrue(msg.startswith("FAIL Profile 2 could not get Standard: it has no key-mapping file; choose "
                                       "another profile with --standard N --racing M. Nothing was changed, and gamepad "
                                       "mode is still on. Details: "), msg)
        self.assertEqual((self.dev.written, self.cycles), (written, cycles))

    def test_l1_unreadable_key_mapping_file_of_the_gamepad_profile(self):
        self.ok(self.setup(3))
        written, cycles = list(self.dev.written), list(self.cycles)
        self.dev.fault(lambda c, f, s: c == bp.C_OPEN and f == 28013, "drop", None)
        msg = self.setup(2)
        self.assertTrue(msg.startswith("FAIL Profile 2 could not get Standard: its settings could not be read; "
                                       "run the same command again, and if that does not help, unplug and replug the "
                                       "keyboard first. Nothing was changed, and gamepad mode is still on. Details: "), msg)
        self.assertEqual((self.dev.written, self.cycles), (written, cycles))
        self.dev.heal()
        self.ok(self.setup(2))
        self.assert_set_up(2)

    def test_l2_a_missing_file_is_not_a_replug(self):
        del self.dev.files[28050]                                 # profile 2's own map
        self.orig = dict(self.dev.files)
        note = "profile 2 names a file the keyboard does not have, so this tool cannot change it"
        self.assertEqual(self.verdict_part(), f"not set up ({note})")
        msg = self.setup(2)
        self.assertTrue(msg.startswith("FAIL Profile 2 could not get Standard: it names a file the keyboard does "
                                       "not have; choose another profile with --standard N --racing M. Nothing was "
                                       "changed, and gamepad mode is off. Details: "), msg)
        self.assertEqual((self.changed(), self.cycles), ([], []))
        msg = self.setup(3)
        self.assertTrue(msg.startswith(f"OK Standard is now on profile 3 (Fn+E), and profiles 1, 4 and 5 type as "
                                       f"before. {WAY}. Profile 2 was left as it is: it names a file the "
                                       f"keyboard does not have, so this tool cannot change it. Details: "), msg)
        self.assertEqual(self.verdict_part(), f"set up (Standard on profile 3 (Fn+E); {note})")
        self.ok(self.reset())
        self.assertEqual((self.changed(), self.pid), ([], gamepad.PID_NORMAL))
        self.assertEqual(self.verdict_part(), f"not set up ({note})")

    def test_l2_host_mode_of_another_program_is_not_an_interrupted_run(self):
        self.dev.props[3] = 2
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
            v = self.verdict()
        self.assertIn("another program is writing to it", v)
        self.assertNotIn("interrupted", v)

    def test_l3_a_copy_as_found_is_never_clean(self):
        self.assertFalse(gamepad.clean_backup({gamepad.AS_FOUND: True, "files": [{"id": 28000}],
                                               "assignment_map_fid": 28050}))
        self.assertTrue(gamepad.clean_backup({"files": [{"id": 28000}], "assignment_map_fid": 28050}))


class Destinations(SetupBase):
    """S4 of the design notes: the customization check (K1-K3, judged from each profile's original)
    and the proposal, on the fake keyboard holding a keyboard dump."""
    DUMP = {1: [], 2: ["keys", "keyoff"], 3: [], 4: [], 5: ["unknown"]}

    def proposal(self):
        with gamepad.Session() as k:
            return gamepad.proposal(k, gamepad.profile_ctx(k, 1)["plist"], self.store)

    def test_dump_2_has_key_settings_5_an_unknown_actuation_file_proposal_3_and_4(self):
        pr = self.proposal()
        self.assertEqual((pr["custom"], pr["free"], pr["standard"], pr["racing"], pr["source"], pr["on"]),
                         (self.DUMP, [3, 4], 3, 4, "proposal", {}))
        self.assertIn("; proposal: standard=3 racing=4; own key settings: 2 (key assignments, keys switched off), "
                      "5 (actuation file not known); 1 never proposed", self.verdict())
        self.assertIn("; layouts: none; ", self.verdict())

    def test_judged_from_the_originals_not_from_what_this_tool_wrote(self):
        self.earlier(2, None)                    # every profile changed by this tool: 2 a layout, the others typing
        self.assertEqual(self.proposal()["custom"], self.DUMP)
        for d in gamepad.find_backups(self.store, 28020):     # no copy from before: not known, never proposed
            shutil.rmtree(d)
        pr = self.proposal()
        self.assertEqual((pr["custom"][3], pr["standard"], pr["racing"]), (["nocopy"], 4, None))

    def repair_5(self):
        """A repaired keyboard: profile 5's primary slot named a lighting file (28044) and its secondary
        slot the real primary file (28045); now 24 -> 28045, 26 -> 28054, a copy of profile 4's secondary file."""
        f = self.dev.files
        prof = bytearray(f[28040])
        prof[24:26], prof[26:28] = (28045).to_bytes(2, "little"), (28054).to_bytes(2, "little")
        f[28040], f[28054] = bytes(prof), f[28036]
        return bytes(prof)

    def test_newest_backup_from_before_is_the_original_and_reset_keeps_the_repair(self):
        self.ok(gamepad.cmd_backup(os.path.join(self.store, "backup-old-p5"), 5, self.store))
        man = os.path.join(self.store, "backup-old-p5", "manifest.json")
        with open(man) as fh:
            m = json.load(fh)
        m["created"] = "2026-12-13T04:29:29+01:00"           # older than any backup taken now
        with open(man, "w") as fh:
            json.dump(m, fh)
        repaired = self.repair_5()
        self.ok(gamepad.cmd_backup(None, 5, self.store))       # the newest clean backup holds the repair
        self.assertEqual(self.proposal()["custom"][5], [])     # present files: the repair is the user's state
        self.ok(self.typing(5))
        self.assertEqual(self.proposal()["custom"][5], [])     # now judged from the newest backup from before
        self.ok(self.reset())
        self.assertEqual(self.dev.files[28040], repaired)      # reset writes back the newest original
        self.assertEqual(self.dev.files[28054], self.orig[28036])   # outside the tool's ranges: never deleted

    def test_kept_where_a_layout_already_is_and_the_users_choice(self):
        self.ok(gamepad.cmd_backup(None, 4, self.store))
        self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.layout_file("standard"), 4, self.store))
        pr = self.proposal()
        self.assertEqual((pr["on"], pr["standard"], pr["racing"]), ({4: "standard"}, 4, 3))
        self.assertIn("; layouts: standard=4 (Fn+R); ", self.verdict())
        with open(os.path.join(self.store, gamepad.DEST_FILE), "w") as fh:
            json.dump({"standard": 2, "racing": None}, fh)
        pr = self.proposal()
        self.assertEqual((pr["standard"], pr["racing"], pr["source"]), (2, None, "choice"))
        self.assertIn("proposal: standard=2 racing=none (your choice); ", self.verdict())
        for bad in ({"standard": 2, "racing": 2}, {"standard": True}, {"racing": 3}, [2, 3]):
            with open(os.path.join(self.store, gamepad.DEST_FILE), "w") as fh:
                json.dump(bad, fh)
            self.assertEqual(self.proposal()["source"], "proposal", bad)

    def test_one_free_and_none_free(self):
        f = self.dev.files
        km = bytearray(f[28033])
        km[2 + 4] &= ~1                           # profile 4: key a switched off
        f[28033] = bytes(km)
        pr = self.proposal()
        self.assertEqual((pr["custom"][4], pr["standard"], pr["racing"]), (["keyoff"], 3, None))
        act = bytearray(f[28025])
        act[5] = 30                               # profile 3: key a's primary actuation at 3.0 mm
        f[28025] = bytes(act)
        pr = self.proposal()
        self.assertEqual((pr["custom"][3], pr["free"], pr["standard"], pr["racing"]), (["actuation"], [], None, None))


class CustomOf(unittest.TestCase):
    """custom_of on the dump's profile 3 (never customized) with one setting changed at a time."""
    def setUp(self):
        tg.need_bk()
        self.files = {int(n[:-4]): tg.backup(n[:-4]) for n in os.listdir(tg.BK) if n[:-4].isdigit()}

    def custom(self, fid=None, data=None, left=False):
        files = dict(self.files)
        if fid:
            files[fid] = data
        return gamepad.custom_of(files, 28020, left)

    def changed(self, fid, i, v):
        d = bytearray(self.files[fid])
        d[i] = v
        return self.custom(fid, bytes(d))

    def test_each_setting(self):
        self.assertEqual(self.custom(), [])
        self.assertEqual(self.changed(28026, 5, 31), ["actuation"])          # secondary distance
        self.assertEqual(self.changed(28027, 4, 0), ["actuation"])           # primary reset flag
        self.assertEqual(self.changed(28028, 5, 28), ["actuation"])          # secondary reset distance
        self.assertEqual(self.changed(28029, 4, 1), ["actuation"])           # rapid trigger on for one key
        near = lambda names, d=2, had=True: self.custom(
            28025, bp.actuation_file(self.files[28025], [gamepad.KEYS[n] for n in names], d)[0], had)
        left = [*"wasdijkl", "capslock", "semicolon"]
        self.assertEqual(near(left), [])                                     # what a reset without a copy leaves (act_left)
        self.assertEqual(near(left, had=False), ["actuation"])               # no layout of this tool was there: the user's
        self.assertEqual(near([*left, "z"]), ["actuation"])
        self.assertEqual(near("wasd"), ["actuation"])
        self.assertEqual(near(left, 3), ["actuation"])
        self.assertEqual(self.changed(28029, 5, 0x14), [])                   # values behind a flag 0 do not count
        self.assertEqual(self.changed(28023, 2 + 4, 0x3f), [])               # other key-mapping bits do not count
        self.assertEqual(self.changed(28023, 2 + 4, 0x38), ["keyoff"])       # normal function off
        self.assertEqual(self.changed(28022, 2, 0x55), [])                  # lighting never counts
        short = bytearray(self.files[28025][:-3])
        short[2] -= 1
        self.assertEqual(self.custom(28025, bytes(short)), [])               # fewer entries: not a setting
        self.assertEqual(self.custom(28025, b"\xff\x7b\x02\x04"), ["unknown"])
        self.assertEqual(self.custom(28029, None), ["unknown"])              # missing file
        self.assertEqual(self.custom(28023, None), ["unread"])               # no key-mapping file


OLD_RACING = '{  "w": "rt", "s": "lt", "a": "ls_left", "d": "ls_right",  "space": "a", "enter": "a", "backspace": "b", "f": "x", "r": "y",  "q": "lb", "e": "rb", "tab": "back", "esc": "start",  "i": "rs_up", "k": "rs_down", "j": "rs_left", "l": "rs_right",  "1": "dpad_up", "2": "dpad_down", "3": "dpad_left", "4": "dpad_right",  "c": "ls_click", "v": "rs_click" }'     # layouts/racing.json of 0.2.0 (d-pad on 1-2-3-4)


def layouts_v1(store):
    """A folder with standard.json and racing.json of the first two-layout version (8883553): LT on left Shift, RB on
    E, L3 on left Ctrl."""
    old = os.path.join(store, "v1")
    os.makedirs(old, exist_ok=True)
    moved = {"capslock": "lshift", "o": "e", "x": "lctrl"}
    for name in gamepad.LAYOUT_NAMES:
        with open(gamepad.layout_file(name)) as fh:
            keys = {moved.get(k, k): c for k, c in json.load(fh).items() if k != "lalt"}
        assert [keys["lshift"], keys["e"], keys["lctrl"]] == ["lt", "rb", "ls_click"]
        with open(os.path.join(old, name + ".json"), "w") as fh:
            json.dump(keys, fh)
    return old


def layouts_v2(store):
    """A folder with standard.json and racing.json as they were before the Quick Access key (left Alt unbound)."""
    old = os.path.join(store, "v2")
    os.makedirs(old, exist_ok=True)
    for name in gamepad.LAYOUT_NAMES:
        with open(gamepad.layout_file(name)) as fh:
            keys = {k: c for k, c in json.load(fh).items() if k != "lalt"}
        assert len(keys) == 27
        with open(os.path.join(old, name + ".json"), "w") as fh:
            json.dump(keys, fh)
    return old


class QuickAccess(SetupBase):
    """The Quick Access key (2026-12-22): left Alt sends left Ctrl + 2 on both layout profiles."""
    LALT = 107

    def test_left_alt_sends_the_shortcut_and_reset_takes_it_off(self):
        self.ok(self.setup())
        f = self.dev.files
        fids = set()
        for pfid in (28020, 28030):
            self.assertEqual(sends(f, pfid, 9)[self.LALT], (bp.R_KEYBOARD, (0xE0, 0x1F)))
            fids |= {a[0][1] for key, a in bp.parse_assignment_map(f[bp.field(f[pfid], bp.AMAP_OFS)]) if key == self.LALT}
            act = f[pfid + 5]                     # not analog: its actuation distance stays
            pos = bp.actuation_entries(act)[self.LALT]
            self.assertEqual(act[pos], self.orig[pfid + 5][pos])
        self.assertEqual([f[x].hex() for x in fids], ["6e0701000000000002e01f"])     # one shared file, these bytes
        self.assert_set_up(3, 4)
        self.assert_back()

    def test_a_keyboard_set_up_before_it_is_upgraded_in_place(self):
        """Set up with the silent keys and value 9 but left Alt unbound (as an earlier version left it)."""
        old = layouts_v2(self.store)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.ok(self.setup())
            self.assertIsNone(sends(self.dev.files, 28020, 9)[self.LALT])
        self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again (profile 3 does not carry Standard "
                                                       "yet and profile 4 does not carry Racing yet"), self.verdict_part())
        self.assertIn("; proposal: standard=3 racing=4; ", self.verdict())
        self.ok(self.setup())
        self.assert_set_up(3, 4)
        self.assertEqual(self.unnamed(), [])
        self.assert_back()

    def test_the_layout_versions_know_the_one_it_replaces(self):
        old = layouts_v2(self.store)
        for name in gamepad.LAYOUT_NAMES:
            self.assertIn(dict(gamepad.load_layout(os.path.join(old, name + ".json"))), gamepad.versions(name)[1:])


class TwoLayouts(SetupBase):
    """S5 of the design notes: setup puts Standard and Racing on the proposed (or chosen) profiles."""
    def today(self):
        """A keyboard set up by 0.2.0: 0.2.0's racing layout on profile 2 (its own 4 arrow keys kept in
        the map), typing on 1, 3, 4, 5, gamepad mode on (made by 0.2.0's one action = backup, apply, typing)."""
        path = os.path.join(self.store, "racing-0.2.0.json")
        with open(path, "w") as fh:
            fh.write(OLD_RACING)
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        self.ok(self.run_cmd(gamepad.cmd_apply, path, 2, self.store))
        self.ok(self.typing())
        self.set_mode(1)
        self.cycles.clear()
        self.assertEqual(self.kinds(), ["typing", "gamepad", "typing", "typing", "typing"])
        return path

    def test_from_the_layouts_before_v2(self):
        """docs/decisions.md record 16: a keyboard set up with the first two-layout version (LT on left Shift, RB on
        E, L3 on left Ctrl) gets the new layouts on the same profiles by one press: Caps Lock (57) analog at 0.2 mm
        and sending LT, its own function off, the three old keys unbound and back at their own distance; reset puts back every file."""
        old = layouts_v1(self.store)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.earlier()
        K, f = gamepad.KEYS, self.dev.files

        def dist(fid, name):
            return f[fid][bp.actuation_entries(f[fid])[K[name]]]
        self.assertEqual([dist(28025, n) for n in ("lshift", "capslock")], [2, 20])
        self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again"), self.verdict_part())
        self.assertIn("; proposal: standard=3 racing=4; ", self.verdict())
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Standard is now on profile 3 (Fn+E) and Racing is now on profile 4 (Fn+R)"),
                        msg)
        self.assert_set_up(3, 4, typing=(1, 2, 5))
        for amap_of, act in ((28020, 28025), (28030, 28035)):
            sent = {}
            for key, acts in bp.parse_assignment_map(f[bp.field(f[amap_of], bp.AMAP_OFS)]):
                sent[key] = f[acts[0][1]]
            self.assertEqual(sent[K["capslock"]], bp.remap_file(bp.R_GAMEPAD, gamepad.CONTROLS["lt"]))
            self.assertEqual([n for n in ("lshift", "e", "lctrl") if K[n] in sent], [])
            self.assertEqual([dist(act, n) for n in ("lshift", "capslock")],
                             [20, gamepad.ANALOG_DISTANCE])
            km, km0 = f[amap_of + 3], self.orig[amap_of + 3]      # Caps Lock's own function is switched off
            self.assertEqual((km0[2 + K["capslock"]] & 1, km[2 + K["capslock"]] & 1), (1, 0))
        self.assertEqual(self.unnamed(), [])
        self.assertEqual(len([x for x in f if x in bp.OWN]), 28)
        self.assert_back()

    def test_from_todays_keyboard(self):
        self.today()
        self.assertIn("; layouts: none; proposal: standard=3 racing=4; ", self.verdict())
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profile 2 is a gamepad but not one of the "
                                              "profiles chosen for the layouts)")
        orig2 = gamepad.read_backup(gamepad.find_backups(self.store, 28010)[0], 2)[1]
        steps = []
        real = gamepad.restore_one

        def seen(k, ctx, man, files, *a):         # profile 2 is put back byte for byte before its typing setup
            out = real(k, ctx, man, files, *a)
            if ctx["profile"] == 2:
                steps.append({f: self.dev.files.get(f) for f in files} == files)
            return out
        with mock.patch.object(gamepad, "restore_one", seen):
            msg = self.setup()
        self.assertTrue(msg.startswith(
            f"OK Standard is now on profile 3 (Fn+E) and Racing is now on profile 4 (Fn+R), and profiles 1, 2 and 5 "
            f"type as before. {WAY}. Details: "), msg)
        self.assertEqual(steps, [True])
        self.assertIn("profile 2 restored from", msg)
        self.assertEqual(self.cycles, [0, 1])                     # off before the first write, on at the end
        self.assert_set_up(3, 4, typing=(1, 5))
        f = self.dev.files
        self.assertEqual(f[28015], orig2[28015])                  # profile 2's actuation: its original
        self.assertEqual(sorted(x for x in f if x in bp.OWN and x in self.unnamed()), [])
        self.assertEqual(len([x for x in f if x in bp.OWN]), 28)
        self.assertIn("; layouts: standard=3 (Fn+E) racing=4 (Fn+R); proposal: standard=3 racing=4; ", self.verdict())
        written = list(self.dev.written)
        msg = self.setup()                                        # a second press writes nothing
        self.assertTrue(msg.startswith("OK Standard is already on profile 3 (Fn+E) and Racing is already on profile 4"),
                        msg)
        self.assertEqual((self.dev.written, self.cycles), (written, [0, 1]))
        self.assert_back()
        for fid, data in orig2.items():                            # profile 2 byte for byte as in its original
            self.assertEqual(self.dev.files[fid], data, fid)

    # ---- S6: speed and progress
    def packets(self, fn):
        n = {"c": 0}
        real = self.dev.write

        def count(pk):
            n["c"] += 1
            return real(pk)
        with mock.patch.object(self.dev, "write", count):
            out = fn()
        return out, n["c"]

    def test_progress_steps_and_timing(self):
        self.today()
        calls = []
        o = gamepad.setup_run(None, self.store, lambda *a: calls.append(a))
        self.assertTrue(gamepad.setup_ok(o), gamepad.setup_sentence(o))
        self.assertEqual(calls, [(1, 2, "Reading the keyboard"),
                                 (2, 7, "Switching gamepad mode off (the keyboard reconnects)"),
                                 (3, 7, "Profile 2: putting your own settings back"),
                                 (4, 7, "Profile 3: writing Standard"), (5, 7, "Profile 4: writing Racing"),
                                 (6, 7, "Checking"), (7, 7, "Switching gamepad mode on")])
        self.assertEqual([x["text"] for x in o["steps"]], [c[2] for c in calls])
        self.assertTrue(all(isinstance(x["seconds"], float) and x["packets"] >= 0 for x in o["steps"]))
        self.assertGreater(o["steps"][3]["packets"], 100)          # writing Standard: 25 files and a map
        calls.clear()
        o = gamepad.setup_run(None, self.store, lambda *a: calls.append(a))
        self.assertEqual(calls, [(1, 2, "Reading the keyboard"), (2, 2, "Checking")])
        calls.clear()
        o = gamepad.reset_run(self.store, lambda *a: calls.append(a))
        self.assertEqual([c[2] for c in calls], ["Switching gamepad mode off (the keyboard reconnects)",
                                                 "Reading the keyboard"] + [f"Profile {p}: putting it back" for p in
                                                                            (1, 3, 4, 5)] +
                         ["Deleting files of this tool no profile uses"])
        self.assertEqual({c[1] for c in calls}, {4, 7})            # the total is known after the reads
        self.assertEqual(calls[-1][:2], (7, 7))
        self.assertEqual(self.changed(), [])

    def test_a_set_up_keyboard_costs_a_few_hundred_packets_and_writes_nothing(self):
        # before S6 the same press sent 5072 packets (about 4.4 s at 0.86 ms a packet on the keyboard)
        self.ok(self.setup())
        written, cycles = list(self.dev.written), list(self.cycles)
        msg, n = self.packets(self.setup)
        self.assertTrue(msg.startswith("OK Standard is already on profile 3"), msg)
        self.assertLess(n, 800)
        self.assertEqual((self.dev.written, self.cycles), (written, cycles))
        _s, n = self.packets(lambda: gamepad.cmd_status(None, self.store))
        # 782: it makes the press's own checks, so that "set up" means a press writes nothing (it was 437 before M2 and
        # L1 of an earlier review)
        self.assertLess(n, 800)

    def test_a_profile_already_so_is_skipped_but_a_changed_one_is_written_again(self):
        self.earlier()
        f = self.dev.files
        km = bytearray(f[28003])
        km[2 + 4] |= 1                             # profile 1: key a's own function on again (another program)
        f[28003] = bytes(km)
        calls = []
        o = gamepad.setup_run(None, self.store, lambda *a: calls.append(a[2]))
        self.assertIn("Profile 1: setting up typing", calls)
        self.assertNotIn("Profile 5: setting up typing", calls)
        self.assertTrue(gamepad.setup_ok(o))
        self.assertEqual(f[28003][2 + 4] & 1, 0)
        self.assert_back()

    def test_timing_flag(self):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(gamepad.osplat, "data_dir", lambda: self.store):
            self.assertEqual(gamepad.main(["gamepad.py", "setup", "--timing"]), 0)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("gamepad: OK Standard is now on profile 3"), lines[0])
        self.assertRegex(lines[1], r"^  step 1/\d Reading the keyboard: \d+\.\d+ s, \d+ packets$")
        self.assertRegex(lines[-1], r"^  total: \d+\.\d+ s, \d+ packets$")
        self.assertEqual(len(lines), 1 + 5 + 1)           # Reading, profiles 3, 4, Checking, mode on

    def test_changed_destination(self):
        self.ok(self.setup())
        msg = self.setup(5, 3)                                     # the user's choice: Standard on 5, Racing on 3
        self.assertTrue(msg.startswith("OK Standard is now on profile 5 (Fn+T) and Racing is now on profile 3 (Fn+E), "
                                       "and profiles 1, 2 and 4 type as before."), msg)
        self.assert_set_up(5, 3)
        self.assertIn("proposal: standard=5 racing=3 (your choice); ", self.verdict())
        self.assertEqual(len([x for x in self.dev.files if x in bp.OWN]), 28)
        self.assertEqual(self.unnamed(), [])
        self.assert_back()
        self.assertFalse(os.path.exists(os.path.join(self.store, gamepad.DEST_FILE)))
        # Racing where it was; profile 5 has an actuation file that is not known: Standard on the next free one
        self.assertIn("proposal: standard=4 racing=3; ", self.verdict())

    def test_one_free_profile(self):
        f = self.dev.files
        km = bytearray(f[28033])
        km[2 + 4] &= ~1                           # profile 4: the user switched key a off
        f[28033] = bytes(km)
        self.orig = dict(f)
        msg = self.setup()
        self.assertTrue(msg.startswith(f"OK Standard is now on profile 3 (Fn+E), and profiles 1, 2, 4 and 5 type as "
                                       f"before. Racing has no free profile; choose where they go: gamepad.py setup "
                                       f"--standard N --racing M (M may be none). {WAY}. Details: "), msg)
        self.assert_set_up(3)
        self.assert_back()

    def test_no_free_profile_writes_nothing(self):
        f = self.dev.files
        for km in (28023, 28033):
            b = bytearray(f[km])
            b[2 + 4] &= ~1
            f[km] = bytes(b)
        self.orig = dict(f)
        msg = self.setup()
        self.assertEqual(msg, "FAIL Every profile from 2 to 5 carries your own key settings, so nothing was changed; "
                              "choose where they go: gamepad.py setup --standard N --racing M (M may be none). A profile "
                              "you choose is saved first and comes back with gamepad.py reset.")
        self.assertEqual((self.changed(), self.cycles), ([], []))
        self.ok(self.setup(2, 4))                                 # chosen anyway: saved first, back with reset
        self.assert_set_up(2, 4)
        self.assert_back()

    def test_bad_choice_is_refused_before_anything(self):
        for bad, part in (({"standard": 0, "racing": 3}, "standard: the profile must be a number from 1 to 5"),
                          ({"standard": 2, "racing": "3"}, "racing: the profile must be a number from 1 to 5 or none"),
                          ({"standard": None, "racing": 3}, "standard: the profile must be"),
                          ({"standard": 3, "racing": 3}, "cannot both go on profile 3"),
                          ({"standard": True, "racing": None}, "standard: the profile must be"),
                          ({"profile": 2}, "the choice must name standard and racing")):
            with self.subTest(bad=bad):
                msg = self.run_cmd(gamepad.cmd_setup, bad, self.store)
                self.assertIn(part, msg)
                self.assertTrue(msg.startswith("RAISED Refused"), msg)
        self.assertEqual((self.changed(), self.cycles), ([], []))
        self.assertFalse(os.path.exists(os.path.join(self.store, gamepad.DEST_FILE)))


class Verdict(unittest.TestCase):
    def test_states(self):
        S2 = {2: "standard"}

        def v(pad_on, kinds, interrupted=False, kept=(), dest=S2, on=S2):
            return gamepad.setup_verdict(pad_on, kinds, interrupted, kept, dest, on)
        T, G = "typing", "gamepad"
        self.assertEqual(v(True, [T, G, T, T, T]), ("set up", S2, "", ""))
        self.assertEqual(v(False, ["plain"] * 5), ("not set up", None, "", ""))
        self.assertEqual(v(True, ["plain", "foreign", "plain", "plain", "plain"]), ("not set up", None, "", ""))
        again = "needs the button again"
        self.assertEqual(v(False, [T, G, T, T, T]), (again, S2, "gamepad mode is off", ""))
        self.assertEqual(v(True, [T, G, T, T, T], True), (again, S2, "a change to the keyboard was interrupted", ""))
        self.assertEqual(v(True, [T] * 5), (again, S2, "profile 2 does not carry Standard yet", ""))
        self.assertEqual(v(True, [T] * 5, dest={}),
                         (again, None, "every profile from 2 to 5 carries your own key settings", ""))
        self.assertEqual(v(True, [G, G, T, T, T]),
                         (again, S2, "profile 1 is a gamepad but not one of the profiles chosen for the layouts", ""))
        self.assertEqual(v(True, [T, G, "unknown", T, T]), (again, S2, "profile 3 could not be read", ""))
        self.assertEqual(v(True, ["plain", G, T, "foreign", T]),
                         ("set up", S2, "", "profile 4 keeps its own gamepad buttons"))
        # step 2: only value 9 lets the profiles without a layout type; any other value, or none read, asks for the button
        for value, why in ((1, "your other profiles do not type in gamepad mode yet"),
                           (None, "the gamepad mode setting could not be read")):
            self.assertEqual(gamepad.setup_verdict(True, ["plain", G, T, T, T], dest=S2, on=S2, value=value),
                             (again, S2, why, ""))
        self.assertEqual(gamepad.setup_verdict(False, ["plain", G, T, T, T], dest=S2, on=S2, value=0),
                         (again, S2, "gamepad mode is off", ""))
        self.assertEqual(v(False, ["plain"] * 5, True), (again, S2, "a change to the keyboard was interrupted", ""))
        # case 1: the user's own gamepad buttons are not a reason to press
        self.assertEqual(v(True, [T, G, "foreign", "foreign", T]),
                         ("set up", S2, "", "profiles 3 and 4 keep their own gamepad buttons"))
        # case 3: cut short, no copy: a fact in every state, never counted
        self.assertEqual(v(True, ["plain", G, T, T, T], kept=["damaged"]),
                         ("set up", S2, "", "profile 1 could not be repaired after an interrupted change and stays as it is"))
        self.assertEqual(v(False, [T, "plain", "plain", "plain", "plain"], kept=["damaged"]),
                         ("not set up", None, "", "profile 1 could not be repaired after an interrupted change and "
                                                  "stays as it is"))
        # case 2 after reset: only what an earlier run left that nothing can put back further (a typing setup; a layout
        # without a copy is taken off by reset, so with the mode off it is a setup to finish)
        self.assertEqual(v(False, ["plain", T, "plain", "plain", "plain"], kept=[None, "found"], on={}),
                         ("not set up", None, "", "profile 2 keeps the typing setup this tool gave it earlier, as no "
                                                  "copy from before is left"))
        self.assertEqual(v(False, ["plain", G, "plain", "plain", "plain"], kept=[None, "found"]),
                         (again, S2, "gamepad mode is off", ""))
        # an earlier review L1: a profile with every key off is never "set up" nor "not set up"
        for on, kinds in ((True, ["plain", G, "plain", "plain", "plain"]), (False, ["plain", G, "plain", "plain", "plain"])):
            self.assertEqual(v(on, kinds, kept=[None, None, "silent"]),
                             (again, S2, "every key of profile 3 is switched off", ""))
        self.assertEqual(v(False, ["plain"] * 5, kept=[None, None, "silent"])[0], again)
        self.assertEqual(v(False, [T, G, T, T, T], kept=[None, "found"]), (again, S2, "gamepad mode is off", ""))
        self.assertEqual(v(True, [T, G, T, T, T], kept=["found"] * 5), ("set up", S2, "", ""))
        # S5: two destinations; an older layout of this tool (not the shipped content) is not "set up"
        D = {3: "standard", 4: "racing"}
        self.assertEqual(v(True, [T, T, G, G, T], dest=D, on=D), ("set up", D, "", ""))
        self.assertEqual(v(True, [T, T, G, G, T], dest=D, on={3: "standard"}),
                         (again, D, "profile 4 does not carry Racing yet", ""))
        self.assertEqual(v(True, [T, G, T, T, T], dest=D, on={}),
                         (again, D, "profile 2 is a gamepad but not one of the profiles chosen for the layouts", ""))
        self.assertEqual(v(True, [T, G, G, T, T], dest=None, on={3: "racing"}), ("set up", {2: None, 3: "racing"}, "", ""))
        self.assertEqual(gamepad.verdict_text(v(True, [T, T, G, G, T], dest=D, on=D)),
                         "set up (Standard on profile 3 (Fn+E) and Racing on profile 4 (Fn+R))")
        self.assertEqual(gamepad.verdict_text(v(True, [T, G, "unknown", T, T])),
                         "needs gamepad.py setup again (profile 3 could not be read; unplug and replug the keyboard first)")


class PadFlag(SetupBase):
    """Steps 2 to 4 of the design notes: gamepad mode is value 9, profiles without a layout are left
    alone, the keys of a layout profile without an assignment do nothing; Web Hub."""
    LAYOUT_FILES = {28020, 28023, 28025, 28030, 28033, 28035}     # profiles 3 and 4: profile, key mapping, actuation

    def test_fresh_keyboard_only_the_layout_profiles_are_written(self):
        self.ok(self.setup())
        self.assertEqual({x for x in self.dev.written if x not in bp.OWN}, self.LAYOUT_FILES)
        self.assert_set_up(3, 4)                  # the others send what they sent; the loose keys of 3 and 4 nothing
        self.assertNotEqual(sends(self.dev.files, 28000, 1), sends(self.orig, 28000, 0))    # the model knows the flag
        self.assert_back()

    def test_upgrade_from_an_earlier_version_writes_no_typing_profile(self):
        self.earlier()
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profiles 3 and 4 are missing part of their "
                                              "setup)")
        self.assertIsNotNone(sends(self.dev.files, 28020, 9)[ReviewLayouts.Z])            # it would type at value 9
        self.ok(self.setup())
        self.assertEqual({x for x in self.dev.written if x not in bp.OWN}, self.LAYOUT_FILES)
        self.assertEqual(self.cycles, [0, 1])
        self.assert_set_up(3, 4, typing=(1, 2, 5))
        self.assert_back()

    def test_value_1_with_all_in_place_is_one_press_without_a_write(self):
        self.ok(self.setup())
        self.dev.props[gamepad.P_GAMEPAD] = 1                     # an earlier version, or the flag was lost
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (your other profiles do not type "
                                              "in gamepad mode yet)")
        self.assertIn(" value=1 ", self.verdict())
        self.assertIn("; warning: gamepad mode is on without the setting that keeps other keys typing, so the active "
                      "profile 1 types nothing; run: gamepad.py setup", self.verdict())
        self.dev.written.clear()
        self.cycles.clear()
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Gamepad mode is on again. The gamepad layouts are where they were. Details: "), msg)
        self.assertEqual((self.dev.written, self.cycles), ([], [1]))
        self.assert_set_up(3, 4)
        self.assertNotIn("warning", self.verdict())

    def test_own_key_settings_and_a_moved_layout(self):
        self.ok(self.setup(2, 4))                 # over the user's own assignments on 2; then away from it
        self.ok(self.setup(5, 3))
        self.assert_set_up(5, 3)
        self.assertEqual([x for x in self.dev.files if x in bp.POOL], [])     # no typing setup was made
        self.assert_back()

    def test_a_kept_assignment_of_the_user_still_works_on_a_layout_profile(self):
        f, z = self.dev.files, ReviewLayouts.Z
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        f[28061] = bp.assignment_map([(z, 28060)])
        f[28020] = bp.profile_file(f[28020], 28061)
        km = bytearray(f[28023])
        km[2 + z] &= ~1
        f[28023] = bytes(km)
        self.orig = dict(f)
        self.ok(self.setup(3))
        self.assertEqual(sends(f, 28020, 9)[z], (bp.R_KEYBOARD, 0x29))
        self.assert_set_up(3)
        self.assert_back()

    def test_loose_keys_leave_the_fn_key_alone(self):
        km = self.orig[28023]
        loose = gamepad.loose_keys(km, [(4, [(0, 28100, 0x41, 0)]), (5, [(1, 28100, 0x41, 0)])])
        self.assertNotIn(4, loose)
        self.assertIn(5, loose)                   # only its Fn action is assigned
        self.assertNotIn(122, loose)
        self.assertTrue(km[2 + 122])              # the Fn key is in the file: left out on purpose

    def test_every_layout_found_and_the_mode_off_a_press_still_switches_it_on(self):
        """Without originals too the keyboard is set up but for the mode; the press switches it on."""
        self.ok(self.setup(3, 4))
        for fid in (28020, 28030):
            for d in gamepad.find_backups(self.store, fid):
                shutil.rmtree(d)
        self.set_mode(0)
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (gamepad mode is off)")
        self.ok(self.setup())
        self.assert_set_up(3, 4)

    def test_a_mode_that_does_not_come_on_or_cannot_be_checked_is_said(self):
        for pid, text in ((gamepad.PID_NORMAL, "Gamepad mode did not switch on; run the same command again."),
                          (gamepad.PID_PAD, "Gamepad mode is on, but whether the other keys type in it could not be "
                                            "checked; run the same command again.")):
            def fails(v, store=None):
                self.set_mode(v)
                if v:
                    self.pid = pid
                return not v
            with self.subTest(pid=pid), mock.patch.object(gamepad, "set_mode", fails):
                msg = self.setup()
                self.assertTrue(msg.startswith("FAIL Standard is "), msg)
                self.assertIn(text, msg)
                self.set_mode(0)

    # ---- set_mode itself, on a keyboard that re-enumerates (usb_pid follows property 0x011a)
    def mode_device(self, keep=lambda v: v):
        sent, real = [], self.dev.do

        def do(p, cmd, fid):
            if cmd == bp.C_SET and fid == gamepad.P_GAMEPAD:
                sent.append(p[6])
                p = bytes(p[:6]) + bytes([keep(p[6])]) + bytes(p[7:])
            real(p, cmd, fid)
        self.dev.do = do
        pid = lambda: gamepad.PID_PAD if self.dev.props[gamepad.P_GAMEPAD] & 1 else gamepad.PID_NORMAL
        for q in (mock.patch.object(gamepad, "set_mode", REAL_SET_MODE), mock.patch.object(gamepad, "usb_pid", pid),
                  mock.patch.object(gamepad, "wait_for", lambda want, timeout=20: pid() == want),
                  mock.patch.object(gamepad.osplat, "data_dir", lambda: self.store)):
            q.start()
            self.addCleanup(q.stop)
        return sent

    def test_on_sends_9_and_reads_it_back(self):
        sent = self.mode_device()
        self.assertEqual(gamepad.cmd_onoff(1), "OK pid=2b53 mode=gamepad")
        self.assertEqual((sent, self.dev.props[gamepad.P_GAMEPAD]), ([9], 9))
        self.assertTrue(gamepad.cmd_toggle().startswith("OK pid=2b31"))
        self.assertTrue(gamepad.cmd_toggle().startswith("OK pid=2b53"))
        self.assertEqual(sent, [9, 0, 9])

    def test_on_from_value_1(self):
        sent = self.mode_device()
        self.dev.props[gamepad.P_GAMEPAD] = 1
        self.ok(gamepad.cmd_onoff(1))
        self.assertEqual((sent, self.dev.props[gamepad.P_GAMEPAD]), ([9], 9))

    def test_a_firmware_that_drops_the_flag_ends_with_the_mode_off(self):
        sent = self.mode_device(lambda v: v & 1)
        self.assertEqual(gamepad.cmd_onoff(1), "FAIL pid=2b31 mode=normal")
        self.assertEqual((sent, self.dev.props[gamepad.P_GAMEPAD]), ([9, 0], 0))
        self.assertIn("Gamepad mode did not switch on", self.setup())

    def test_no_answer_to_the_read_back_sends_nothing_more(self):
        sent = self.mode_device()
        self.dev.fault(lambda c, f, s: c == bp.C_GET and f == gamepad.P_GAMEPAD, "drop", None)
        self.assertEqual(gamepad.cmd_onoff(1), "FAIL pid=2b53 mode=gamepad")
        self.assertEqual(sent, [9])
        self.assertIn(" value=unknown ", self.verdict())

    def test_a_cycle_after_a_single_step_ends_at_9(self):
        sent = self.mode_device()
        self.dev.props[gamepad.P_GAMEPAD] = 1
        self.assertTrue(self.typing(1).endswith(", gamepad mode cycled"))
        self.assertEqual((sent, self.dev.props[gamepad.P_GAMEPAD]), ([0, 9], 9))

    def test_web_hub_switches_the_mode_off_and_setup_comes_back_without_a_write(self):
        sent = self.mode_device()
        self.ok(self.setup())
        self.dev.written.clear()
        code = gamepad.main(["gamepad.py", "webhub"])
        self.assertEqual((code, sent, self.dev.props[gamepad.P_GAMEPAD]), (0, [9, 0], 0))
        self.assertTrue(gamepad.cmd_webhub().startswith("OK Now open Corsair's Web Hub page (https://www.corsair.com/web-hub) in Chrome, "))
        self.assertEqual(sent, [9, 0])                            # off already: nothing is sent
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (gamepad mode is off)")
        msg = self.setup()                        # nothing moved: it does not say "is now on"
        self.assertTrue(msg.startswith("OK Gamepad mode is on again. The gamepad layouts are where they were. Details: "), msg)
        self.assertEqual((sent, self.dev.written), ([9, 0, 9], []))
        self.assertIn("nothing was changed", self.setup())
        self.ok(gamepad.cmd_webhub())
        with mock.patch.object(gamepad, "set_mode", lambda v, store=None: False):
            self.assertTrue(self.setup().startswith(f"FAIL Standard is on profile 3 (Fn+E) and Racing is on profile 4 "
                                                    f"(Fn+R), and profiles 1, 2 and 5 type as before. {WAY}. Gamepad mode "
                                                    f"did not switch on;"))
        self.ok(self.setup())
        with mock.patch.object(gamepad, "set_mode", lambda v, store=None: False):
            self.assertTrue(gamepad.cmd_webhub().startswith("FAIL gamepad mode does not read as off after the switch ("))
        with mock.patch.object(gamepad, "usb_pid", lambda: None):
            self.assertTrue(gamepad.cmd_webhub().startswith("FAIL keyboard not found"))


class Lighting(SetupBase):
    """The user's hand-made lighting, changed after this tool's backup was taken, survives every way back: no lighting
    list or effect file is ever written or deleted, and the profile file keeps the keyboard's lighting list id (offset
    12). Two forms of the change: the list's content (as on a keyboard with own lighting, with effect files 28150-28152
    outside this tool's ranges), and a list with another id."""
    LIST = 28070                                  # the other list id, as Web Hub could take it

    def relight(self, *ps, new_id=False, effects=(28150, 28151, 28152)):
        """New lighting on these profiles; self.want: every lighting file as the user left it."""
        f = self.dev.files
        for n, fid in enumerate(effects):
            f[fid] = bytes([0xA2, 0x09, 2, 4 + n, 0, 0, 0, 1, 4])
        for p in ps:
            pfid = PROFILE_FIDS[p - 1]
            lid = self.LIST + p if new_id else bp.field(f[pfid], 12)
            f[lid] = bytes([0x69, 0x6C, len(effects), 0]) + b"".join(
                bytes([8, 0]) + e.to_bytes(2, "little") for e in effects)
            f[pfid] = f[pfid][:12] + lid.to_bytes(2, "little") + f[pfid][14:]
        lit = set(effects)
        for pfid in PROFILE_FIDS:
            lid = bp.field(f[pfid], 12)
            lit |= {lid} | {int.from_bytes(f[lid][i:i + 2], "little") for i in range(6, len(f[lid]), 4)}
        self.want = {x: f[x] for x in lit}
        self.lists = [bp.field(f[pfid], 12) for pfid in PROFILE_FIDS]
        self.dev.written.clear()

    def assert_lighting(self):
        f = self.dev.files
        self.assertEqual([bp.field(f[pfid], 12) for pfid in PROFILE_FIDS], self.lists)
        self.assertEqual({x: f.get(x) for x in self.want}, self.want)
        self.assertEqual(set(self.dev.written) & set(self.want), set())

    def assert_only_lighting_differs(self):
        """Every other byte of the keyboard as in the dump, and none of this tool's files."""
        f = self.dev.files
        self.assert_lighting()
        for pfid in PROFILE_FIDS:
            self.assertEqual(f[pfid][:12] + f[pfid][14:], self.orig[pfid][:12] + self.orig[pfid][14:])
        self.assertEqual([x for x in self.changed() if x not in PROFILE_FIDS and x not in self.want], [])

    def fresh(self):
        """The dump again, with an empty data folder."""
        self.lose()
        self.dev.files.clear()
        self.dev.files.update(self.orig)
        self.set_mode(0)

    def lose(self):
        shutil.rmtree(self.store)
        os.makedirs(self.store)

    def both(self, run):
        for new_id in (False, True):
            with self.subTest(new_id=new_id):
                self.fresh()
                run(new_id)

    def test_reset(self):
        def run(new_id):
            self.ok(self.setup())
            self.relight(1, 2, 3, 4, new_id=new_id)
            self.ok(self.reset())
            self.assert_only_lighting_differs()
        self.both(run)

    def test_reset_of_the_earlier_typing_setup(self):
        def run(new_id):
            self.earlier()
            self.relight(1, 2, 3, new_id=new_id)
            self.ok(self.reset())
            self.assert_only_lighting_differs()
        self.both(run)

    def test_reset_to_a_copy_as_found(self):
        def run(new_id):
            self.ok(self.typing(3))
            self.lose()                           # changed by this tool, no copy from before: a copy as found is made
            self.ok(self.setup(3))
            self.relight(3, new_id=new_id)
            msg = self.reset()
            self.ok(msg)
            self.assertIn("Profile 3 is back as it was on ", msg)
            self.assert_lighting()
            self.dev.written.clear()
            self.ok(self.reset())                 # as its copy apart from the lighting: nothing is written
            self.assertEqual(self.dev.written, [])
        self.both(run)

    def test_reset_without_any_copy(self):
        def run(new_id):
            self.ok(self.setup())
            self.lose()
            self.relight(1, 2, 3, 4, new_id=new_id)
            self.ok(self.reset())
            self.assert_lighting()
        self.both(run)

    def test_reset_of_an_interrupted_run(self):
        def run(new_id):
            self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28033)      # Racing: at its key-mapping file
            self.assertIn("stopped half-way", self.setup())
            self.dev.heal()
            self.assertIn(28030, gamepad.read_markers(self.store))
            self.relight(3, 4, new_id=new_id)
            self.ok(self.reset())
            self.assert_only_lighting_differs()
        self.both(run)

    def test_setup_that_moves_and_removes_a_layout(self):
        def run(new_id):
            self.ok(self.setup())
            self.relight(1, 3, 4, new_id=new_id)
            self.ok(self.setup(1, 3))             # Standard 3 -> 1, Racing 4 -> 3
            self.assert_lighting()
            self.ok(self.setup(1))                # Racing taken off 3
            self.assert_lighting()
            self.assertEqual(self.kinds(), ["gamepad"] + ["plain"] * 4)
            self.ok(self.reset())
            self.assert_only_lighting_differs()
        self.both(run)

    def test_restore(self):
        def run(new_id):
            for how in ("apply", "typing", "nothing"):
                with self.subTest(how=how):
                    self.fresh()
                    self.ok(gamepad.cmd_backup(None, 2, self.store))
                    if how == "apply":
                        self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 2, self.store))
                    if how == "typing":
                        self.ok(self.typing(2))
                    self.relight(2, new_id=new_id)
                    self.ok(self.restore(2))
                    self.assert_only_lighting_differs()
        self.both(run)

    def test_restore_from_a_dump_without_manifest(self):
        def run(new_id):
            self.relight(2, new_id=new_id)
            self.ok(self.run_cmd(gamepad.cmd_restore, tg.BK, 2, self.store))
            self.assert_only_lighting_differs()
        self.both(run)

    def test_restore_after_an_interrupted_typing(self):
        def run(new_id):
            self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28013)
            self.assertTrue(self.typing(2).startswith("RAISED"))
            self.dev.heal()
            self.relight(2, new_id=new_id)
            self.ok(self.restore(2))
            self.assert_only_lighting_differs()
        self.both(run)

    def test_a_profile_file_cut_off_goes_back_with_the_present_lighting(self):
        """A long name makes the profile file two packets; the second is lost. The cut file still holds offset 12."""
        f = self.dev.files
        f[28010] = f[28010][:30] + (40).to_bytes(2, "little") + b"n" * 40 + f[28010][41:]
        self.orig = dict(f)
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        self.dev.fault(lambda c, x, s: c == bp.C_WCHUNK and x == 28010, "drop", None)
        self.assertTrue(self.typing(2).startswith("RAISED"))
        self.dev.heal()
        self.assertEqual(len(f[28010]), 55)       # the keyboard kept what had arrived
        self.relight(2, new_id=True)
        self.ok(self.restore(2))
        self.assert_only_lighting_differs()

    def test_a_lighting_effect_named_as_the_actuation_file(self):
        """The dump's profile 5 names its effect file 28044 where the actuation file belongs (offset 24)."""
        self.assertEqual(bp.field(self.orig[28040], bp.ACTUATION_OFS), 28044)
        for size in (9, len(self.orig[28044])):
            for run in ("restore", "reset", "interrupted reset", "interrupted setup"):
                with self.subTest(run=run, size=size):
                    self.fresh()
                    self.ok(gamepad.cmd_backup(None, 5, self.store))
                    if run.startswith("interrupted"):
                        self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28043)
                        self.assertIn("stopped half-way", self.setup(5))
                        self.dev.heal()
                    elif run == "reset":
                        self.ok(self.setup(5))
                    self.dev.files[28044] = (bytes([0xA2, 0x09, 2, 5, 0, 0, 0, 1, 4]) + bytes(200))[:size]
                    self.relight()                # as it is now: the effect rewritten in place
                    if run.endswith("setup"):
                        self.ok(self.setup(5))
                        self.assert_lighting()
                    self.ok(self.restore(5) if run == "restore" else self.reset())
                    self.assert_only_lighting_differs()

    def test_lighting_files_inside_this_tools_ranges_stay(self):
        """Web Hub takes the lowest free id: one of 28100-28149 can become the user's lighting."""
        def run(new_id):
            self.ok(self.setup())
            self.relight(1, 3, new_id=new_id, effects=(28145, 28146, 31100))
            self.ok(self.setup(3))
            self.assert_lighting()
            self.ok(self.setup(1, 4))
            self.assert_lighting()
            self.ok(self.reset())
            self.assert_only_lighting_differs()
            self.assertEqual(self.reset(), NOTHING)
        self.both(run)

    def test_the_old_map_id_now_a_lighting_file_is_not_overwritten(self):
        """Profile 2's own map (28050) is named by nothing while a layout is on it; if its id became a lighting effect,
        the map cannot go back there: the profile is left as it is and named."""
        self.ok(self.setup(2))
        self.relight(1, effects=(28050,))
        msg = self.reset()
        self.assertTrue(msg.startswith("FAIL "), msg)
        self.assertIn("Profile 2 was left as it is", msg)
        self.assertIn("28050", msg)
        self.assert_lighting()


class WayBack(SetupBase):
    """An earlier review M1, L1, L3: a layout profile always has a way back to typing, and reset says
    that the keyboard types normally only when it does (each failed before its fix)."""
    Z = 29
    TYPES = "Gamepad mode is off, so the keyboard types normally."

    def lose(self):
        """The data folder is gone: another computer, a reinstalled system."""
        shutil.rmtree(self.store)
        os.makedirs(self.store)

    def assert_plain(self, *pfids, but=(), extra=frozenset()):
        """Every key of these profiles types by itself, mode on or off (but: keys with the user's assignment); no
        gamepad file is left; the other profiles are as they were."""
        f = self.dev.files
        mine = set()
        for pfid in pfids:
            mine |= {pfid, bp.field(f[pfid], bp.KEYMAP_OFS), bp.field(f[pfid], bp.ACTUATION_OFS)}
            for value in (0, 9):
                now = sends(f, pfid, value)
                self.assertEqual({k: t for k, t in now.items() if isinstance(k, int) and k not in but},
                                 {k: (bp.R_KEYBOARD, gamepad.key_code(k)) for k in now if isinstance(k, int) and k not in but})
                self.assertEqual({k: t for k, t in now.items() if not isinstance(k, int)},     # the Fn row as it was
                                 {k: t for k, t in sends(self.orig, pfid, 0).items() if not isinstance(k, int)})
        self.assertEqual([x for x in self.tool_files() if x in bp.OWN], [])
        self.assertEqual({x for x in self.changed() if not bp.owned(x)} - mine - extra, set())
        self.assertEqual(self.unnamed(), [])
        self.assertEqual(gamepad.read_markers(self.store), {})

    def plain_text(self, p, light=True):
        return (f"No copy of profile {p} from before this tool changed it is left, so it is not back as it was: this tool's "
                f"gamepad buttons were taken off it and its keys type again; your own assignments on it stay"
                + ("; its former gamepad keys still react at a light touch." if light else "."))

    # ---- M1
    def test_m1_reset_without_backups_makes_the_layout_profiles_type(self):
        for again in (False, True):               # also after a press on the set-up keyboard, which writes nothing
            with self.subTest(again=again):
                self.ok(self.setup())
                self.lose()
                if again:
                    self.assertIn("nothing was changed", self.setup(3, 4))
                msg = self.reset()
                self.assertTrue(msg.startswith(f"OK {self.plain_text(3)} {self.plain_text(4)} {self.TYPES} Details: "), msg)
                self.assert_plain(28020, 28030)
                self.assertEqual(self.tool_files(), [])
                self.assertEqual(self.verdict_part(), "not set up")
                self.assertEqual(self.reset(), NOTHING)
                self.ok(self.setup(3, 4))         # and from there setup and reset work as ever
                self.assert_set_up(3, 4)
                self.assertTrue(self.reset().startswith("OK Every profile this tool changed is back as it was."))
                self.assert_plain(28020, 28030)
                self.dev.files.clear()
                self.dev.files.update(self.orig)

    def test_m1_the_users_own_assignments_stay(self):
        f, z = self.dev.files, self.Z
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        f[28061] = bp.assignment_map([(z, 28060)])
        f[28020] = bp.profile_file(f[28020], 28061)
        km = bytearray(f[28023])
        km[2 + z] &= ~1
        f[28023] = bytes(km)
        self.orig = dict(f)
        self.ok(self.setup(3))
        self.lose()
        self.assertTrue(self.reset().startswith(f"OK {self.plain_text(3)} {self.TYPES}"))
        for value in (0, 9):
            self.assertEqual(sends(f, 28020, value)[z], (bp.R_KEYBOARD, 0x29))
        self.assert_plain(28020, but=(z,))
        self.assertEqual(self.kinds(), ["plain"] * 5)
        self.assertEqual(self.verdict_part(), "not set up")
        written = list(self.dev.written)
        self.assertEqual(self.reset(), NOTHING)   # nothing of this tool acts on it any more
        self.assertEqual(self.dev.written, written)
        self.ok(self.setup(3))
        self.assert_set_up(3)
        self.ok(self.reset())
        self.assert_plain(28020, but=(z,))
        self.assertEqual(sends(f, 28020, 9)[z], (bp.R_KEYBOARD, 0x29))

    def test_m1_a_setup_that_takes_the_layout_off_without_a_backup(self):
        self.ok(self.setup(3))
        self.lose()
        msg = self.setup(2)
        self.assertTrue(msg.startswith(f"OK Standard is now on profile 2 (Fn+W), and profiles 1, 4 and 5 type as before. {WAY}. "
                                       f"{self.plain_text(3)} Details: "), msg)
        self.assert_set_up(2)                     # 3 is plain and types with no typing setup written
        self.assertEqual([x for x in self.dev.files if x in bp.POOL], [])
        self.assertTrue(self.reset().startswith("OK Every profile this tool changed is back as it was."))
        self.assert_plain(28020)

    def test_m1_a_layout_over_a_layout_without_a_backup_says_what_reset_can_do(self):
        old = layouts_v2(os.path.join(self.store, ".."))
        self.addCleanup(shutil.rmtree, old)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.ok(self.setup())
        self.lose()
        msg = self.setup(3, 4)
        self.assertIn("No copy of profile 3 from before this tool changed it is left, so putting the keyboard back makes "
                      "it type, but not as it was. No copy of profile 4", msg)
        self.assertNotIn("returns it only to how it was on", msg)
        self.assert_set_up(3, 4)
        self.ok(self.reset())
        self.assert_plain(28020, 28030)

    def test_m1_reset_claims_normal_typing_only_when_it_is_so(self):
        self.ok(self.setup())
        f = self.dev.files                        # an assignment that putting back would lose: 3 stays a gamepad
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[28020], bp.AMAP_OFS)
        f[amap] = bp.assignment_map([(self.Z, 28060)], bp.parse_assignment_map(f[amap]))
        msg = self.reset()
        self.assertTrue(msg.startswith("FAIL Profile 4 is back as it was. Gamepad mode is off, but profile 3 does not type "
                                       "normally; Fn+Q to Fn+T switches to another one. Profile 3 was left as it is: "), msg)
        self.dev.fault(lambda c, x, s: c == bp.C_OPEN and x == 28050, "drop", None)       # profile 2's map
        self.assertIn(" Gamepad mode is off, but profile 3 does not type normally; Fn+Q to Fn+T switches to another one; "
                      "whether profile 2 types could not be checked.", self.reset())
        self.assertNotIn("types normally", self.reset())

    def test_m1_also_on_a_profile_whose_actuation_file_this_tool_cannot_read(self):
        """Profile 5 of the dump names a file of another form as its actuation file: no reason to call it damaged."""
        self.ok(self.setup(5))
        self.lose()
        self.assertIn("nothing was changed", self.setup(5))
        self.assertTrue(self.reset().startswith(f"OK {self.plain_text(5, light=False)} {self.TYPES}"))
        self.assert_plain(28040)

    # ---- L1
    def drop_maps(self):
        """Other software takes the assignments off profiles 3 and 4 and leaves their key-mapping files."""
        f = self.dev.files
        for pfid in (28020, 28030):
            f[pfid] = bp.profile_file(f[pfid], 0)
            self.assertEqual({t for k, t in sends(f, pfid, 0).items() if isinstance(k, int)}, {None})

    def test_l1_a_profile_with_every_key_off_goes_back_to_its_original(self):
        for first in (None, (3, 4), (5, 2)):      # reset at once, or after a setup on the same or on other profiles
            with self.subTest(first=first):
                self.ok(self.setup())
                self.set_mode(0)
                self.drop_maps()
                self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again ("), self.verdict_part())
                if first:
                    self.ok(self.setup(*first))
                    self.assert_set_up(*first)
                self.assert_back()
                shutil.rmtree(self.store)
                os.makedirs(self.store)

    def test_l1_without_a_backup_it_is_switched_on_again_and_said(self):
        text = "Every key of profile {} was switched off and no copy of it from before that is left"
        self.ok(self.setup())
        self.set_mode(0)
        self.drop_maps()
        self.lose()
        silent = dict(self.dev.files)
        msg = self.setup(3)                       # 3 gets a layout, 4 stays without one: neither is left silent
        self.assertIn(text.format(3) + ", so putting the keyboard back makes its keys type, but not as it was.", msg)
        self.assertIn(text.format(4) + "; its keys are switched on again", msg)
        self.assertIn("profiles 1, 2 and 5 type as before", msg)
        self.assert_set_up(3)
        self.assertTrue(self.reset().startswith("OK Every profile this tool changed is back as it was. " + self.TYPES))
        self.assert_plain(28020, 28030)
        self.dev.files.clear()
        self.dev.files.update(silent)
        self.lose()
        self.ok(gamepad.cmd_backup(None, 3, self.store))         # an earlier build took the silent state for the original
        msg = self.reset()
        for p in (3, 4):
            self.assertIn(text.format(p) + "; its keys are switched on again; its former gamepad keys still react at a "
                          "light touch.", msg)
        self.assertIn(self.TYPES, msg)
        self.assert_plain(28020, 28030)

    def test_l1_a_silent_state_saved_as_the_original_is_not_used(self):
        self.ok(self.setup())
        self.drop_maps()
        self.lose()
        self.ok(gamepad.cmd_backup(None, 3, self.store))
        self.dev.files.update({x: self.orig[x] for x in (28020, 28023, 28025, 28030, 28033, 28035)})
        self.ok(self.setup(3))                    # its present state differs: saved as a new original
        for d in gamepad.find_backups(self.store, 28020)[:1]:
            shutil.rmtree(d)                      # and only the silent one is left
        self.assertTrue(self.reset().startswith(f"OK {self.plain_text(3)}"))
        self.assert_plain(28020)

    # ---- L3
    def test_l3_web_hub_sends_0_for_every_value_but_0(self):
        sent = PadFlag.mode_device(self)
        for value in (1, 2, 9, 10):
            self.dev.props[gamepad.P_GAMEPAD] = value
            sent.clear()
            self.assertTrue(gamepad.cmd_webhub().startswith("OK Now open Corsair's Web Hub page"), value)
            self.assertEqual((sent, self.dev.props[gamepad.P_GAMEPAD]), ([0], 0), value)
        sent.clear()
        self.ok(gamepad.cmd_webhub())
        self.assertEqual(sent, [])                # 0 already: nothing is sent

    def test_l3_a_value_that_stays_or_cannot_be_read_is_not_called_off(self):
        PadFlag.mode_device(self, lambda v: v or 2)               # a keyboard that keeps 2 (normal USB id)
        self.dev.props[gamepad.P_GAMEPAD] = 2
        self.assertTrue(gamepad.cmd_webhub().startswith("FAIL gamepad mode does not read as off after the switch ("))
        self.dev.fault(lambda c, f, s: c == bp.C_GET and f == gamepad.P_GAMEPAD, "drop", None)
        with mock.patch.object(gamepad.time, "sleep", lambda s: None):
            self.assertTrue(gamepad.cmd_webhub().startswith("FAIL gamepad mode does not read as off after the switch ("))


class QaTypingFlag(SetupBase):
    """An earlier review Q1 to Q6 and the wording of an earlier review T2 to T4 (each failed before its fix)."""
    HOST = "host-controlled"

    def stop(self, n, command, mode="kill"):
        """command stopped at its write step n; the keyboard answers again afterwards -> its text."""
        self.dev.fault(tf.at_step(self.dev.steps + n), mode)
        msg = command()
        self.dev.heal()
        return msg

    def record(self):
        return gamepad.read_run(self.store)

    # ---- Q1: a layout of this tool is known from the keyboard itself
    def test_q1_without_the_data_folder_web_hub_and_back_keeps_both_layouts(self):
        self.ok(self.setup(3, 4))
        WayBack.lose(self)
        self.set_mode(0)                          # webhub
        self.assertIn("; proposal: standard=3 racing=4; ", self.verdict())
        self.assertNotIn("3 (changed by this tool", self.verdict())
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (gamepad mode is off)")
        self.dev.written.clear()
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Gamepad mode is on again."), msg)
        self.assertEqual(self.dev.written, [])
        self.assert_set_up(3, 4)
        self.assertIn("nothing was changed", self.setup())        # and with the mode still on

    def test_q1_a_copy_as_found_is_no_reason_against_it_either(self):
        self.ok(self.setup(4, 3))                 # the other way round than the proposal
        WayBack.lose(self)
        self.dev.files[28023] = self.orig[28023]  # Web Hub rewrote the key mapping: the press repairs it, copy as found
        self.ok(self.setup())
        self.assert_set_up(4, 3)
        self.set_mode(0)
        self.ok(self.setup())
        self.assert_set_up(4, 3)

    def test_q1_an_earlier_versions_layouts_without_the_data_folder(self):
        old = layouts_v1(os.path.join(self.store, ".."))
        self.addCleanup(shutil.rmtree, old)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.ok(self.setup())
        WayBack.lose(self)
        self.set_mode(0)
        self.ok(self.setup())
        self.assert_set_up(3, 4)

    def test_q1_setup_again_after_a_reset_without_the_data_folder(self):
        """The way back without a copy leaves 0.2 mm on the former analog keys: this tool's doing, not the user's."""
        self.ok(self.setup())
        WayBack.lose(self)
        self.ok(self.reset())
        self.assertIn("; proposal: standard=3 racing=4; ", self.verdict())
        self.ok(self.setup())
        self.assert_set_up(3, 4)
        self.ok(self.setup())
        self.ok(self.reset())
        self.assertIn("; proposal: standard=3 racing=4; ", self.verdict())

    def test_q1_a_layout_key_with_the_users_assignment_is_still_not_taken(self):
        self.ok(self.setup())
        WayBack.lose(self)
        f = self.dev.files
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[28020], bp.AMAP_OFS)
        w = gamepad.KEYS["w"]
        f[amap] = bp.assignment_map([], [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)] if key == w else acts)
                                         for key, acts in bp.parse_assignment_map(f[amap])])
        files = dict(f)
        self.assertTrue(self.setup().startswith("FAIL "))
        self.assertEqual(f, files)

    # ---- Q2: after an interrupted reset
    def test_q2_an_interrupted_reset_names_reset(self):
        self.ok(self.setup())
        self.dev.steps = 0
        self.ok(self.reset())
        total = self.dev.steps
        for n in range(1, total + 1, 1 if SetupWalk.STRIDE == 1 else 7):
            with self.subTest(step=n, of=total):
                tf.Walk.fresh(self)
                self.pid = gamepad.PID_NORMAL
                self.ok(self.setup())
                msg = self.stop(n, self.reset)
                if msg.startswith("OK "):         # the last packet: only an answer was lost
                    continue
                self.assertIn("run gamepad.py reset again to finish it", msg)
                self.assertNotIn("restore --profile", msg)
                self.assertEqual(self.record(), "reset")
                v = self.verdict()
                self.assertEqual(self.verdict_part(), "needs gamepad.py reset again (putting the keyboard back was "
                                 "interrupted; gamepad.py setup sets the gamepad profiles up again instead)")
                self.assertNotIn("restore --profile", v)
                self.assertNotIn("setup again", v)
                self.assertNotIn(self.HOST, v)
                self.ok(self.reset())
                self.assertEqual((self.changed(), self.tool_files(), self.record()), ([], [], None))
                self.assertEqual(self.verdict_part(), "not set up")

    def test_q2_setup_after_an_interrupted_reset_sets_up_and_ends_it(self):
        self.ok(self.setup())
        self.stop(10, self.reset)
        self.ok(self.setup())
        self.assert_set_up(3, 4)
        self.assertIsNone(self.record())
        self.assert_back()

    def test_q2_an_unfinished_reset_is_said_whatever_it_had_done_and_a_setups_record_says_nothing_by_itself(self):
        for was in ("not set up", "set up ("):
            gamepad.write_run(self.store, "setup")
            self.assertTrue(self.verdict_part().startswith(was))
            gamepad.write_run(self.store, "reset")
            self.assertTrue(self.verdict_part().startswith("needs gamepad.py reset again ("))
            self.ok(self.setup())
            self.assertIsNone(self.record())
        for raw in ("{", "[]", '{"command": 3}', '{"command": "rm"}'):
            with open(os.path.join(self.store, gamepad.RUN_FILE), "w") as fh:
                fh.write(raw)
            self.assertIsNone(self.record())

    # ---- Q3, Q6: after an interrupted setup
    def assert_only_setup_named(self, text):
        for bad in ("restore --profile", "gamepad.py apply", "gamepad.py typing", "gamepad.py restore", self.HOST, "PATH"):
            self.assertNotIn(bad, text)

    def test_q3_q6_every_hint_after_an_interrupted_setup_names_setup(self):
        named = 0
        for before in (lambda: None, self.earlier):
            tf.Walk.fresh(self)
            self.pid = gamepad.PID_NORMAL
            before()
            self.dev.steps = 0
            self.ok(self.setup())
            total = self.dev.steps
            for n in [2, 5, *range(8, total, 1 if SetupWalk.STRIDE == 1 else 37), total]:
                for mode in ("kill", "drop"):
                    with self.subTest(before=before, step=n, of=total, mode=mode):
                        tf.Walk.fresh(self)
                        self.pid = gamepad.PID_NORMAL
                        self.dev.props[gamepad.P_GAMEPAD] = 0
                        before()
                        msg = self.stop(n, self.setup, mode)
                        self.assert_only_setup_named(msg)
                        self.assertLessEqual(len(re.findall(r"rofiles? [\d, and]+ (?:already )?types?\b", msg)), 1, msg)
                        if msg.startswith("OK "):
                            continue
                        if "Finish it" in msg:    # (not when the switch to host mode itself failed: nothing written)
                            self.assertIn("Finish it: gamepad.py setup, or undo it: gamepad.py reset", msg)
                        self.assertEqual(self.record(), "setup")
                        v = self.verdict()
                        self.assert_only_setup_named(v)
                        if gamepad.read_markers(self.store):
                            named += 1
                            self.assertIn("needs gamepad.py setup again (a change to the keyboard was interrupted", v)
                            self.assertRegex(v, r"; interrupted: setup stopped while changing profile \d \(.*\); finish "
                                                r"it: gamepad\.py setup, or undo it: gamepad\.py reset")
                        self.ok(self.setup())
                        self.assertIsNone(self.record())
                        self.assert_set_up(3, 4, typing=(1, 2, 5) if before == self.earlier else ())
        self.assertGreater(named, 6)

    def test_q3_one_statement_of_which_profiles_type(self):
        self.earlier()
        msg = self.stop(2, self.setup)
        self.assertNotIn("already", msg.split(" Details: ")[0])
        self.assertIn(" Gamepad mode is off, so profiles 1, 2 and 5 type. Details: ", msg)

    def test_q3_no_typing_claim_when_the_mode_could_not_be_checked(self):
        def fails(v, store=None):
            self.set_mode(v)
            return not v
        with mock.patch.object(gamepad, "set_mode", fails):
            msg = self.setup()
        self.assertIn("whether the other keys type in it could not be checked", msg)
        self.assertNotIn("type as before", msg)

    def test_q6_single_steps_keep_their_own_hints(self):
        self.ok(gamepad.cmd_backup(None, 2, self.store))
        msg = self.stop(5, lambda: self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 2, self.store))
        self.assertIn("gamepad.py restore --profile 2", msg)
        self.assertIsNone(self.record())
        self.assertIn(f"finish it: gamepad.py apply {gamepad.DEFAULT_LAYOUT} --profile 2, or undo it: "
                      f"gamepad.py restore --profile 2", self.verdict())

    # ---- Q4: the actuation file could not be changed
    def test_q4_an_actuation_not_changed_is_said_in_the_message(self):
        text = gamepad.setup_sentence
        said = "On profile 5 (Fn+T) the analog keys may react only at the keyboard's normal distance"
        o = gamepad.setup_run({"standard": 5, "racing": 4}, self.store)
        self.assertIn(said, text(o))
        self.assertNotIn("On profile 4", text(o))
        self.assertNotIn("actuation", text(o))
        self.ok(self.setup(3, 4))
        self.assertNotIn("normal distance", self.setup(3, 4))

    # ---- Q5: Racing = none
    def test_q5_racing_none_then_a_plain_setup_names_the_free_profile(self):
        self.ok(self.setup(3))
        self.dev.written.clear()
        msg = self.setup()
        self.assertNotIn("no free profile", msg)
        self.assertIn("Racing is not set up, as you chose; profile 4 (Fn+R) is free for it: gamepad.py setup "
                      "--standard 3 --racing 4.", msg)
        self.assertEqual(self.dev.written, [])    # the choice of none is kept until another one
        self.ok(self.setup(3, 4))                 # what the line says to do
        self.assert_set_up(3, 4)

    def test_q5_racing_none_and_no_free_profile(self):
        km = bytearray(self.dev.files[28033])
        km[2 + 4] &= ~1
        self.dev.files[28033] = bytes(km)
        self.ok(self.setup(3))
        self.assertIn(" Racing is not set up, as you chose. ", self.setup())

    # ---- T3, T4, product 4
    def test_t3_the_way_back_says_only_that_the_mode_is_on_again(self):
        self.ok(self.setup())
        self.set_mode(0)
        self.assertEqual(self.setup().split(" Details: ")[0],
                         "OK Gamepad mode is on again. The gamepad layouts are where they were.")

    def test_t4_web_hub_leads_with_the_next_step(self):
        self.ok(self.setup())
        PadFlag.mode_device(self)
        self.assertEqual(gamepad.cmd_webhub(), "OK Now open Corsair's Web Hub page (https://www.corsair.com/web-hub) in Chrome, "
                         "Edge or Brave; gamepad mode is off for it. When you are done, close it and run: gamepad.py setup. "
                         "Until then type on profile 1, 2 or 5 (Fn+Q, Fn+W, Fn+T).")

    def test_web_hub_names_no_profile_that_it_does_not_know_to_type(self):
        self.assertTrue(gamepad.web_hub_text().endswith(" Until then every profile types."))
        self.ok(self.setup())
        self.set_mode(0)
        with mock.patch.object(gamepad, "typing_states", return_value=["types"] + ["silent"] * 4):
            self.assertTrue(gamepad.web_hub_text().endswith(" Until then type on profile 1 (Fn+Q)."))
        self.dev.dead = True
        self.assertTrue(gamepad.web_hub_text().endswith(" Until then type on a profile without a gamepad layout."))

    def test_next_action(self):
        D = {3: "standard", 4: "racing"}
        kinds = ["plain", "plain", "gamepad", "gamepad", "plain"]

        def act(pad_on=True, kinds=kinds, interrupted=False, dest=D, **kw):
            return gamepad.next_action(gamepad.setup_verdict(pad_on, kinds, interrupted, dest=dest, on=D, **kw), dest)
        self.assertEqual(act(), "none")
        self.assertEqual(act(False, ["plain"] * 5), "setup")
        self.assertEqual(act(False, ["plain"] * 5, dest={}), "choose")
        self.assertEqual(act(dest={}), "choose")
        self.assertEqual(act(press={"refused": {3: "since"}}), "choose")
        self.assertEqual(act(False), "mode on")
        self.assertEqual(act(value=1), "mode on")
        self.assertEqual(act(interrupted=True), "finish setup")
        self.assertEqual(act(False, interrupted=True, run="setup"), "finish setup")
        self.assertEqual(act(False, interrupted=True, run="reset"), "finish reset")
        self.assertEqual(act(False, run="reset"), "finish reset")
        self.assertEqual(act(press={"redo": [3]}), "repair")
        self.assertEqual(act(press={"unread": [3]}), "replug")


class SecondLook(SetupBase):
    """An earlier review M1, L1, L2 and an earlier review N1, N3, Q7, Q10, Q12 (each failed before its
    fix)."""
    stop, lose = QaTypingFlag.stop, WayBack.lose
    ANALOG_3 = sorted(gamepad.analog_keys(gamepad.layout_targets("standard").items()))

    def distances(self, pfid):
        act = self.dev.files[bp.field(self.dev.files[pfid], bp.ACTUATION_OFS)]
        return {key: act[i] for key, i in bp.actuation_entries(act).items()}

    def set_distances(self, pfid, want):
        """The user sets actuation distances in other software."""
        fid = bp.field(self.dev.files[pfid], bp.ACTUATION_OFS)
        for key, d in want.items():
            self.dev.files[fid] = bp.actuation_file(self.dev.files[fid], [key], d)[0]

    # ---- M1
    def test_m1_own_distances_on_a_layout_profile_without_the_data_folder(self):
        """The analog keys are set again (the user's rule of 2026-12-27), saved first; the other keys' stay."""
        for want in (dict.fromkeys(self.distances(28020), 10), dict.fromkeys(self.ANALOG_3, 10)):
            with self.subTest(keys=len(want)):
                tf.Walk.fresh(self)
                self.pid = gamepad.PID_NORMAL
                self.ok(self.setup())
                self.lose()
                self.set_distances(28020, want)
                now = self.distances(28020)
                self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again (profile 3 is missing part of "
                                                               "its setup"), self.verdict_part())
                self.ok(self.setup())
                self.assertEqual(self.distances(28020), {**now, **dict.fromkeys(self.ANALOG_3, gamepad.ANALOG_DISTANCE)})
                self.assertTrue(self.verdict_part().startswith("set up ("), self.verdict_part())
                self.ok(self.reset())
                self.assertEqual(self.distances(28020), now)

    def test_m1_distances_a_press_replaced_come_back_with_reset(self):
        """All at the keyboard's default reads as a setting that was lost: replaced, but saved first."""
        self.ok(self.setup())
        self.lose()
        self.set_distances(28020, dict.fromkeys(self.ANALOG_3, 20))
        now = self.distances(28020)
        self.ok(self.setup())
        self.assertEqual({self.distances(28020)[key] for key in self.ANALOG_3}, {gamepad.ANALOG_DISTANCE})
        msg = self.reset()
        self.ok(msg)
        self.assertEqual(self.distances(28020), now)
        self.assertNotIn("light touch", msg.split("No copy of profile 4")[0])
        self.assertIn("light touch", msg)         # profile 4: what it was is not known

    def test_m1_a_distance_newer_than_the_copy_as_found_on_a_key_made_analog_is_replaced(self):
        """The copy as found is made once: what the user set after it is not in it, so reset returns the copy's."""
        old = layouts_v2(os.path.join(self.store, ".."))
        self.addCleanup(shutil.rmtree, old)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.ok(self.setup())
            self.lose()
            self.dev.files[28023] = self.orig[28023]
            self.ok(self.setup())                 # the copy as found
        new = {**gamepad.layout_targets("standard"), gamepad.KEYS["z"]: (bp.R_GAMEPAD, gamepad.CONTROLS["lt"])}
        self.set_distances(28020, {gamepad.KEYS["z"]: 12})
        real = gamepad.load_layout
        with mock.patch.object(gamepad, "load_layout", lambda path: list(new.items()) if "standard" in path else real(path)):
            self.ok(self.setup(3, 4))
        self.assertEqual(self.distances(28020)[gamepad.KEYS["z"]], gamepad.ANALOG_DISTANCE)
        self.ok(self.reset())
        self.assertEqual(self.distances(28020)[gamepad.KEYS["z"]], 20)

    def test_m1_an_assignment_newer_than_the_copy_as_found_is_not_replaced(self):
        self.ok(self.setup(3, 4))
        self.lose()
        f, w = self.dev.files, gamepad.KEYS["w"]
        f[28023] = self.orig[28023]
        self.ok(self.setup(3, 4))                 # the copy as found, and the choice recorded
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[28020], bp.AMAP_OFS)
        f[amap] = bp.assignment_map([], [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)] if key == w else acts)
                                         for key, acts in bp.parse_assignment_map(f[amap])])
        files = dict(f)
        msg = self.setup()
        self.assertTrue(msg.startswith("FAIL Profile 3 could not get Standard: it was changed outside this tool"), msg)
        self.assertEqual(f, files)
        self.assertTrue(self.verdict_part().startswith("needs a choice"), self.verdict_part())
        self.ok(self.reset())                     # and the way back keeps it
        self.assertEqual(sends(f, 28020, 9)[w], (bp.R_KEYBOARD, 0x29))

    # ---- L2
    def test_l2_an_untouched_profile_with_keys_at_the_tools_distance_is_the_users(self):
        self.set_distances(28020, dict.fromkeys((gamepad.KEYS[n] for n in "wasdijkl"), 2))
        self.orig = dict(self.dev.files)
        self.assertIn("own key settings: 2 (key assignments, keys switched off), 3 (actuation)", self.verdict())
        self.ok(self.setup())
        self.assertEqual(self.dev.files[28020], self.orig[28020])
        self.assertEqual(self.dev.files[28025], self.orig[28025])

    # ---- L1
    def test_l1_reset_keeps_its_record_while_a_marker_is_left(self):
        self.ok(self.setup())
        self.stop(10, self.reset)
        self.assertNotEqual(gamepad.read_markers(self.store), {})

        def refuses(*a, **kw):
            raise gamepad.Refused("no")
        with mock.patch.object(gamepad, "put_back", refuses):
            self.assertTrue(self.reset().startswith("FAIL "))
        self.assertEqual(gamepad.read_run(self.store), "reset")
        for _ in range(2):                        # with the record, and with only the marker's own word
            v = self.verdict()
            self.assertIn("; setup: needs gamepad.py reset again (", v)
            self.assertIn("finish it: gamepad.py reset", v)
            self.assertNotIn("needs gamepad.py setup again", v)
            gamepad.clear_run(self.store)
        self.ok(self.reset())
        self.assertIsNone(gamepad.read_run(self.store))
        self.assertEqual((self.changed(), self.verdict_part()), ([], "not set up"))

    # ---- N1
    UNTYPED = ("No copy of profiles 1, 2 and 5 from before this tool changed them is left, so they are not back exactly as "
               "they were: the typing setup an earlier version of this tool gave them was taken off, the keys have their own "
               "functions again, and your own assignments on them stay.")

    def assert_untyped(self):
        f = self.dev.files
        for pfid in PROFILE_FIDS:                 # every profile types; the Fn row and profile 2's assignments are back
            want = sends(self.orig, pfid, 0)
            for value in (0, 9):
                self.assertEqual(sends(f, pfid, value), want, (pfid, value))
        self.assertEqual([x for x in self.tool_files() if x in bp.OWN], [])
        self.assertEqual(self.unnamed(), [])
        self.assertEqual(self.broken_refs(), [])
        self.assertEqual(self.kinds(), ["plain"] * 5)

    def test_n1_reset_of_the_earlier_typing_setup_without_the_data_folder(self):
        self.earlier()
        self.lose()
        msg = self.reset()
        self.assertTrue(msg.startswith("OK "), msg)
        self.assertIn(f"{self.UNTYPED} {WayBack.TYPES} Details: ", msg)
        self.assert_untyped()
        self.assertEqual(self.verdict_part(), "not set up")
        self.assertEqual(self.reset(), NOTHING)
        self.ok(self.setup())
        self.assert_set_up(3, 4)
        self.assertTrue(self.reset().startswith("OK Every profile this tool changed is back as it was."))
        self.assert_untyped()

    def test_n1_interrupted_at_any_step(self):
        self.earlier()
        self.lose()
        self.dev.steps = 0
        self.ok(self.reset())
        total = self.dev.steps
        for i, mode in enumerate(("kill", "drop", "lost")):
            for n in range(1 + i, total + 1, 1 if SetupWalk.STRIDE == 1 else 31):
                for after in (self.reset, self.setup):
                    with self.subTest(step=n, of=total, mode=mode, after=after.__name__):
                        tf.Walk.fresh(self)
                        self.pid = gamepad.PID_NORMAL
                        self.earlier()
                        self.lose()
                        self.stop(n, self.reset, mode)
                        msg = after()
                        if after == self.setup and "so nothing was changed; choose where they go" in msg:
                            continue              # the half-taken-off layout is no destination: status names reset
                        self.ok(msg)
                        self.assertEqual(gamepad.read_markers(self.store), {})
                        self.assertEqual(self.broken_refs(), [])
                        if after == self.reset:
                            self.assert_untyped()
                        else:
                            self.ok(self.reset())
                            for pfid in PROFILE_FIDS:
                                self.assertEqual(sends(self.dev.files, pfid, 0), sends(self.orig, pfid, 0), pfid)

    def test_n1_what_was_not_done_comes_first(self):
        o = {"restored": [], "found": [], "plain": [], "untyped": [], "deleted": 0, "stopped": None, "states": ["types"] * 5,
             "left": [(1, "nocopy")]}
        self.assertTrue(gamepad.reset_sentence(o).startswith("Profile 1 was left as it is: "))

    # ---- N3
    def test_n3_writing_mode_left_by_a_lost_run_blames_no_program(self):
        self.stop(30, self.setup)
        self.lose()
        self.assertEqual(self.dev.props[3], 2)
        self.assertNotIn("another program", self.verdict())
        self.assertIn("unplug and replug the keyboard", self.verdict())
        files = dict(self.dev.files)
        for run in (self.setup, self.reset):
            self.assertEqual(run(), "RAISED Busy: the keyboard is still in its writing mode, and no other program was found "
                             "using it: an interrupted change may have left it so; unplug and replug the keyboard, then try "
                             "again; nothing written")
        self.assertEqual(self.dev.files, files)
        self.dev.props[3] = 1                     # what a replug is taken to do
        self.ok(self.setup())

    # ---- Q7, Q10, Q12
    def test_q7_an_input_output_error_on_open_is_a_plain_line(self):
        with mock.patch.object(bp, "Kb", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(self.setup(), "RAISED NotFound: cannot open the keyboard (Input/output error); unplug and replug "
                             "it, then try again")

    def test_q10_no_gamepad_device_is_named_with_the_mode_off(self):
        with mock.patch.object(gamepad, "pad_node", lambda: "/dev/input/event20"):
            self.assertIn(" pad=none ", self.verdict())
            self.set_mode(1)
            self.assertIn(" pad=/dev/input/event20 ", self.verdict())

    def test_q12_no_empty_details(self):
        for fid in (28023, 28033):
            km = bytearray(self.dev.files[fid])
            km[2 + 4] &= ~1
            self.dev.files[fid] = bytes(km)
        self.assertFalse(self.setup().rstrip().endswith("Details:"))


class GameMode(SetupBase):
    """Game Mode's own actuation (0x00fa) and rapid-trigger (0x00ec) settings: setup switches them off, reset puts back
    what the first setup found, and a keyboard that does not answer about them fails neither command."""
    FA, EC = 0x00fa, 0x00ec
    OFF = ("Switched off the press-depth (actuation) and Rapid Trigger settings of the keyboard's own Game Mode (Fn+G) on "
           "every profile, because with them on the gamepad profiles respond badly; putting the keyboard back restores them.")
    BACK = ("The press-depth (actuation) and Rapid Trigger settings of the keyboard's own Game Mode (Fn+G) are back as "
            "before the setup.")
    STATUS = "; keyboard's game mode: own press depth {}, own Rapid Trigger {}{}; layouts: "

    def setUp(self):
        super().setUp()
        self.game(1, 1)
        self.sets = []                            # every SET of the two the keyboard was sent, in order
        write = self.dev.write

        def spy(p):
            if p[3] == bp.C_SET and p[4] | p[5] << 8 in gamepad.GAME_PROPS:
                self.sets.append((p[4] | p[5] << 8, p[6]))
            write(p)
        self.dev.write = spy

    def game(self, fa, ec):
        self.dev.props.update({self.FA: fa, self.EC: ec})

    def now(self):
        return self.dev.props[self.FA], self.dev.props[self.EC]

    def record(self):
        path = os.path.join(self.store, "game-mode.json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)

    def fault(self, cmd, mode="drop", props=(FA, EC), times=None):
        self.dev.fault(lambda c, f, s: c == cmd and f in props, mode, times)

    def test_setup_switches_both_off_and_reset_puts_them_back(self):
        msg = self.setup(3)
        self.ok(msg)
        self.assertIn(self.OFF, msg)
        self.assertEqual((self.now(), self.record()), ((0, 0), {"0x00fa": 1, "0x00ec": 1}))
        self.assert_set_up(3)
        self.sets.clear()
        msg = self.assert_back()
        self.assertIn(self.BACK, msg)
        self.assertEqual((self.now(), self.record(), self.sets), ((1, 1), None, [(self.FA, 1), (self.EC, 1)]))
        self.assertEqual(self.reset(), NOTHING)

    def test_already_off_writes_and_remembers_nothing(self):
        self.game(0, 0)
        msg = self.setup(3)
        self.ok(msg)
        self.assertNotIn("Game Mode", msg)
        self.assertIsNone(self.record())
        self.assertNotIn("Game Mode", self.assert_back())
        self.assertEqual((self.now(), self.sets), ((0, 0), []))

    def test_one_of_them_on(self):
        self.game(1, 0)
        self.assertIn("Switched off the press-depth (actuation) setting of the keyboard's own Game Mode (Fn+G) on every "
                      "profile, because with it on the gamepad profiles respond badly; putting the keyboard back "
                      "restores it.", self.setup(3))
        self.assertEqual((self.record(), self.sets), ({"0x00fa": 1, "0x00ec": 0}, [(self.FA, 0)]))
        self.assertIn("The press-depth (actuation) setting of the keyboard's own Game Mode (Fn+G) is back as before the "
                      "setup.", self.assert_back())
        self.assertEqual(self.now(), (1, 0))

    def test_a_second_setup_keeps_the_first_values(self):
        self.game(1, 0)
        self.ok(self.setup(3))
        self.sets.clear()
        msg = self.setup(3)
        self.assertIn("; nothing was changed.", msg)
        self.assertNotIn("Game Mode", msg)
        self.assertEqual(self.sets, [])
        self.game(0, 1)                           # e.g. Fn+Tab pressed in Game Mode
        self.ok(self.setup(3))
        self.assertEqual((self.now(), self.record()), ((0, 0), {"0x00fa": 1, "0x00ec": 0}))
        self.game(0, 1)
        self.assert_back()
        self.assertEqual((self.now(), self.record()), ((1, 0), None))

    def test_a_keyboard_set_up_by_an_earlier_version_needs_one_press_without_a_reconnect(self):
        self.game(0, 0)
        self.ok(self.setup(3))
        self.game(1, 1)
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (the keyboard's own Game Mode (Fn+G) has its "
                                              "press-depth (actuation) and Rapid Trigger settings on, which makes "
                                              "the gamepad profiles respond badly)")
        self.dev.written.clear()
        self.cycles.clear()
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Standard is already on profile 3"), msg)
        self.assertNotIn("nothing was changed", msg)
        self.assertIn(self.OFF, msg)
        self.assertEqual((self.now(), self.dev.written, self.cycles), ((0, 0), [], []))
        self.assertIsNone(gamepad.read_run(self.store))
        self.assert_set_up(3)

    def test_status_says_what_is_set(self):
        self.assertIn(self.STATUS.format("on", "on", ""), self.verdict())
        self.game(1, 0)
        self.ok(self.setup(3))
        self.assertIn(self.STATUS.format("off", "off", " (before setup: own press depth on, own Rapid Trigger off)"),
                      self.verdict())
        self.fault(bp.C_GET, props=(self.EC,))
        v = self.verdict()
        self.assertIn("; keyboard's game mode: own press depth off, own Rapid Trigger unknown (before", v)
        self.assertIn("; setup: set up (", v)     # not read: no claim

    def test_failing_reads_and_writes_do_not_fail_setup(self):
        for cmd, props, now, record, name in (
                (bp.C_GET, (self.FA, self.EC), (1, 1), None, "press-depth (actuation) and Rapid Trigger settings"),
                (bp.C_GET, (self.EC,), (0, 1), {"0x00fa": 1}, "Rapid Trigger setting"),
                (bp.C_SET, (self.FA, self.EC), (1, 1), {"0x00fa": 1, "0x00ec": 1},
                 "press-depth (actuation) and Rapid Trigger settings"),
                (bp.C_SET, (self.FA,), (1, 0), {"0x00fa": 1, "0x00ec": 1}, "press-depth (actuation) setting")):
            with self.subTest(cmd=cmd, props=props):
                self.fault(cmd, props=props)
                msg = self.setup(3)
                self.dev.heal()
                self.ok(msg)
                self.assertEqual(msg.count(f"The {name} of the keyboard's own Game Mode (Fn+G) could not be switched off, so the "
                                           f"gamepad profiles may respond badly while it is on. Run gamepad.py setup again."), 1, msg)
                self.assertEqual((self.now(), self.record(), self.pid), (now, record, gamepad.PID_PAD))
                self.ok(self.setup(3))            # the next one does the rest
                self.assertEqual((self.now(), self.record()), ((0, 0), {"0x00fa": 1, "0x00ec": 1}))
                self.assert_back()
                self.assertEqual(self.now(), (1, 1))

    def test_no_write_without_the_record(self):
        with mock.patch.object(gamepad, "write_game", side_effect=OSError("disk full")):
            msg = self.setup(3)
        self.ok(msg)
        self.assertIn("could not be switched off", msg)
        self.assertEqual((self.now(), self.sets), ((1, 1), []))

    def test_an_unknown_value_is_left_alone(self):
        self.game(2, 1)
        msg = self.setup(3)
        self.ok(msg)
        self.assertIn("The press-depth (actuation) setting of the keyboard's own Game Mode (Fn+G) could not be switched off", msg)
        self.assertEqual((self.now(), self.record()), ((2, 0), {"0x00ec": 1}))
        self.assert_back()
        self.assertEqual(self.now(), (2, 1))

    def test_another_program_is_left_alone(self):
        self.game(0, 0)
        self.ok(self.setup(3))
        self.game(1, 1)
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["browser (pid 1)"]):
            msg = self.setup(3)
        self.assertIn("could not be switched off", msg)
        self.assertEqual((self.now(), self.sets), ((1, 1), []))

    def test_a_failing_write_does_not_fail_reset_and_the_next_one_finishes(self):
        for cmd, mode in ((bp.C_SET, "drop"), (bp.C_GET, "drop"), (bp.C_SET, "kill")):
            with self.subTest(cmd=cmd, mode=mode):
                self.ok(self.setup(3))
                self.fault(cmd, mode, times=1 if mode == "kill" else None)
                msg = self.reset()
                self.dev.heal()
                self.ok(msg)
                self.assertIn("The press-depth (actuation) and Rapid Trigger settings of the keyboard's own Game Mode (Fn+G) "
                              "could not be put back; "
                              "run gamepad.py reset again.", msg)
                self.assertEqual(self.record(), {"0x00fa": 1, "0x00ec": 1})
                self.assertTrue(self.verdict_part().startswith("needs gamepad.py reset again ("), self.verdict_part())
                self.assert_back()
                self.assertEqual((self.now(), self.record()), ((1, 1), None))

    def test_a_setup_cut_off_at_either_write_loses_no_value(self):
        for prop in (self.FA, self.EC):
            for mode in ("kill", "lost"):
                with self.subTest(prop=prop, mode=mode):
                    self.fault(bp.C_SET, mode, (prop,), 1)
                    self.ok(self.setup(3))
                    self.dev.heal()
                    self.ok(self.setup(3))
                    self.assertEqual((self.now(), self.record()), ((0, 0), {"0x00fa": 1, "0x00ec": 1}))
                    self.assert_back()
                    self.assertEqual(self.now(), (1, 1))

    def test_a_setup_that_could_not_switch_them_off_is_not_finished(self):
        """While they cannot be read, status asks for setup again and says why; once they can, what they are counts."""
        why = ("needs gamepad.py setup again (the {} of the keyboard's own Game Mode (Fn+G) could not be switched off, so the "
               "gamepad profiles may respond badly while it is on)")
        self.fault(bp.C_GET)
        self.ok(self.setup(3))
        self.assertEqual(self.verdict_part(), why.format("press-depth (actuation) and Rapid Trigger settings"))
        self.fault(bp.C_GET, props=(self.EC,))
        self.assertIn("press-depth (actuation) setting on", self.verdict_part())      # it reads as on: said so
        self.ok(self.setup(3))
        self.assertEqual(self.verdict_part(), why.format("Rapid Trigger setting"))
        self.dev.heal()
        self.assertIn("Rapid Trigger setting on", self.verdict_part())
        self.ok(self.setup(3))
        self.assertEqual((self.now(), gamepad.read_run(self.store)), ((0, 0), None))
        self.assert_set_up(3)

    def test_a_setting_the_keyboard_does_not_have_leaves_the_setup_finished(self):
        write = self.dev.write

        def refused(p):
            write(p)
            if p[3] == bp.C_GET and p[4] | p[5] << 8 == self.EC:
                r = bytearray(self.dev.out.pop())
                r[4] = 5
                self.dev.out.append(bytes(r))
        self.dev.write = refused
        self.ok(self.setup(3))
        self.assertIsNone(gamepad.read_run(self.store))
        self.assert_set_up(3)

    def test_a_damaged_record_is_no_value(self):
        for text in ("", "[]", '{"0x00fa": 7, "0x00ec": "1"}', '{"0x00fa": true}'):
            with open(os.path.join(self.store, "game-mode.json"), "w") as f:
                f.write(text)
            self.assertEqual(gamepad.read_game(self.store), {}, text)


class Unfinished(SetupBase):
    """unfinished-run.json: written before the first thing setup or reset changes, the switch of gamepad mode included, and
    gone only when all is done."""
    BACK = "needs gamepad.py reset again (putting the keyboard back was interrupted; "

    def killed_at_each_step(self, run):
        """run, and what kill -9 at the start of each of its steps leaves, one after the other -> the step's text."""
        shots, path = [], self.store + "-shot"

        def progress(step, total, text):
            shutil.copytree(self.store, f"{path}{step}")
            shots.append((text, f"{path}{step}", dict(self.dev.files), dict(self.dev.props), self.pid))
        run(progress)
        for text, folder, files, props, pid in shots:
            shutil.rmtree(self.store)
            shutil.move(folder, self.store)
            self.dev.files, self.dev.props, self.pid = files, props, pid
            yield text

    def test_a_reset_killed_at_any_step_asks_for_reset(self):
        self.ok(self.setup())
        steps = []
        for text in self.killed_at_each_step(lambda pr: gamepad.reset_run(self.store, pr)):
            with self.subTest(text):
                steps.append(text)
                self.assertTrue(self.verdict_part().startswith(self.BACK), self.verdict_part())
        self.assertEqual(len(steps), 5)
        self.assertTrue(steps[0].startswith("Switching gamepad mode off"))
        self.assert_back()
        self.assertIsNone(gamepad.read_run(self.store))

    def test_a_reset_stopped_at_any_step_asks_for_reset(self):
        for n in range(2, 5):                     # the cable pulled as step n starts, then plugged in again
            with self.subTest(step=n):
                self.ok(self.setup())

                def pull(step, total, text):
                    self.dev.dead = self.dev.dead or step == n
                try:
                    self.assertFalse(gamepad.reset_ok(gamepad.reset_run(self.store, pull)))
                except (RuntimeError, gamepad.Refused):
                    pass
                self.dev.heal()
                self.assertTrue(self.verdict_part().startswith(self.BACK), self.verdict_part())
                self.assert_back()

    def test_a_reset_that_found_a_profile_without_an_answer_asks_for_reset_after_the_replug(self):
        self.ok(self.setup())
        self.dev.fault(lambda c, f, s: c == bp.C_OPEN and f == 28050, "drop", None)
        self.assertTrue(self.reset().startswith("FAIL Profile 2 could not be read, so no profile was put back; "))
        self.assertIn("(profile 2 could not be read; unplug", self.verdict_part())
        self.dev.heal()
        self.assertTrue(self.verdict_part().startswith(self.BACK), self.verdict_part())
        self.assert_back()

    def test_a_reset_that_failed_before_any_write_with_the_mode_off_already_asks_for_reset(self):
        def no_answer():
            self.dev.fault(lambda c, f, s: c == bp.C_OPEN and f == 28050, "drop", None)
            return contextlib.nullcontext()

        def fails(error):
            return lambda: mock.patch.object(gamepad, "put_back", side_effect=error)
        for name, trouble in (("a profile gives no answer", no_answer), ("pulled", fails(RuntimeError("no answer"))),
                              ("a file cannot be read", fails(gamepad.Refused("cannot read file 28023")))):
            with self.subTest(name):
                self.ok(self.setup())
                self.assertTrue(gamepad.mode_switch(0, self.store))
                self.assertIsNone(gamepad.read_run(self.store))
                self.dev.written.clear()
                with trouble():
                    self.reset()
                self.assertEqual(self.dev.written, [])
                self.dev.heal()
                self.assertTrue(self.verdict_part().startswith(self.BACK), self.verdict_part())
                self.assert_back()
                self.assertIsNone(gamepad.read_run(self.store))

    def test_a_setup_killed_at_any_step_is_finished_by_setup(self):
        self.ok(self.setup())
        for text in self.killed_at_each_step(lambda pr: gamepad.setup_run({"standard": 1, "racing": 2}, self.store, pr)):
            with self.subTest(text):
                self.assertNotIn("reset again", self.verdict_part())
                changed = self.pid == gamepad.PID_NORMAL
                self.assertEqual(gamepad.read_run(self.store), "setup" if changed else None)
                self.ok(self.setup(1, 2))
                self.assertIsNone(gamepad.read_run(self.store))
                self.assert_set_up(1, 2)

    def test_a_run_that_changed_nothing_leaves_the_record_as_it_was(self):
        holders = lambda: mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"])
        stuck = mock.patch.object(gamepad, "set_mode", lambda v, store=None: False)
        self.ok(self.setup(3))
        for before in (None, "reset"):
            if before:
                gamepad.write_run(self.store, before)
            for name, how, run in (("refused", holders(), lambda: self.setup(2)), ("refused", holders(), self.reset),
                                   ("switched off and on again", Review3.late_holder(self), lambda: self.setup(2)),
                                   ("not switched", stuck, lambda: self.setup(2))):
                with self.subTest(name, before=before), how:
                    self.assertRegex(run(), "^(RAISED|FAIL) ")
                    self.assertEqual((gamepad.read_run(self.store), self.pid), (before, gamepad.PID_PAD))

    def test_a_setup_whose_mode_does_not_come_on_stays_recorded(self):
        with mock.patch.object(gamepad, "set_mode", lambda v, store=None: False):
            self.assertTrue(self.setup().startswith("FAIL "))
        self.assertEqual(gamepad.read_run(self.store), "setup")
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (gamepad mode is off)")
        self.ok(self.setup())
        self.assertIsNone(gamepad.read_run(self.store))

    def test_a_keyboard_and_store_of_an_earlier_version_still_read_as_set_up(self):
        """What 0.3.1 leaves after a setup: backups and game-mode.json, no record of a run."""
        self.dev.props.update({p: 1 for p in gamepad.GAME_PROPS})
        self.ok(self.setup())
        self.assertEqual({re.sub(r"backup-.*", "backup", n) for n in os.listdir(self.store)}, {"backup", "game-mode.json"})
        self.dev.written.clear()
        self.cycles.clear()
        self.assert_set_up(3, 4)
        self.assertEqual((self.dev.written, self.cycles), ([], []))

    def test_one_sentence_for_profiles_with_the_same_trouble(self):
        self.ok(self.setup())
        read = gamepad.pad_preflight

        def pulled(k, *a, **kw):
            self.dev.dead = True
            return read(k, *a, **kw)
        self.reset()
        with mock.patch.object(gamepad, "pad_preflight", pulled):
            msg = self.setup()
        self.dev.heal()
        self.assertTrue(msg.startswith("FAIL Profiles 3 and 4 could not get Standard and Racing: their settings could not be "
                                       "read; run the same command again, and if that does not help, unplug and replug the "
                                       "keyboard first. "), msg)
        self.assertEqual(gamepad.by_trouble([(1, "since"), (2, "damaged:plain"), (3, "since"), (4, "damaged:plain")]),
                         [([1, 3], "since"), ([2], "damaged:plain"), ([4], "damaged:plain")])
        for code in gamepad.LEFT:
            for ps in ([3],) if code == "damaged" else ([3], [3, 4]):
                text = gamepad.left_sentence(ps, code, "press again")
                self.assertNotRegex(text, r"[{}]")
                self.assertNotRegex(text, r"\bit\b|\bits\b" if len(ps) > 1 else r"\bthey\b|\btheir\b|\bthem\b")

    def test_a_reset_that_could_not_read_a_profile_in_time_is_not_finished(self):
        self.ok(self.setup())
        with mock.patch.object(gamepad, "put_back", side_effect=gamepad.Refused("cannot read file 28023")):
            msg = self.reset()
        self.assertIn(" Profiles 3 and 4 were left as they are: their settings could not be read; run gamepad.py reset again, "
                      "and if that does not help, unplug and replug the keyboard first.", msg)
        self.assertTrue(self.verdict_part().startswith(self.BACK), self.verdict_part())
        self.assert_back()


class SetupWalk(SetupBase):
    """tf.Walk over setup and reset: every write step interrupted in each mode, the same command run again
    (OK), then reset gives the dump back byte for byte. These runs write several times as much as typing one
    profile, so the self-test takes every 24th step (plus the first 8 and last 16); CLIPPER_FULL_WALK=1 all."""
    STRIDE = 1 if os.environ.get("CLIPPER_FULL_WALK") == "1" else 24
    MODES = tf.Walk.MODES
    walk, cut_off_is_named = tf.Walk.walk, tf.Walk.cut_off_is_named

    def setUp(self):
        super().setUp()
        p = mock.patch.object(bp.Kb, "TIMEOUT", 0.001)
        p.start()
        self.addCleanup(p.stop)

    def fresh(self):
        tf.Walk.fresh(self)
        self.pid = gamepad.PID_NORMAL

    def back(self):
        self.assertEqual(self.unnamed(), [])                      # the finished setup left no unnamed file
        self.ok(self.reset(), "reset")

    def test_setup_from_nothing(self):
        self.walk(lambda: None, self.setup, self.back)            # S5: Standard on 3, Racing on 4

    def test_setup_moves_the_layouts(self):
        self.walk(lambda: self.ok(self.setup(), "setup"), lambda: self.setup(5, 3), self.back)

    def test_setup_from_todays_keyboard(self):
        self.walk(lambda: TwoLayouts.today(self), self.setup, self.back)

    def test_setup_from_an_earlier_version(self):
        self.walk(self.earlier, self.setup, self.back)            # typing on 1, 2, 5; the layouts' loose keys on

    def test_reset(self):
        def before():
            self.ok(self.setup(5, 3), "setup")
            gamepad.clear_dest(self.store)        # as a store of which only the keyboard tells where the layouts are
        self.walk(before, self.reset, lambda: self.assertEqual(gamepad.read_before(self.store),
                                                               {"standard": 5, "racing": 3}))

    # ---- the write paths without a backup from before (a copy as found, an earlier review)
    def walk_found(self, before, command, undo, pfid, check=None):
        """tf.Walk.walk for a profile that has no backup from before: before() -> the keyboard's files in the state
        the copy as found holds; after undo() the keyboard holds the dump except profile pfid, which is as in that
        state (assert_files), and nothing else of this tool, no marker, host mode 1. check: instead of assert_files."""
        self.fresh()
        snap = before()
        self.dev.steps = 0
        self.ok(command(), "clean run")
        total = self.dev.steps
        for i, mode in enumerate(self.MODES):
            for n in [n for n in range(1, total + 1) if n % self.STRIDE == (3 * i) % self.STRIDE
                      or n <= 8 or n > total - 16]:
                with self.subTest(mode=mode, step=n, of=total):
                    self.fresh()
                    snap = before()
                    self.dev.steps = 0
                    if mode == "drop twice":
                        self.dev.fault(tf.same_twice(self.dev, n), "drop", 2)
                    else:
                        self.dev.fault(tf.at_step(n), mode)
                    first = command()
                    self.dev.heal()
                    self.cut_off_is_named(first)
                    self.ok(command(), f"rerun after {first}")
                    self.assertEqual(self.broken_refs(), [])
                    undo()
                    (check or (lambda: self.assert_files(snap, pfid)))()
                    self.assertEqual(gamepad.read_markers(self.store), {})
                    self.assertFalse(gamepad.host_left(self.store))
                    self.assertEqual(self.dev.props[3], 1)
        return total

    def two_gamepads(self):
        """Profile 2 the gamepad without a backup from before, profile 3 a gamepad by the single steps."""
        self.ok(self.setup(2), "setup 2")
        for d in gamepad.find_backups(self.store, 28010):
            shutil.rmtree(d)
        self.ok(gamepad.cmd_backup(None, 3, self.store), "backup 3")
        self.ok(self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 3, self.store), "apply 3")
        return dict(self.dev.files)

    def test_setup_makes_a_gamepad_without_copy_type(self):
        self.walk_found(self.two_gamepads, lambda: self.setup(3), self.back, 28010,
                        lambda: self.assert_plain(28010))

    def test_reset_makes_a_gamepad_without_copy_type(self):
        def before():
            snap = self.two_gamepads()
            self.ok(self.setup(3), "setup 3")
            return snap
        self.walk_found(before, self.reset, lambda: None, 28010, lambda: self.assert_plain(28010))

    def test_reset_without_backups(self):
        """M1, with an assignment of the user's (key z) that a map of this tool then holds; and L1's silent profile."""
        z = WayBack.Z

        def before(silent=False):
            f = self.dev.files
            self.ok(self.setup(3), "setup")
            if silent:
                f[28020] = bp.profile_file(f[28020], 0)
                for x in [x for x in f if bp.owned(x)]:
                    del f[x]
            else:
                f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
                amap = bp.field(f[28020], bp.AMAP_OFS)
                f[amap] = bp.assignment_map([(z, 28060)], bp.parse_assignment_map(f[amap]))
            WayBack.lose(self)
            return dict(f)

        def check():
            self.assertEqual(sends(self.dev.files, 28020, 9)[z], (bp.R_KEYBOARD, 0x29))
            WayBack.assert_plain(self, 28020, but=(z,), extra={28060})
        self.walk_found(before, self.reset, lambda: None, 28020, check)
        self.walk_found(lambda: before(True), self.reset, lambda: None, 28020, lambda: self.assert_plain(28020))
        self.walk_found(lambda: before(True), lambda: self.setup(2), self.back, 28020, lambda: self.assert_plain(28020))

    def assert_plain(self, *pfids):
        WayBack.assert_plain(self, *pfids)

    def test_setup_over_a_typing_profile_without_copy(self):
        def before():
            self.ok(self.typing(2), "typing 2")
            for d in gamepad.find_backups(self.store, 28010):
                shutil.rmtree(d)
            return dict(self.dev.files)
        self.walk_found(before, lambda: self.setup(2), self.back, 28010)

    def test_setup_after_an_interrupted_run_without_backup(self):
        def before():
            self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28003)
            self.assertIn("stopped half-way", self.typing(1))
            self.dev.heal()
            for d in gamepad.find_backups(self.store, 28000):
                shutil.rmtree(d)
            return dict(self.dev.files)
        self.walk_found(before, lambda: self.setup(2), self.back, 28000)


class ReviewLayouts(SetupBase):
    """An earlier review M1, M2, L1, L3, L5 (each failed before its fix). Profiles 3 and 4 of the dump
    have no assignment map; keys z (29) and v (25) are in neither layout."""
    Z, V = 29, 25

    def proposal(self):
        with gamepad.Session() as k:
            return gamepad.proposal(k, gamepad.profile_ctx(k, 1)["plist"], self.store)

    def dest(self):
        return os.path.join(self.store, gamepad.DEST_FILE)

    def dist(self, fid, key):
        a = self.dev.files[fid]
        return a[bp.actuation_entries(a)[key]]

    def set_dist(self, fid, key, v):
        a = bytearray(self.dev.files[fid])
        a[bp.actuation_entries(a)[key]] = v
        self.dev.files[fid] = bytes(a)

    def analog(self, fid, files=None):
        a = (files or self.dev.files)[fid]
        pos = bp.actuation_entries(a)
        return {key: a[pos[key]] for key in gamepad.analog_keys(gamepad.load_layout(gamepad.layout_file("standard")))}

    # ---- M1: a change made outside this tool since is seen and never undone
    def test_m1_later_actuation_on_a_typing_profile_is_seen_and_kept(self):
        self.earlier(3, None)
        self.ok(self.setup(3, None))              # switches the other keys of Standard off; 4 keeps its typing setup
        self.set_dist(28035, self.Z, 10)          # the user, in Corsair's software: key z of profile 4 at 1.0 mm
        os.remove(self.dest())
        pr = self.proposal()
        self.assertEqual((pr["custom"][4], pr["free"], pr["standard"], pr["racing"]), (["actuation"], [3], 3, None))
        self.assertIn("own key settings: 2 (key assignments, keys switched off), 4 (actuation), 5 (actuation file not "
                      "known)", self.verdict())
        msg = self.setup()                        # Racing is not moved onto it
        self.assertTrue(msg.startswith("OK Standard is already on profile 3 (Fn+E), and profiles 1, 2, 4 and 5 type as "
                                       "before; nothing was changed."), msg)
        self.assertEqual(self.dist(28035, self.Z), 10)
        msg = self.setup(3, 4)                    # chosen anyway: put back keeping z, then Racing
        self.ok(msg)
        self.assertIn("Profile 4 keeps the changes made to it outside this tool since this tool changed it.", msg)
        self.assertEqual(self.dist(28035, self.Z), 10)
        self.assertEqual(set(self.analog(28035).values()), {gamepad.ANALOG_DISTANCE})
        self.ok(self.reset())
        self.assertEqual(self.dist(28035, self.Z), 10)
        self.assertEqual(self.analog(28035), self.analog(28035, self.orig))
        self.assertEqual(self.changed(), [28035])

    def test_m1_later_change_on_a_gamepad_profile_reset_keeps_it_and_not_the_tools_distance(self):
        self.ok(self.setup())                     # Standard on 3, Racing on 4, both at 0.2 mm on the analog keys
        pr = self.proposal()
        self.assertEqual((pr["custom"][3], pr["custom"][4]), ([], []))     # the tool's 0.2 mm is not the user's
        self.set_dist(28025, self.Z, 10)
        sec = bytearray(self.dev.files[28036])
        sec[5] = 31                               # profile 4: a secondary actuation distance
        self.dev.files[28036] = bytes(sec)
        pr = self.proposal()
        self.assertEqual((pr["custom"][3], pr["custom"][4], pr["free"]), (["actuation"], ["actuation"], []))
        msg = self.reset()
        self.ok(msg)
        self.assertIn("Profiles 3 and 4 keep the changes made to them outside this tool since this tool changed them.",
                      msg)
        self.assertEqual(self.dist(28025, self.Z), 10)
        self.assertEqual(self.analog(28025), self.analog(28025, self.orig))
        self.assertEqual(self.changed(), [28025, 28036])

    def test_m1_a_renamed_profile_keeps_its_name(self):
        self.ok(self.setup())
        prof = bytearray(self.dev.files[28030])
        prof[40] = ord("X")                       # "Profile 4" -> "Profile X"
        self.dev.files[28030] = bytes(prof)
        self.assertEqual(self.proposal()["custom"][4], [])
        self.ok(self.reset())
        self.assertEqual(self.changed(), [28030])
        self.assertEqual(self.dev.files[28030][32:41], b"Profile X")

    def test_m1_a_later_assignment_that_cannot_be_kept_leaves_the_profile_alone(self):
        self.earlier()
        f = self.dev.files
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x1b)            # the user's own file: key x sends x via a remap
        amap = bp.field(f[28000], bp.AMAP_OFS)
        entries = [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)] if key == self.V else acts)
                   for key, acts in bp.parse_assignment_map(f[amap])]
        f[amap] = bp.assignment_map([], entries)
        self.assertEqual(self.proposal()["custom"][1], ["since"])
        self.assertIn("own key settings: 2 (key assignments, keys switched off), 5 (actuation file not known); 1 never",
                      self.verdict())
        before = {x: f.get(x) for x in (28000, amap, 28003)}
        msg = self.reset()
        self.assertTrue(msg.startswith("FAIL Profiles 2, 3, 4 and 5 are back as they were."), msg)
        self.assertIn("Profile 1 was left as it is: it was changed outside this tool after this tool changed it, and "
                      "putting it back would undo that change.", msg)
        self.assertEqual({x: f.get(x) for x in before}, before)

    # ---- M2: a choice is kept when nothing is written
    def test_m2_a_choice_is_recorded_when_nothing_is_written(self):
        self.ok(self.setup(5, 3))
        os.remove(self.dest())
        written = list(self.dev.written)
        msg = self.setup(5, 3)
        self.assertTrue(msg.startswith("OK Standard is already on profile 5 (Fn+T) and Racing is already on profile 3"),
                        msg)
        self.assertEqual(self.dev.written, written)
        with open(self.dest()) as fh:
            self.assertEqual(json.load(fh), {"standard": 5, "racing": 3})
        self.assertIn("; setup: set up (Standard on profile 5 (Fn+T) and Racing on profile 3 (Fn+E)", self.verdict())
        self.assertTrue(self.setup().startswith("OK Standard is already on profile 5"))
        self.assertEqual(self.dev.written, written)

    # ---- L1: a recorded choice is checked on every use
    def fresh_store(self):
        for n in os.listdir(self.store):
            p = os.path.join(self.store, n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)

    def test_l1_a_stale_or_unreadable_choice_is_ignored_with_one_clause(self):
        f = self.dev.files
        for raw, why in (('{"standard": 9, "racing": 3}', "profile 9 is not on this keyboard"),
                         ('{"standard": 2', "it could not be read"),
                         ('{"racing": 3}', "it could not be read"),
                         ('{"standard": 3, "racing": 3}', "it names profile 3 for both layouts"),
                         ('{"standard": 4, "racing": 3}', "profile 4 has no key-mapping file")):
            with self.subTest(raw=raw):
                self.fresh_store()
                if raw.startswith('{"standard": 4'):
                    f[28030] = no_keymap(self.orig[28030])
                with open(self.dest(), "w") as fh:
                    fh.write(raw)
                pr = self.proposal()
                self.assertEqual((pr["source"], pr["stale"]), ("proposal", why))
                self.assertIn(f" (your earlier choice is not used: {why}); own key settings", self.verdict())
                msg = self.setup()
                self.assertIn(f"Your earlier choice of profiles is not used: {why}.", msg)
                self.assertFalse(os.path.exists(self.dest()))
                self.assertTrue(self.reset().startswith("OK "))
                f[28030] = self.orig[28030]

    def test_l1_a_choice_of_profile_1_is_still_kept(self):
        self.ok(self.setup(1, 2))
        self.assertTrue(self.setup().startswith("OK Standard is already on profile 1 (Fn+Q)"))
        self.assertEqual(self.proposal()["stale"], None)

    # ---- L3: no read made before the mode switch is trusted after it
    def test_l3_the_read_cache_is_dropped_at_the_mode_switch(self):
        self.pid = gamepad.PID_PAD
        with gamepad.PadOffSession(self.store) as k:
            k.read_file(28000)
            self.assertIn(28000, k.cache)
            k.pad_off()
            self.assertEqual((k.cache, self.cycles), ({}, [0]))

    # ---- L5: two backups of one profile in the same second
    def test_l5_two_backups_in_the_same_second_do_not_collide(self):
        with mock.patch.object(gamepad.time, "strftime", lambda *_a: "20261213-120000"):
            self.ok(gamepad.cmd_backup(None, 5, self.store))
            self.ok(gamepad.cmd_backup(None, 5, self.store))
            with gamepad.Session() as k:
                ctx = gamepad.profile_ctx(k, 4)
                d1, made1, _f = gamepad.typing_backup(k, ctx, self.store, set(), None)
                self.set_dist(28035, self.Z, 10)
                ctx = gamepad.profile_ctx(k, 4)
                d2, made2, _f = gamepad.typing_backup(k, ctx, self.store, set(), None)
        self.assertTrue(made1 and made2 and d1 != d2, (d1, d2))
        self.assertEqual(gamepad.next_clean_backup(self.store, {"fid": 28030, "profile": 4})[0], d2)
        self.assertEqual(len([n for n in os.listdir(self.store) if n.startswith("backup-20261213-120000")]), 4)


class ReviewLayouts3(SetupBase):
    """An earlier review B4, B5 and the rule behind them (each failed before its fix): a profile that
    carries a layout of this tool stays its destination when the user later changes something on it in other software;
    a status after a put-back that left a profile as it is, or one where a press would only repeat a refusal, does not
    ask for the button."""
    Z, V = ReviewLayouts.Z, ReviewLayouts.V
    proposal, dist, set_dist = ReviewLayouts.proposal, ReviewLayouts.dist, ReviewLayouts.set_dist
    SET_UP = "set up (Standard on profile 3 (Fn+E) and Racing on profile 4 (Fn+R)"
    KEEP = "profiles 3 and 4 keep the changes made to them outside this tool"
    NOTHING = ("OK Standard is already on profile 3 (Fn+E) and Racing is already on profile 4 (Fn+R), and profiles 1, 2 "
               "and 5 type as before; nothing was changed.")

    def own_assignment(self, pfid, key):
        """The user, in other software: key `key` of the profile sends Escape through a file of the user's own."""
        f = self.dev.files
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[pfid], bp.AMAP_OFS)
        entries = bp.parse_assignment_map(f[amap])
        f[amap] = bp.assignment_map([(k, a[0][1]) for k, a in entries if a[0][1] in bp.OWN],
                                    [(k, a) for k, a in entries if a[0][1] not in bp.OWN]
                                    + [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])])
        return amap

    def test_b4_later_actuation_changes_keep_both_layouts_where_they_are(self):
        self.ok(self.setup())
        self.set_dist(28025, self.Z, 10)          # profile 3: key z at 1.0 mm
        sec = bytearray(self.dev.files[28036])
        sec[5] = 31                               # profile 4: a secondary actuation distance
        self.dev.files[28036] = bytes(sec)
        pr = self.proposal()
        self.assertEqual((pr["standard"], pr["racing"], pr["since"], pr["free"]), (3, 4, [3, 4], []))
        self.assertEqual(self.verdict_part(), f"{self.SET_UP}; {self.KEEP})")
        written = list(self.dev.written)
        msg = self.setup()
        self.assertTrue(msg.startswith(self.NOTHING + " Switch profiles"), msg)
        self.assertIn("Profiles 3 and 4 keep the changes made to them outside this tool since this tool changed them.",
                      msg)
        self.assertEqual(self.dev.written, written)
        self.assertEqual((self.dist(28025, self.Z), self.dev.files[28036][5]), (10, 31))

    def test_b4_a_later_own_assignment_keeps_the_layout_and_a_plain_press_is_not_refused(self):
        self.ok(self.setup())
        self.own_assignment(28020, self.V)
        pr = self.proposal()
        self.assertEqual((pr["custom"][3], pr["standard"], pr["racing"], pr["since"]), (["since"], 3, 4, [3]))
        self.assertEqual(self.verdict_part(), f"{self.SET_UP}; profile 3 keeps the changes made to it outside this tool)")
        written = list(self.dev.written)
        msg = self.setup()
        self.assertTrue(msg.startswith(self.NOTHING), msg)
        self.assertEqual(self.dev.written, written)

    def test_b5_a_reset_that_left_a_profile_says_not_set_up_without_the_button(self):
        self.earlier()
        self.own_assignment(28000, self.V)        # profile 1 (typing): putting it back would undo this
        msg = self.reset()
        self.assertIn("Profile 1 was left as it is", msg)
        self.assertEqual(self.verdict_part(), "not set up (profile 1 keeps the typing setup this tool gave it, as it was "
                                              "changed outside this tool since and putting it back would undo that "
                                              "change)")

    def test_a_gamepad_that_cannot_be_put_back_is_a_fact_not_a_reason_to_press(self):
        self.ok(self.setup())
        self.own_assignment(28020, self.V)        # profile 3 carries Standard and the user's own assignment
        msg = self.setup(5, None)                 # Standard moves to 5: profile 3 cannot be put back
        self.assertIn("Profile 3 was left as it is: it was changed outside this tool after this tool changed it", msg)
        self.assertNotIn("again to finish", msg)
        self.assertTrue(msg.startswith("OK "), msg)
        self.assertEqual(self.verdict_part(), "set up (Standard on profile 5 (Fn+T); profile 3 keeps the gamepad buttons "
                                              "this tool gave it, as it was changed outside this tool since and putting "
                                              "it back would undo that change)")

    def test_a_chosen_profile_that_a_press_would_refuse_asks_for_another_choice(self):
        self.ok(self.setup(3, 4))                 # the user's choice, recorded
        f = self.dev.files
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[28020], bp.AMAP_OFS)    # the user gives key w of Standard (profile 3) an own action
        entries = bp.parse_assignment_map(f[amap])
        W = gamepad.KEYS["w"]
        f[amap] = bp.assignment_map([(k, a[0][1]) for k, a in entries if k != W],
                                    [(W, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])])
        why = ("profile 3 cannot get Standard: it was changed outside this tool after this tool changed it, and putting "
               "it back would undo that change")
        self.assertEqual(self.verdict_part(), f"needs a choice: gamepad.py setup --standard N --racing M ({why})")
        msg = self.setup()                        # the press it would ask for is refused
        self.assertIn("Profile 3 could not get Standard: it was changed outside this tool", msg)
        self.assertEqual(self.verdict_part(), f"needs a choice: gamepad.py setup --standard N --racing M ({why})")

    def test_no_free_profile_and_no_layout_asks_for_a_choice_not_the_button(self):
        v = gamepad.setup_verdict(True, ["typing"] * 5, dest={})
        self.assertEqual(v, ("needs the button again", None, "every profile from 2 to 5 carries your own key settings",
                             ""))
        self.assertEqual(gamepad.verdict_text(v), "needs a choice: gamepad.py setup --standard N --racing M (every "
                                                  "profile from 2 to 5 carries your own key settings)")


class Later:
    """Changes made in other software after a setup, for ReviewLayouts4 and its walk (a mixin of SetupBase)."""
    Z, V, W = ReviewLayouts.Z, ReviewLayouts.V, gamepad.KEYS["w"]
    proposal, dist, set_dist = ReviewLayouts.proposal, ReviewLayouts.dist, ReviewLayouts.set_dist
    analog = ReviewLayouts.analog

    def v1(self):
        """Set up with the first two-layout version: Standard on 3, Racing on 4."""
        old = layouts_v1(self.store)
        with mock.patch.object(gamepad, "layouts_dir", lambda: old):
            self.earlier()

    def own(self, pfid, key):
        """Key `key` of the profile sends Escape through a file of the user's own, in place of what it had."""
        f = self.dev.files
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap = bp.field(f[pfid], bp.AMAP_OFS)
        act = (key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])
        f[amap] = bp.assignment_map([], [act] + [e for e in bp.parse_assignment_map(f[amap]) if e[0] != key])

    def acts(self, pfid):
        f = self.dev.files
        return dict(bp.parse_assignment_map(f[bp.field(f[pfid], bp.AMAP_OFS)]))

    def km_on(self, fid, *keys):
        """Other software switches the keys' own function on again (Web Hub rewrites the key-mapping file)."""
        km = bytearray(self.dev.files[fid])
        for key in keys:
            km[2 + key] |= 1
        self.dev.files[fid] = bytes(km)


    def anew(self):
        """The dump on the keyboard and an empty data folder."""
        self.dev.files.clear()
        self.dev.files.update(self.orig)
        self.set_mode(0)
        for n in os.listdir(self.store):
            p = os.path.join(self.store, n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)


class ReviewLayouts4(Later, SetupBase):
    """An earlier review M1, M2, L1 (each failed before its fix)."""
    SET_UP = ReviewLayouts3.SET_UP

    def settled(self, note=""):
        """Status says set up with both layouts in place; one more press succeeds and writes nothing."""
        self.assertEqual(self.verdict_part(), f"{self.SET_UP}{note})")
        written, cycles = list(self.dev.written), list(self.cycles)
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Standard is already on profile 3 (Fn+E) and Racing is already on profile 4"),
                        msg)
        self.assertEqual((self.dev.written, self.cycles), (written, cycles))
        return msg

    KEEPS3 = "; profile 3 keeps the changes made to it outside this tool"
    SAID3 = "Profile 3 keeps the changes made to it outside this tool since this tool changed it."

    # ---- M1: an earlier version's layout stays where it is
    def test_m1_upgrade_after_a_later_actuation_change_keeps_both_layouts_in_place(self):
        self.v1()
        self.set_dist(28025, self.Z, 10)
        pr = self.proposal()
        self.assertEqual((pr["standard"], pr["racing"], pr["free"]), (3, 4, [4]))
        msg = self.setup()
        self.assertTrue(msg.startswith("OK Standard is now on profile 3 (Fn+E) and Racing is now on profile 4 (Fn+R)"),
                        msg)
        self.assertIn(self.SAID3, msg)
        self.assertEqual(self.dist(28025, self.Z), 10)
        self.settled(self.KEEPS3)
        self.assertEqual(self.unnamed(), [])
        self.ok(self.reset())
        self.assertEqual(self.changed(), [28025])
        self.assertEqual(self.dist(28025, self.Z), 10)

    def test_m1_an_upgrade_sets_every_stick_key_and_keeps_the_other_distances(self):
        every = sorted(bp.actuation_entries(self.orig[28025]))
        for keys in ([self.W], every):            # one stick key at 1.0 mm; every key of the profile
            with self.subTest(keys=len(keys)):
                self.anew()
                self.v1()
                for key in keys:
                    self.set_dist(28025, key, 10)
                msg = self.setup()
                self.ok(msg)
                (self.assertIn if keys == every else self.assertNotIn)(self.SAID3, msg)
                sticks = self.analog(28025)
                self.assertEqual(set(sticks.values()), {gamepad.ANALOG_DISTANCE})
                self.assertEqual({self.dist(28025, key) for key in every if key not in sticks}, {10 if keys == every else 20})
                self.settled(self.KEEPS3 if keys == every else "")
                self.ok(self.reset())
                self.assertEqual({self.dist(28025, key) for key in every}, {10 if keys == every else 20})

    def test_m1_upgrade_keeps_a_later_assignment(self):
        self.v1()
        self.own(28020, self.V)
        K = gamepad.KEYS
        self.assertFalse(self.verdict_part().startswith("needs a choice"), self.verdict_part())
        msg = self.setup()
        self.ok(msg)
        self.assertIn(self.SAID3, msg)
        acts = self.acts(28020)
        self.assertEqual(acts[self.V], [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])
        self.assertEqual([n for n in ("lshift", "e", "lctrl") if K[n] in acts], [])
        self.assertEqual([self.dist(28025, K[n]) for n in ("lshift", "capslock")],
                         [20, gamepad.ANALOG_DISTANCE])
        self.assertEqual([self.dev.files[28023][2 + K[n]] & 1 for n in ("lshift", "e", "lctrl", "capslock")], [0] * 4)
        self.assertEqual(self.unnamed(), [])
        self.settled(self.KEEPS3)

    def test_m1_a_layout_key_the_user_reassigned_is_never_taken_and_racing_stays(self):
        for before in (self.v1, lambda: self.ok(self.setup())):
            self.anew()
            before()
            self.own(28020, self.W)
            pr = self.proposal()
            self.assertEqual((pr["standard"], pr["racing"]), (3, 4))
            why = ("profile 3 cannot get Standard: it was changed outside this tool after this tool changed it, and "
                   "putting it back would undo that change")
            self.assertEqual(self.verdict_part(), f"needs a choice: gamepad.py setup --standard N --racing M ({why})")
            files = dict(self.dev.files)
            msg = self.setup()
            self.assertIn("Profile 3 could not get Standard", msg)
            self.assertEqual((self.dev.files, self.pid), (files, gamepad.PID_PAD))
            self.ok(self.setup(5, 4))             # what the line says to do works
            self.assertEqual(self.acts(28020)[self.W], [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])

    def test_m1_racing_of_0_2_0_stays_on_its_profile(self):
        path = os.path.join(self.store, "racing-0.2.0.json")
        with open(path, "w") as fh:
            fh.write(OLD_RACING)
        self.ok(gamepad.cmd_backup(None, 3, self.store))
        self.ok(self.run_cmd(gamepad.cmd_apply, path, 3, self.store))
        pr = self.proposal()
        self.assertEqual((pr["standard"], pr["racing"]), (4, 3))
        self.ok(self.setup())
        self.assert_set_up(4, 3)
        self.assert_back()

    def test_m1_racing_is_not_replaced_when_standard_has_no_profile(self):
        self.ok(self.setup())
        f = self.dev.files                        # the user takes Standard off profile 3 and gives it own settings
        for fid in (28020, 28023, 28025):
            f[fid] = self.orig[fid]
        self.set_dist(28025, self.Z, 10)
        self.assertEqual(self.verdict_part(), "needs a choice: gamepad.py setup --standard N --racing M (every profile "
                                              "from 2 to 5 carries your own key settings or a gamepad layout)")
        files = dict(f)
        msg = self.setup()
        self.assertTrue(msg.startswith("FAIL Every profile from 2 to 5 carries your own key settings or a gamepad layout, "
                                       "so nothing was changed; "), msg)
        self.assertEqual(f, files)
        self.ok(self.setup(3, 4))

    def test_m1_an_interrupted_upgrade_of_a_changed_profile_is_finished_in_place(self):
        self.v1()
        self.own(28020, self.V)
        self.set_dist(28025, self.W, 10)
        self.set_dist(28025, self.Z, 10)
        self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28023)
        self.assertIn("stopped half-way", self.setup())
        self.dev.heal()
        self.assertIn("a change to the keyboard was interrupted", self.verdict_part())
        self.ok(self.setup())
        self.assertEqual([self.dist(28025, key) for key in (self.W, self.Z, gamepad.KEYS["lshift"])],
                         [gamepad.ANALOG_DISTANCE, 10, 20])
        self.assertIn(self.V, self.acts(28020))
        self.settled(self.KEEPS3)

    # ---- M2: no status asks for a press that is refused
    def test_m2_own_assignment_and_actuation_then_the_mode_off_one_press_switches_it_on(self):
        self.ok(self.setup())
        self.own(28020, self.V)
        self.set_dist(28025, self.Z, 10)
        self.settled(self.KEEPS3)
        self.set_mode(0)
        self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again (gamepad mode is off"),
                        self.verdict_part())
        self.ok(self.setup())
        self.assertEqual((self.pid, self.dist(28025, self.Z)), (gamepad.PID_PAD, 10))
        self.settled(self.KEEPS3)

    def test_m2_own_assignment_and_a_rewritten_key_mapping_are_repaired_by_the_press(self):
        self.ok(self.setup())
        self.own(28020, self.V)
        self.km_on(28023, self.W)
        self.assertTrue(self.verdict_part().startswith("needs gamepad.py setup again (profile 3 is missing part of its "
                                                       "setup"), self.verdict_part())
        self.ok(self.setup())
        self.assertEqual(self.dev.files[28023][2 + self.W] & 1, 0)
        self.settled(self.KEEPS3)

    def test_m2_every_refusal_of_the_press_is_said_instead_of_the_button(self):
        """States a press refuses: the line names the profile and asks for another one, with the mode on or off, also
        while another profile has an interrupted change."""
        def cut(fid):
            return lambda: self.dev.files.__setitem__(fid, self.dev.files[fid][:20])

        def moved():                              # the profile's actuation file is another one now
            prof = bytearray(self.dev.files[28020])
            prof[24:26] = (28035).to_bytes(2, "little")
            self.dev.files[28020] = bytes(prof)
            self.km_on(28023, self.W)
        for name, change in (("key-mapping cut short", cut(28023)), ("another actuation file", moved)):
            for mode in (1, 0):
                for marker in (False, True):
                    with self.subTest(name=name, mode=mode, marker=marker):
                        self.anew()
                        self.earlier()
                        self.ok(self.setup())
                        change()
                        self.pid = gamepad.PID_PAD if mode else gamepad.PID_NORMAL
                        if marker:
                            with gamepad.Session() as k:
                                gamepad.write_marker(self.store, gamepad.profile_ctx(k, 1), "typing",
                                                     gamepad.find_backups(self.store, 28000)[0])
                        v = self.verdict_part()
                        self.assertTrue(v.startswith("needs a choice: gamepad.py setup --standard N --racing M (profile 3 "
                                                     "cannot get Standard: "), v)
                        self.assertTrue(self.setup().startswith("FAIL "))
                        self.ok(self.setup(5, 4))  # and that choice works

    # ---- L1: set up = a press writes nothing
    def test_l1_a_later_distance_of_a_stick_key_asks_for_the_button_and_is_set_again(self):
        """The user's rule of 2026-12-27; on that ground alone no layout moves, nothing is refused and nothing is said
        to be kept."""
        for d in (20, 10):                        # Racing's throttle, at the factory 2.0 mm or at the user's 1.0 mm
            with self.subTest(d):
                self.anew()
                self.ok(self.setup())
                good = dict(self.dev.files)
                self.set_dist(28035, self.W, d)
                pr = self.proposal()
                self.assertEqual((pr["standard"], pr["racing"], pr["since"], pr["custom"][4]), (3, 4, [], []))
                self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profile 4 is missing part of its setup)")
                msg = self.setup()
                self.ok(msg)
                self.assertNotIn("outside this tool", msg)
                self.assertEqual(self.dev.files[28035], good[28035])
                self.settled()
                self.set_dist(28035, self.W, d)
                self.ok(self.reset())             # without that press: the user's distance stays
                self.assertEqual(self.dist(28035, self.W), d)

    def test_l1_what_a_press_would_write_is_said_first(self):
        def factory():                            # every distance of profile 3 back at its original
            self.dev.files[28025] = self.orig[28025]
        for name, change, p in (("layout keys type again", lambda: self.km_on(28023, self.W), 3),
                                ("typing keys", lambda: self.km_on(28003, self.Z), 1),
                                ("factory distances", factory, 3)):
            with self.subTest(name):
                self.anew()
                self.earlier()
                self.ok(self.setup())
                good = dict(self.dev.files)
                change()
                self.assertEqual(self.verdict_part(), f"needs gamepad.py setup again (profile {p} is missing part of its "
                                                      f"setup)")
                self.ok(self.setup())
                self.assertEqual({x for x in good if good[x] != self.dev.files.get(x)} & {28023, 28003, 28025}, set())
                self.settled()

    def test_l1_the_order_of_the_assignments_is_no_reason_to_write(self):
        self.earlier()
        self.ok(self.setup())
        self.own(28000, self.V)                   # other software writes the user's key first
        for pfid in (28020, 28030, 28040):
            amap = bp.field(self.dev.files[pfid], bp.AMAP_OFS)
            self.dev.files[amap] = bp.assignment_map([], bp.parse_assignment_map(self.dev.files[amap])[::-1])
        self.settled()


FULL = os.path.join(gamepad.ROOT, "agent", "research", "full-backup-2026-12-27")


class PutBackDistances(Later, SetupBase):
    """Step 6 of the desktop window's task: other press distances set in Web Hub after a setup, then setup and reset."""
    SET_UP, settled = ReviewLayouts3.SET_UP, ReviewLayouts4.settled
    NEAR = gamepad.ANALOG_DISTANCE

    def web_hub(self, fid, d, but=None):
        """Web Hub writes a primary actuation file with 62 keys, not the 68 of the keyboard's own: every key at d."""
        a = self.dev.files[fid]
        keys = [a[i - 2:i] for i in list(bp.actuation_entries(a).values())[:62]]
        self.dev.files[fid] = a[:2] + bytes([62]) + b"".join(e + bytes([(but or {}).get(e[0], d)]) for e in keys)

    def all_at(self, fid):
        a = self.dev.files[fid]
        return {a[i] for i in bp.actuation_entries(a).values()}

    def test_a_file_of_62_keys_is_put_back(self):
        self.ok(self.setup())
        sticks = self.analog(28025)
        self.assertTrue(set(sticks) < set(list(bp.actuation_entries(self.orig[28025]))[:62]))
        self.web_hub(28025, 10, sticks)                    # every key but the sticks'
        self.web_hub(28035, 20, {**sticks, self.Z: 10})    # only key z
        msg = self.reset()
        self.ok(msg)
        self.assertEqual(self.kinds(), ["plain"] * 5)
        self.assertEqual((self.all_at(28025), len(self.dev.files[28025])), ({10}, 3 + 3 * 62))
        self.assertEqual((self.dist(28035, self.Z), set(self.analog(28035).values())), (10, {20}))
        self.assertEqual(self.changed(), [28025, 28035])

    def test_which_distance_a_stick_key_gets(self):
        """The one all others have, only when the user gave them that one since; a stick key elsewhere stays."""
        own = bytearray(self.dev.files[28025])             # before the first setup: w at 0.5 mm, z at 1.0 mm
        pos = bp.actuation_entries(own)
        own[pos[self.W]], own[pos[self.Z]] = 5, 10
        self.orig[28025] = self.dev.files[28025] = bytes(own)
        for name, d, but, want in (("all others at a new one", 12, {}, 12), ("they are not one", 12, {self.V: 13}, 5),
                                   ("one of them had it before", 10, {}, 5), ("a stick key elsewhere", 12, {self.W: 7}, 7)):
            with self.subTest(name):
                self.anew()
                self.ok(self.setup(3, 4))
                self.web_hub(28025, d, {**self.analog(28025), **but})
                self.ok(self.reset())
                self.assertEqual(self.dist(28025, self.W), want)

    def users(self):
        """Set up, then the four actuation files of the user's keyboard as Web Hub and a press on it left them."""
        if not os.path.isdir(FULL):
            self.skipTest("needs the developer's full keyboard backup (not in the public tree)")
        self.ok(self.setup())
        for fid in (28025, 28027, 28035, 28037):
            with open(os.path.join(FULL, f"{fid}.bin"), "rb") as f:
                self.dev.files[fid] = f.read()

    def test_the_users_own_files(self):
        self.users()
        sticks, before = set(self.analog(28025)), dict(self.dev.files)
        self.assertGreater(len(set(self.analog(28025).values())), 1)
        self.assertEqual(self.verdict_part(), "needs gamepad.py setup again (profiles 3 and 4 are missing part of their "
                                              "setup; profiles 3 and 4 keep the changes made to them outside this tool)")
        self.ok(self.setup())
        for fid in (28025, 28035):
            self.assertEqual(self.dev.files[fid], bp.actuation_file(before[fid], sticks, self.NEAR)[0])
            self.assertEqual(set(self.analog(fid).values()), {self.NEAR})
        self.assertEqual([x for x in (28027, 28037) if self.dev.files[x] != before[x]], [])
        self.settled("; profiles 3 and 4 keep the changes made to them outside this tool")
        for _ in range(2):                                 # and the whole way once more
            self.ok(self.reset())
            self.assertEqual(self.kinds(), ["plain"] * 5)
            for pfid in PROFILE_FIDS[2:4]:
                self.assertEqual(sends(self.dev.files, pfid, 0), sends(self.orig, pfid, 0))
            self.assertEqual((self.all_at(28025), self.all_at(28035)), ({10}, {10}))
            pr = self.proposal()
            self.assertEqual((pr["standard"], pr["racing"], pr["source"]), (3, 4, "proposal"))
            self.ok(self.setup())
            self.assertFalse(os.path.exists(os.path.join(self.store, gamepad.BEFORE_FILE)))
            self.assertEqual((set(self.analog(28025).values()), set(self.analog(28035).values())), ({self.NEAR},) * 2)
            self.settled()                                 # (their distances are the original of this setup)

    def test_the_users_own_files_put_back_without_a_setup_before(self):
        self.users()
        self.ok(self.reset())
        self.assertEqual((self.all_at(28025), self.all_at(28035)), ({10}, {10}))
        self.assertEqual((self.proposal()["standard"], self.proposal()["racing"]), (3, 4))

    # ---- a put-back that is cut off (review 6, M1)
    def left(self):
        """What the keyboard holds: every file but this tool's; of a profile file not the cookie (the time) and the map's id
        (this tool takes a free one), but the map itself with the bytes of the files it names. Not a map of the user's that no profile names now."""
        f = self.dev.files
        idle = {bp.field(self.orig[p], bp.AMAP_OFS) for p in PROFILE_FIDS} - {bp.field(f[p], bp.AMAP_OFS) for p in PROFILE_FIDS}
        self.assertEqual(self.unnamed(), [])
        out = {x: d[:2] + d[8:] if x in PROFILE_FIDS else d for x, d in f.items() if not bp.owned(x) and x not in idle}
        for p in PROFILE_FIDS:
            amap = bp.field(f[p], bp.AMAP_OFS)
            out[p, "map"] = sorted((key, [(a[0], f[a[1]], *a[2:]) for a in acts])
                                   for key, acts in (bp.parse_assignment_map(f[amap]) if amap else []))
        return out

    def cut_put_back(self, before, stride=1, places=()):
        """before(), then reset cut at each write step; the next reset, or setup, ends where the uninterrupted one does.
        places: setup's own choice (a reset that was cut off still has the recorded one, a finished one has not)."""
        def then_setup():
            return self.setup(*places)
        for second in (self.reset, then_setup):
            self.anew()
            before()
            self.dev.steps = 0
            self.ok(self.reset())
            total = self.dev.steps
            if second is not self.reset:
                self.ok(second())
            want = self.left()
            for n in range(1, total + 1, stride):
                with self.subTest(second=second.__name__, step=n, of=total):
                    self.anew()
                    before()
                    self.dev.steps = 0
                    self.dev.fault(tf.at_step(n))
                    self.reset()
                    self.dev.heal()
                    self.ok(second())
                    now = self.left()
                    self.assertEqual([x for x in {*now, *want} if now.get(x) != want.get(x)], [])
                    self.assertEqual(gamepad.read_markers(self.store), {})

    STEPS = 1 if os.environ.get("CLIPPER_FULL_WALK") == "1" else 5

    def test_a_put_back_cut_off_at_any_write_keeps_the_distances(self):
        def before():
            self.ok(self.setup())
            for fid in (28025, 28035):
                self.web_hub(fid, 10, self.analog(fid))
        self.cut_put_back(before, self.STEPS)

    def test_a_put_back_cut_off_at_any_write_keeps_assignments_and_switched_off_keys(self):
        """Profile 2 has a map of the user's own: a later assignment and a key switched off there are kept."""
        def before():
            self.ok(self.setup(2, 3))
            self.own(28010, self.V)
            self.web_hub(28015, 10, self.analog(28015))
            km = bytearray(self.dev.files[28013])
            km[2 + self.V] &= ~1                           # as Web Hub does for a key with an assignment
            self.dev.files[28013] = bytes(km)
        self.cut_put_back(before, self.STEPS, (2, 3))

    def test_a_put_back_without_a_backup_cut_off_at_any_write_keeps_the_distances(self):
        def before():
            self.ok(self.setup())
            for d in gamepad.find_backups(self.store, 28020):
                shutil.rmtree(d)
            with gamepad.Session() as k:                   # the copy as found, older than what Web Hub writes next
                gamepad.take_found(k, gamepad.profile_ctx(k, 3), self.store, "reset")
            self.web_hub(28025, 10, self.analog(28025))
        self.cut_put_back(before, self.STEPS, (3, 4))

    def test_a_marker_of_an_earlier_version_is_finished_from_its_backup(self):
        for kept in (None, [], {"28025": 5}, {"x": "00"}):
            with self.subTest(kept):
                self.anew()
                self.ok(self.setup())
                self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28023)
                self.assertIn("stopped half-way", self.reset())
                self.dev.heal()
                path = gamepad.marker_path(self.store, 28020)
                with open(path) as f:
                    m = json.load(f)
                m.pop("kept")
                with open(path, "w") as f:
                    json.dump(m if kept is None else {**m, "kept": kept}, f)
                self.ok(self.reset())
                self.assertEqual(self.changed(), [])

    def test_a_distance_on_a_key_only_the_earlier_layout_made_analog_is_kept(self):
        """Review 6, L1: the original has an action on e, so the first version's layout is put back before the new one."""
        self.dev.files.update({28060: bp.remap_file(bp.R_KEYBOARD, 0x29), 28061: bp.assignment_map([(gamepad.KEYS["e"], 28060)])})
        self.dev.files[28020] = bp.profile_file(self.dev.files[28020], 28061)
        self.orig = dict(self.dev.files)
        self.v1()
        self.set_dist(28025, gamepad.KEYS["lshift"], 10)
        msg = self.setup(3, 4)
        self.ok(msg)
        self.assertIn("Profile 3 keeps the changes made to it outside this tool", msg)
        self.assertEqual(self.dist(28025, gamepad.KEYS["lshift"]), 10)
        self.assertEqual(set(self.analog(28025).values()), {self.NEAR})

    # ---- where the layouts were before a reset
    def places(self):
        pr = self.proposal()
        return pr["standard"], pr["racing"], pr["source"]

    def test_a_setup_after_a_reset_goes_where_the_layouts_were(self):
        self.ok(self.setup(4, 3))
        self.ok(self.reset())
        self.assertEqual(self.places(), (4, 3, "proposal"))
        self.ok(self.reset())                              # nothing to put back: the record stays
        self.assertEqual(self.places(), (4, 3, "proposal"))
        self.set_dist(28035, self.Z, 10)                   # own distances: still
        self.assertEqual(self.places(), (4, 3, "proposal"))
        km = bytearray(self.dev.files[28033])
        km[2 + self.Z] &= ~1                               # a key switched off: own key settings, the present rule
        self.dev.files[28033] = bytes(km)
        self.assertEqual(self.places(), (3, None, "proposal"))
        self.dev.files[28033] = self.orig[28033]
        self.ok(self.setup())
        self.assert_set_up(4, 3)
        self.assertEqual(gamepad.read_before(self.store), {})

    def test_a_reset_cut_off_after_one_profile_keeps_both_places(self):
        for finish in (self.reset, None):
            with self.subTest(finish=bool(finish)):
                self.anew()
                self.ok(self.setup(4, 3))
                os.remove(os.path.join(self.store, gamepad.DEST_FILE))
                self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28030)      # 3 is back, 4 is not
                self.assertIn("stopped half-way", self.reset())
                self.dev.heal()
                self.assertEqual(self.kinds()[2], "plain")
                if finish:
                    self.ok(finish())
                self.assertEqual(self.places(), (4, 3, "proposal"))
                self.ok(self.setup())
                self.assert_set_up(4, 3)

    def test_a_setup_cut_off_after_a_reset_keeps_both_places(self):
        self.ok(self.setup(4, 3))
        self.ok(self.reset())
        self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28030)
        self.assertIn("stopped half-way", self.setup())
        self.dev.heal()
        self.assertEqual(self.places(), (4, 3, "proposal"))

    def test_a_new_choice_or_an_unusable_record_takes_the_records_place(self):
        path = os.path.join(self.store, gamepad.BEFORE_FILE)
        for raw in ("{", "[3, 4]", '{"standard": 4, "racing": 4}', '{"standard": true}', '{"other": 4}',
                    '{"standard": 9, "racing": 0}', '{"standard": 1}'):
            with open(path, "w") as f:
                f.write(raw)
            self.assertEqual(self.places(), (3, 4, "proposal"), raw)
        with open(path, "w") as f:
            f.write('{"standard": 4, "racing": 3}')
        self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN and f == 28040)
        self.assertIn("stopped half-way", self.setup(5, None))
        self.dev.heal()
        self.assertEqual(gamepad.read_before(self.store), {})
        self.assertEqual(self.places(), (5, None, "choice"))


class UpgradeWalk(Later, SetupWalk):
    """SetupWalk.walk over the upgrade of a profile that keeps the user's later changes (its layout is written over in
    place): interrupted at any step, the next press finishes it with the changes kept."""
    test_setup_from_nothing = test_setup_moves_the_layouts = test_setup_from_todays_keyboard = test_reset = None
    test_setup_from_an_earlier_version = None
    test_setup_makes_a_gamepad_without_copy_type = test_reset_makes_a_gamepad_without_copy_type = None
    test_setup_over_a_typing_profile_without_copy = test_setup_after_an_interrupted_run_without_backup = None

    def test_upgrade_in_place(self):
        def before():
            self.v1()
            self.own(28020, self.V)
            self.set_dist(28025, self.W, 10)
            self.set_dist(28025, self.Z, 10)

        def undo():                               # what the finished run left; then the dump for the walk's checks
            self.assertEqual(self.acts(28020)[self.V], [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])
            self.assertEqual([self.dist(28025, k) for k in (self.W, self.Z, gamepad.KEYS["lshift"],
                                                            gamepad.KEYS["capslock"])],
                             [gamepad.ANALOG_DISTANCE, 10, 20, gamepad.ANALOG_DISTANCE])
            self.assertEqual(self.unnamed(), [])
            self.assertIn("setup: set up (Standard on profile 3 (Fn+E) and Racing on profile 4 (Fn+R)", self.verdict())
            self.dev.files.clear()
            self.dev.files.update(self.orig)
        self.walk(before, self.setup, undo)


if __name__ == "__main__":
    unittest.main()
