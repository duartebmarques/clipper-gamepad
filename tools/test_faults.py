"""Reads and writes that fail at any step (agent/review/reviewer-typing.md H1, H2, M1-M5, L1, L2):
a FileDevice that times out on purpose, one test per finding, and a walk that interrupts apply, typing
and restore at every write step."""
import json, os, sys, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bragi_proto as bp
import gamepad
from test_gamepad import DeviceBase, FileDevice

WRITE_CMDS = {bp.C_SET, bp.C_CREATE, bp.C_DELETE, bp.C_WBEGIN, bp.C_WCHUNK}


class FaultDevice(FileDevice):
    """A FileDevice that fails on purpose. fault(pred, mode, times): each packet for which
    pred(cmd, fid, step) is true fails, `times` times (None: always):
      kill - that packet and every later one do nothing and get no answer (the run is cut off there:
             the process killed, the cable pulled, the session lost);
      drop - that packet does nothing and gets no answer; later ones work;
      lost - that packet is carried out but its answer is lost (a slow or busy keyboard).
    fid: the file a packet names or acts on (OPEN, CREATE, DELETE: its argument; WBEGIN, WCHUNK, READ,
    DESC, UNBIND: the open file), for GET and SET the property. step: the number of this packet among the
    write steps (SET, CREATE, DELETE, WBEGIN, WCHUNK, and an UNBIND that closes a write), counted from 1;
    0 for every other packet.
    A truncated write is committed as it is (the worst case; what the keyboard does is unknown)."""
    def __init__(self, files):
        super().__init__(files)
        self.pred = None
        self.dead = False
        self.steps = 0
        self.written = []           # file ids whose content changed, created or deleted, in order
        self.foreign = False        # True: another program's session (id 1) talks to the keyboard too

    def fault(self, pred, mode="kill", times=1):
        self.pred, self.mode, self.times, self.dead = pred, mode, times, False

    def heal(self):
        self.pred, self.dead = None, False

    def target(self, cmd, d):
        if cmd == bp.C_OPEN:
            return d[1] | d[2] << 8
        if cmd in (bp.C_CREATE, bp.C_DELETE, bp.C_GET, bp.C_SET):
            return d[0] | d[1] << 8
        return self.open

    def write(self, p):
        if self.dead:
            return
        cmd, d = p[3], bytes(p[4:])
        self.cur = d
        fid = self.target(cmd, d)
        step = 0
        if cmd in WRITE_CMDS or (cmd == bp.C_UNBIND and self.wbuf is not None):
            self.steps += 1
            step = self.steps
        if self.foreign:
            self.out.append(bytes([0, 0, 1, bp.C_PING, 0]) + bytes(59))
        if self.pred is not None and self.times != 0 and self.pred(cmd, fid, step):
            if self.times is not None:
                self.times -= 1
            if self.mode == "kill":
                self.dead = True
                return
            if self.mode == "drop":
                return
            self.do(p, cmd, fid)
            self.out.pop()
            return
        self.do(p, cmd, fid)

    def do(self, p, cmd, fid):
        if cmd in (bp.C_CREATE, bp.C_DELETE) or (cmd == bp.C_UNBIND and self.wbuf is not None):
            self.written.append(fid)            # also a write of the same bytes
        if cmd in (bp.C_OPEN, bp.C_SESSION):
            # assumed (not observed): opening a file, or a new session, drops a write left unfinished
            self.open = self.wbuf = None
        super().write(p)


def at_step(n):
    return lambda cmd, fid, step: step == n


class FaultBase(DeviceBase):
    def setUp(self):
        super().setUp()
        self.dev = FaultDevice(self.orig)
        for p in (mock.patch.object(bp.Kb, "TIMEOUT", 0.005),
                  mock.patch.object(gamepad, "set_mode", self.set_mode)):
            p.start()
            self.addCleanup(p.stop)
        self.cycles = []

    def set_mode(self, v, store=None):
        self.cycles.append(v)
        return True

    def pad(self):
        p = mock.patch.object(gamepad, "usb_pid", lambda: gamepad.PID_PAD)
        p.start()
        self.addCleanup(p.stop)

    def run_cmd(self, fn, *a):
        """-> the command's text, or the text of the exception it raised."""
        try:
            return fn(*a)
        except Exception as e:      # noqa: BLE001 - every failure is an outcome the test looks at
            return f"RAISED {type(e).__name__}: {e}"

    def typing(self, profile=None):
        return self.run_cmd(gamepad.cmd_typing, profile, self.store)

    def restore(self, profile):
        return self.run_cmd(gamepad.cmd_restore, None, profile, self.store)

    def broken_refs(self):
        """Files a profile names (pointer fields and its map's actions) that do not exist or are not whole."""
        f, bad = self.dev.files, []
        for pfid in bp.parse_profiles_list(f[15]):
            prof = f[pfid]
            if len(prof) != len(self.orig[pfid]):
                bad.append((pfid, "profile not whole"))
            for r in bp.profile_refs(prof):
                if r not in f:
                    bad.append((pfid, r, "missing"))
            km = bp.field(prof, bp.KEYMAP_OFS)
            if km in f and len(f[km]) != len(self.orig[km]):
                bad.append((pfid, km, "keymap not whole"))
            act = bp.field(prof, bp.ACTUATION_OFS)
            if act in f and len(f[act]) != len(self.orig[act]):
                bad.append((pfid, act, "actuation not whole"))
            amap = bp.field(prof, bp.AMAP_OFS)
            if amap in f:
                try:
                    entries = bp.parse_assignment_map(f[amap])
                except ValueError:
                    bad.append((pfid, amap, "map not whole"))
                    continue
                for _k, acts in entries:
                    for _fl, a, _o, _d in acts:
                        if a not in f:
                            bad.append((pfid, amap, a, "missing"))
                        elif a in bp.POOL and len(f[a]) != 10:
                            bad.append((pfid, amap, a, "remap not whole"))
        return bad

    def tool_files(self):
        return sorted(f for f in self.dev.files if bp.owned(f))


class Findings(FaultBase):
    """Each finding of the review, reproduced as it was found."""

    def test_h1_interrupted_typing_never_becomes_the_clean_backup(self):
        # H1: typing 1 stops on a write of the profile file or of the key-mapping file; the rerun must use
        # the backup from before (no new one "made now"), and restore must be byte for byte
        for fid in (28000, 28003):
            with self.subTest(stop_at=fid):
                self.setUp()
                self.dev.fault(lambda cmd, f, s, fid=fid: cmd == bp.C_WBEGIN and f == fid)
                self.assertTrue(self.typing(1).startswith("RAISED"))
                self.dev.heal()
                again = self.typing(1)
                self.assertTrue(again.startswith("OK"), again)
                self.assertNotIn("(made now)", again)
                self.assertTrue(self.restore(1).startswith("OK"))
                self.assertEqual(self.changed(), [])

    def test_h1_backup_command_after_an_interrupted_typing_is_refused(self):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_WBEGIN and f == 28003)
        self.typing(1)
        self.dev.heal()
        msg = self.run_cmd(gamepad.cmd_backup, None, 1, self.store)
        self.assertIn("interrupted", msg)
        self.assertEqual(len(gamepad.find_backups(self.store, 28000)), 1)

    def test_h2_unreadable_map_of_another_profile_stops_restore(self):
        self.typing(2)
        self.typing(3)
        p2map = bp.field(self.dev.files[28010], bp.AMAP_OFS)
        before = dict(self.dev.files)
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == p2map, "drop", None)
        msg = self.restore(3)
        self.assertIn("cannot read", msg)
        self.assertEqual(self.dev.files, before)                    # nothing written, nothing deleted
        self.assertEqual(self.broken_refs(), [])

    def test_h2_unreadable_map_of_another_profile_stops_typing(self):
        self.typing(2)
        p2map = bp.field(self.dev.files[28010], bp.AMAP_OFS)
        before = dict(self.dev.files)
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == p2map, "drop", None)
        msg = self.typing(3)
        self.assertIn("cannot read", msg)
        self.assertEqual(self.dev.files, before)
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == 15, "drop", None)
        self.assertIn("profiles list", self.restore(2))
        self.assertEqual(self.dev.files, before)

    def test_m1_a_live_map_is_never_rewritten_in_place(self):
        self.typing(1)
        f = self.dev.files
        mfid = bp.field(f[28000], bp.AMAP_OFS)
        entries = bp.parse_assignment_map(f[mfid])
        f[mfid] = bp.assignment_map([], [(k, a) for k, a in entries if k != 4])    # key 4 lost its entry
        # the second chunk of the next map write is lost
        # the second chunk of each map write is lost (the first try and the one sent again)
        self.dev.fault(lambda cmd, fid, s: cmd == bp.C_WCHUNK and fid in bp.POOL and len(self.dev.wbuf) == 114,
                       "drop", None)
        self.assertTrue(self.typing(1).startswith("RAISED"))
        self.assertEqual(self.broken_refs(), [])
        self.dev.heal()
        again = self.typing(1)
        self.assertTrue(again.startswith("OK"), again)
        self.assertTrue(self.restore(1).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_m2_a_pool_file_another_profile_names_is_never_written(self):
        self.typing(2)
        named = {a for _k, acts in bp.parse_assignment_map(self.dev.files[bp.field(self.dev.files[28010], bp.AMAP_OFS)])
                 for _f, a, _o, _d in acts if a in bp.POOL}
        self.dev.written = []
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == min(named), "drop", 1)
        self.typing(3)
        self.assertEqual(sorted(set(self.dev.written) & named), [])

    def test_m2_open_timeout_on_write_does_not_create(self):
        k = bp.Kb(self.dev)
        self.dev.files[31000] = b"x" * 10
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == 31000, "drop", 2)     # both tries
        with self.assertRaises(RuntimeError):
            k.write_file(31000, b"y" * 10)
        self.assertEqual(self.dev.written, [])                  # no CREATE (it is recorded), no write
        self.assertEqual(self.dev.files[31000], b"x" * 10)

    def test_m3_backup_missing_a_file_is_refused(self):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_OPEN and f == 28013, "drop", None)
        msg = self.run_cmd(gamepad.cmd_backup, None, 2, self.store)
        self.assertNotIn("OK", msg.split()[0])
        self.assertIn("28013", msg)
        self.assertEqual(gamepad.find_backups(self.store, 28010), [])

    def test_m3_incomplete_backup_folder_is_refused_and_named(self):
        gamepad.cmd_backup(None, 2, self.store)
        d = gamepad.find_backups(self.store, 28010)[0]
        os.remove(os.path.join(d, "28013.bin"))
        mp = os.path.join(d, "manifest.json")
        with open(mp) as f:
            man = json.load(f)
        man["files"] = [e for e in man["files"] if e["id"] != 28013]
        with open(mp, "w") as f:
            json.dump(man, f)
        for fn in (lambda: gamepad.cmd_apply(gamepad.DEFAULT_LAYOUT, 2, self.store), lambda: self.restore(2)):
            msg = self.run_cmd(fn)
            self.assertIn(d, msg)
            self.assertIn("28013", msg)
        self.assertEqual(self.changed(), [])
        os.remove(os.path.join(d, "28015.bin"))                 # a listed file gone
        self.assertIn(d, self.restore(2))

    def test_m3_backup_of_a_changed_profile_is_not_clean(self):
        man = {"files": [{"id": 28000}], "assignment_map_fid": 31086}
        self.assertFalse(gamepad.clean_backup(man))

    def test_m4_rerun_after_interruption_cycles_gamepad_mode(self):
        self.pad()
        # every write landed, then the run was cut off at the step that leaves host mode
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_SET and f == gamepad.P_MODE and self.dev.props[3] == 2)
        self.assertTrue(self.typing(1).startswith("RAISED"))
        self.assertEqual(self.cycles, [])
        self.dev.heal()
        again = self.typing(1)
        self.assertTrue(again.startswith("OK"), again)
        self.assertIn("gamepad mode cycled", again)
        self.assertEqual(self.cycles, [0, 1])

    def test_m5_host_mode_exit_keeps_the_real_error_and_says_so(self):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_WBEGIN and f == 28000)     # cut off on a write
        msg = self.typing(1)
        self.assertIn("begin 28000", msg)
        self.assertIn("host-controlled", msg)
        self.assertEqual(self.dev.props[3], 2)
        self.dev.heal()
        with mock.patch.object(gamepad, "pad_node", lambda: None):
            st = gamepad.cmd_status()
        self.assertIn("host-controlled", st)
        self.assertEqual(self.dev.props[3], 2)                  # status only reads
        self.assertTrue(self.typing(1).startswith("OK"))
        self.assertEqual(self.dev.props[3], 1)

    def test_m5_exit_tries_again(self):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_SET and f == gamepad.P_MODE and self.dev.props[3] == 2, "drop")
        self.assertTrue(self.typing(1).startswith("OK"))
        self.assertEqual(self.dev.props[3], 1)

    def test_typing_all_profiles_failure_names_done_and_not_done(self):
        self.pad()
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_WBEGIN and f == 28023, "drop", 2)    # both tries
        msg = self.typing()
        self.assertTrue(msg.startswith("FAIL"), msg)
        self.assertIn("profile 1: 61 keys type", msg)
        self.assertIn("profile 2: 57 keys type", msg)
        self.assertIn("not done: 3", msg)
        self.assertEqual(self.cycles, [0, 1])                   # the finished ones are loaded
        self.dev.heal()
        again = self.typing()
        self.assertTrue(again.startswith("OK"), again)
        for p in range(1, 6):
            self.assertTrue(self.restore(p).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_typing_all_skips_a_changed_profile_without_backup_and_goes_on(self):
        # the coordinator's item (frontend report): a profile with this tool's files but no backup from
        # before them is left alone, named with its reason; the others are set up, one mode cycle at the end
        import shutil
        self.assertTrue(self.typing(3).startswith("OK"))
        for d in gamepad.find_backups(self.store, 28020):
            shutil.rmtree(d)
        self.pad()
        msg = self.typing()
        self.assertTrue(msg.startswith("OK"), msg)
        for p in (1, 2, 4, 5):
            self.assertIn(f"profile {p}: ", msg)
        self.assertIn("left alone: 3 (changed by this tool, no backup from before)", msg)
        self.assertEqual(self.cycles, [0, 1])

    def test_busy_another_session_is_seen_before_writing(self):
        self.dev.foreign = True
        msg = self.typing(1)
        self.assertIn("busy with another program", msg)
        self.assertEqual(self.changed(), [])

    def test_busy_another_process_holds_the_interface(self):
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 4242)"], create=True):
            msg = self.typing(1)
        self.assertIn("busy with another program", msg)
        self.assertIn("brave (pid 4242)", msg)
        self.assertEqual(self.changed(), [])

    def test_l1_restore_with_a_user_map_outside_the_profile_region(self):
        f = self.dev.files
        self.assertNotIn(30990, f)
        f[30990] = bp.assignment_map([], [(42, [(1, 28046, 0x41, 0)])])   # a user map outside 28000-28099
        f[28000] = bp.profile_file(f[28000], 30990)
        self.orig = dict(f)
        self.assertTrue(self.typing(1).startswith("OK"))
        msg = self.restore(1)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertEqual(self.changed(), [])

    def test_l2_apply_over_typing_replaces_the_typing_assignments(self):
        self.typing(1)
        msg = self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        f = self.dev.files
        amap = bp.parse_assignment_map(f[bp.field(f[28000], bp.AMAP_OFS)])
        self.assertEqual([a for _k, acts in amap for a in acts if a[1] in bp.POOL], [])
        lkeys = {k for k, _t in gamepad.load_layout(gamepad.DEFAULT_LAYOUT)}
        self.assertEqual(f[28003], bp.keymap_file(self.orig[28003], sorted(lkeys)))
        self.assertTrue(self.restore(1).startswith("OK"))
        self.assertEqual(self.changed(), [])


class Review2(FaultBase):
    """The second review (agent/review/reviewer-typing-2.md): M1-M3, the test gaps of L7, L1, L2, L4."""

    def kill_at_keymap(self, profile=1, keymap=28003):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_WBEGIN and f == keymap)
        self.assertTrue(self.typing(profile).startswith("RAISED"))
        self.dev.heal()

    def drop_backups(self, pfid=28000):
        import shutil
        for d in gamepad.find_backups(self.store, pfid):
            shutil.rmtree(d)

    # M1: a marker whose backup folder is gone
    def test_m1_restore_uses_the_next_complete_clean_backup(self):
        import shutil
        self.kill_at_keymap()
        used = gamepad.read_markers(self.store)[28000]["backup"]
        other = os.path.join(self.store, "backup-copy-p1")
        shutil.copytree(used, other)
        shutil.rmtree(used)
        msg = self.restore(1)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn(other, msg)
        self.assertEqual(self.changed(), [])
        self.assertEqual(gamepad.read_markers(self.store), {})

    def test_m1_no_backup_left_names_the_marker_and_the_way_out(self):
        self.kill_at_keymap()
        self.drop_backups()
        before = dict(self.dev.files)
        mpath = gamepad.marker_path(self.store, 28000)
        for name, fn in (("typing", lambda: self.typing(1)), ("restore", lambda: self.restore(1)),
                         ("backup", lambda: self.run_cmd(gamepad.cmd_backup, None, 1, self.store)),
                         ("apply", lambda: self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 1, self.store))):
            with self.subTest(command=name):
                msg = fn()
                self.assertIn(mpath, msg)
                self.assertIn("gamepad.py clear-interrupted --profile 1", msg)
                self.assertIn("no other complete backup", msg)
                self.assertEqual(self.dev.files, before)
        self.assertTrue(os.path.exists(mpath))

    def test_m1_typing_all_lists_the_blocked_profile_and_goes_on(self):
        self.kill_at_keymap()
        self.drop_backups()
        msg = self.typing()
        self.assertTrue(msg.startswith("FAIL"), msg)
        self.assertIn("not done: 1 (", msg)
        self.assertIn("clear-interrupted --profile 1", msg)
        for p in (2, 3, 4, 5):
            self.assertIn(f"profile {p}: ", msg)
        self.assertLess(msg.rfind("profile 5: "), msg.find("not done: 1"))     # the panel reads parts before it
        for p in (2, 3, 4, 5):
            self.assertTrue(self.restore(p).startswith("OK"))

    def test_m1_clear_interrupted(self):
        self.kill_at_keymap()
        mpath = gamepad.marker_path(self.store, 28000)
        msg = self.run_cmd(gamepad.cmd_clear_interrupted, 1, self.store)
        self.assertIn("restore --profile 1", msg)                     # a way back exists: refused
        self.assertFalse(msg.startswith("OK"), msg)
        self.assertTrue(os.path.exists(mpath))
        self.drop_backups()
        before = dict(self.dev.files)
        msg = self.run_cmd(gamepad.cmd_clear_interrupted, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn(mpath, msg)
        self.assertFalse(os.path.exists(mpath))
        self.assertEqual(self.dev.files, before)                    # only the record goes
        self.assertTrue(self.run_cmd(gamepad.cmd_backup, None, 1, self.store).startswith("OK"))
        self.assertIn("no interrupted", self.run_cmd(gamepad.cmd_clear_interrupted, 1, self.store))

    # M2: the cookie
    def test_m2_typing_writes_a_new_cookie(self):
        self.assertTrue(self.typing(1).startswith("OK"))
        self.assertNotEqual(self.dev.files[28000][2:6], self.orig[28000][2:6])

    def test_m2_rerun_after_a_stop_before_the_cookie_write_finishes_it(self):
        seen = []

        def second_profile_write(cmd, f, s):
            if cmd == bp.C_WBEGIN and f == 28000:
                seen.append(s)
                return len(seen) == 2
            return False
        self.dev.fault(second_profile_write)
        self.assertTrue(self.typing(1).startswith("RAISED"))
        self.assertEqual(self.dev.files[28000][2:6], self.orig[28000][2:6])     # cut off before the cookie
        self.dev.heal()
        again = self.typing(1)
        self.assertTrue(again.startswith("OK"), again)
        self.assertNotIn("already so", again)
        self.assertNotEqual(self.dev.files[28000][2:6], self.orig[28000][2:6])
        self.assertEqual(gamepad.read_markers(self.store), {})
        self.assertIn("already so", self.typing(1))                 # with no marker it is

    # M3: a multi-packet file cut off
    def test_m3_a_cut_off_keymap_is_named(self):
        self.dev.fault(lambda cmd, f, s: cmd == bp.C_WCHUNK and f == 28003, "drop", None)
        msg = self.typing(1)
        self.assertTrue(msg.startswith("RAISED"), msg)
        self.assertNotIn("whole files", msg)
        self.assertIn("File 28003 may be cut off", msg)
        self.assertIn("gamepad.py restore --profile 1 repairs it", msg)
        self.dev.heal()
        self.assertTrue(self.restore(1).startswith("OK"))
        self.assertEqual(self.changed(), [])

    # L7: tests that could not fail
    def test_h1_marker_written_before_the_first_write(self):
        for name, cmd in (("typing", lambda: self.typing(1)),
                          ("apply", lambda: self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 1, self.store)),
                          ("restore", lambda: self.restore(1))):
            with self.subTest(command=name):
                self.setUp()
                if name != "typing":
                    self.assertTrue(self.typing(1).startswith("OK"))
                # the first file write of the command: a WBEGIN of anything
                self.dev.fault(lambda c, f, s: c == bp.C_WBEGIN)
                self.assertTrue(cmd().startswith("RAISED"))
                m = gamepad.read_markers(self.store).get(28000)
                self.assertIsNotNone(m)
                self.assertEqual(m["command"], name)
                self.assertTrue(os.path.isdir(m["backup"]))

    def test_m2_first_review_file_exists_timeout_is_not_absent(self):
        k = bp.Kb(self.dev)
        for fid, present in ((31000, False), (28000, True)):
            with self.subTest(fid=fid):
                self.dev.fault(lambda c, f, s, fid=fid: c == bp.C_OPEN and f == fid, "drop", 1)
                with self.assertRaises(bp.Unreadable):
                    k.file_exists(fid)
                self.dev.heal()
                self.assertEqual(k.file_exists(fid), present)

    def test_host_mode_without_a_marker_is_busy(self):
        self.dev.props[3] = 2
        msg = self.typing(1)
        self.assertIn("still in its writing mode, and no other program was found using it", msg)
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.dev.props[3], 2)

    # L1: a stale marker of another profile
    def test_l1_marker_of_another_profile_keeps_the_busy_check(self):
        gamepad.write_json(gamepad.marker_path(self.store, 28040), {
            "command": "typing", "profile": 5, "profile_fid": 28040, "backup": "/gone", "layout": None})
        self.dev.props[3] = 2
        msg = self.typing(1)
        self.assertIn("still in its writing mode, and no other program was found using it", msg)
        self.assertIn("profile 5", msg)
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.dev.props[3], 2)

    # L2: hand-edited or oddly named markers
    def test_l2_odd_markers(self):
        gamepad.write_json(gamepad.marker_path(self.store, 28000), {"backup": ["x"], "profile": 1})
        msg = self.typing(1)
        self.assertNotIn("TypeError", msg)
        self.assertIn("clear-interrupted --profile 1", msg)
        os.remove(gamepad.marker_path(self.store, 28000))
        with open(os.path.join(self.store, "pending-².json"), "w") as f:
            f.write("{}")
        self.assertEqual(gamepad.read_markers(self.store), {})
        with mock.patch.object(gamepad, "pad_node", lambda: None):
            st = gamepad.cmd_status(None, self.store)
        self.assertTrue(st.startswith("OK"), st)
        self.assertIn("ignored: pending-².json", st)
        self.assertTrue(self.typing(1).startswith("OK"))

    # L4: the first host-mode SET fails
    def test_l4_failed_host_mode_set_leaves_no_marker(self):
        self.dev.fault(lambda c, f, s: c == bp.C_SET and f == gamepad.P_MODE and self.dev.props[3] == 1, "drop", 1)
        self.assertTrue(self.typing(1).startswith("RAISED"))
        self.assertEqual(gamepad.read_markers(self.store), {})
        self.assertEqual(self.changed(), [])
        self.assertTrue(self.run_cmd(gamepad.cmd_backup, None, 1, self.store).startswith("OK"))


class Review3(FaultBase):
    """The third review (agent/review/reviewer-typing-3.md): M2, L4 and the surviving mutation C2."""
    kill_at_keymap, drop_backups = Review2.kill_at_keymap, Review2.drop_backups

    def sigkill_at_keymap(self, profile=1, keymap=28003):
        """A run killed hard at its keymap write: HostMode.__exit__ never runs (SIGKILL, power), so the
        keyboard stays host-controlled and no hostmode-left.json is written."""
        with mock.patch.object(gamepad.HostMode, "__exit__", lambda *a: False):
            self.kill_at_keymap(profile, keymap)
        self.assertEqual(self.dev.props[3], 2)
        self.assertFalse(gamepad.host_left(self.store))

    # M2: clear-interrupted keeps the knowledge that host mode is the tool's own
    def test_m2_write_after_keep_of_a_run_killed_in_host_mode_is_not_busy(self):
        self.sigkill_at_keymap()
        self.drop_backups()
        msg = self.run_cmd(gamepad.cmd_clear_interrupted, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("host-controlled mode", msg)
        self.assertEqual(self.dev.props[3], 2)                  # clear-interrupted only reads the keyboard
        with mock.patch.object(gamepad, "pad_node", lambda: None):
            self.assertIn("left by an interrupted run", gamepad.cmd_status(None, self.store))
        msg = self.typing(2)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertNotIn("busy", msg)
        self.assertEqual(self.dev.props[3], 1)
        self.assertFalse(gamepad.host_left(self.store))

    def test_m2_keep_in_self_operated_mode_writes_no_host_record(self):
        self.kill_at_keymap()
        self.drop_backups()
        self.assertTrue(gamepad.host_left(self.store))           # HostMode.__exit__ could not leave it
        self.dev.props[3] = 1                                   # then 'on' or 'off' put it back
        gamepad.clear_host_left(self.store)
        msg = self.run_cmd(gamepad.cmd_clear_interrupted, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertNotIn("host-controlled", msg)
        self.assertFalse(gamepad.host_left(self.store))

    def test_m2_marker_exists_before_the_switch_to_host_mode(self):
        for name, cmd in (("typing", lambda: self.typing(1)),
                          ("apply", lambda: self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 1, self.store)),
                          ("restore", lambda: self.restore(1))):
            with self.subTest(command=name):
                self.setUp()
                if name != "typing":
                    self.assertTrue(self.typing(1).startswith("OK"))
                seen = []
                mpath = gamepad.marker_path(self.store, 28000)

                def at_switch(c, f, s):
                    if c == bp.C_SET and f == gamepad.P_MODE and self.dev.cur[2] == 2:
                        seen.append(os.path.exists(mpath))
                    return False
                self.dev.fault(at_switch)
                msg = cmd()
                self.assertTrue(msg.startswith("OK"), msg)
                self.assertEqual(seen, [True])
                self.assertFalse(os.path.exists(mpath))

    def test_m2_failed_switch_puts_an_earlier_marker_back_as_it_was(self):
        self.kill_at_keymap()
        mpath = gamepad.marker_path(self.store, 28000)
        with open(mpath, "rb") as f:
            before = f.read()
        self.dev.fault(lambda c, f, s: c == bp.C_SET and f == gamepad.P_MODE and self.dev.props[3] == 1, "drop", 1)
        self.assertTrue(self.typing(1).startswith("RAISED"))
        with open(mpath, "rb") as f:
            self.assertEqual(f.read(), before)

    # L4 / C2: the fallback never takes a backup made after this tool changed the profile
    def test_l4_next_clean_backup_stops_at_a_non_clean_backup(self):
        import shutil
        self.assertTrue(self.typing(1).startswith("OK"))
        clean = gamepad.find_backups(self.store, 28000)
        self.assertTrue(self.run_cmd(gamepad.cmd_backup, None, 1, self.store).startswith("OK"))
        later = [d for d in gamepad.find_backups(self.store, 28000) if d not in clean]
        self.assertEqual(len(later), 1)
        self.assertFalse(gamepad.clean_backup(gamepad.manifest(later[0])))
        for d in clean:
            shutil.rmtree(d)
        self.assertEqual(gamepad.next_clean_backup(self.store, {"fid": 28000, "profile": 1}), (None, None))

    def test_l4_the_fallback_backup_is_named(self):
        import shutil
        for name, cmd in (("typing", lambda: self.typing(1)), ("restore", lambda: self.restore(1)),
                          ("apply", lambda: self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, 1, self.store))):
            with self.subTest(command=name):
                self.setUp()
                self.kill_at_keymap()
                used = gamepad.read_markers(self.store)[28000]["backup"]
                other = os.path.join(self.store, "backup-copy-p1")
                shutil.copytree(used, other)
                shutil.rmtree(used)
                msg = cmd()
                self.assertTrue(msg.startswith("OK"), msg)
                created = gamepad.manifest(other)["created"]
                self.assertIn(f"the interrupted run's backup ({used}) could not be used, so backup {other} "
                              f"(made {created}) was used", msg)
                self.assertNotIn("could not be used", self.restore(1))       # no marker: no note


def same_twice(dev, n):
    """The packet of write step n fails, and so does the same packet when it is sent again (the same
    command, file, value or chunk position): write_file's second try fails like the first."""
    sig = []

    def here(cmd, fid):
        d = dev.cur
        return (cmd, fid, d[2] if cmd == bp.C_SET else None,
                len(dev.wbuf) if cmd == bp.C_WCHUNK and dev.wbuf is not None else None)

    def pred(cmd, fid, step):
        if step == n:
            sig.append(here(cmd, fid))
            return True
        return bool(step) and bool(sig) and here(cmd, fid) == sig[0]
    return pred


class Walk(FaultBase):
    """Every write step of apply, typing (one profile, all profiles) and restore, interrupted in each of
    the three ways: then every profile points at files that exist and are whole; running the command
    again completes; restore then gives back the original dump byte for byte, with none of this tool's
    files, no marker and the keyboard self-operated.
    The self-test takes the first 8 and the last 16 steps (host mode, the map, the pointer, the user's
    files, the deletes) and every STRIDE-th step between (a different residue per mode); CLIPPER_FULL_WALK=1 walks every step in every mode
    (about 3000 runs, a few minutes)."""
    MODES = ("kill", "drop", "lost", "drop twice")
    STRIDE = 1 if os.environ.get("CLIPPER_FULL_WALK") == "1" else 8

    def setUp(self):
        super().setUp()
        p = mock.patch.object(bp.Kb, "TIMEOUT", 0.001)
        p.start()
        self.addCleanup(p.stop)

    def fresh(self):
        import tempfile
        self.dev = FaultDevice(self.orig)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = tmp.name

    def ok(self, msg, what):
        self.assertTrue(msg.startswith("OK"), f"{what}: {msg}")

    def walk(self, before, command, undo):
        """before(): set-up commands; command(): the command walked; undo(): restores of every profile."""
        self.fresh()
        before()
        self.dev.steps = 0
        self.ok(command(), "clean run")
        total = self.dev.steps
        self.assertGreater(total, 3)
        for i, mode in enumerate(self.MODES):
            for n in [n for n in range(1, total + 1) if n % self.STRIDE == (3 * i) % self.STRIDE
                      or n <= 8 or n > total - 16]:
                with self.subTest(mode=mode, step=n, of=total):
                    self.fresh()
                    before()
                    self.dev.steps = 0
                    if mode == "drop twice":            # the packet and the same packet sent again
                        self.dev.fault(same_twice(self.dev, n), "drop", 2)
                    else:
                        self.dev.fault(at_step(n), mode)
                    first = command()
                    self.dev.heal()
                    self.cut_off_is_named(first)
                    self.ok(command(), f"rerun after {first}")
                    self.assertEqual(self.broken_refs(), [])
                    undo()
                    self.assertEqual(self.changed(), [])
                    self.assertEqual(self.tool_files(), [])
                    self.assertEqual(gamepad.read_markers(self.store), {})
                    self.assertFalse(gamepad.host_left(self.store))
                    self.assertEqual(self.dev.props[3], 1)
        return total

    def cut_off_is_named(self, first):
        """Every profile points at existing files; one that is not whole is named in the text as cut off,
        with the command that repairs it (setup or reset when that was run); the text claims whole files only when they are."""
        refs = self.broken_refs()
        for r in refs:
            self.assertTrue(r[-1].endswith("not whole") and len(r) == 3, (r, first))
            self.assertIn(f"File {r[1]} may be cut off", first)
            self.assertRegex(first, r"gamepad\.py (restore --profile \d|reset|setup) repairs it")
        if "whole files" in first:
            self.assertEqual(refs, [], first)

    def restores(self, *profiles):
        def undo():
            for p in profiles:
                self.ok(self.restore(p), f"restore {p}")
        return undo

    def test_typing_one_profile(self):
        self.walk(lambda: None, lambda: self.typing(1), self.restores(1))

    def test_typing_all_profiles(self):
        self.walk(lambda: None, lambda: self.typing(), self.restores(1, 2, 3, 4, 5))

    def apply(self, p):
        return self.run_cmd(gamepad.cmd_apply, gamepad.DEFAULT_LAYOUT, p, self.store)

    def test_apply(self):
        self.walk(lambda: self.ok(gamepad.cmd_backup(None, 2, self.store), "backup"),
                  lambda: self.apply(2), self.restores(2))

    def test_apply_over_typing(self):
        self.walk(lambda: self.ok(self.typing(1), "typing"), lambda: self.apply(1), self.restores(1))

    def test_restore_of_one_of_two_typing_profiles(self):
        self.walk(lambda: (self.ok(self.typing(1), "typing 1"), self.ok(self.typing(3), "typing 3")),
                  lambda: self.restore(1), self.restores(3))

    def test_restore_after_apply(self):
        self.walk(lambda: (self.ok(gamepad.cmd_backup(None, 2, self.store), "backup"), self.ok(self.apply(2), "apply")),
                  lambda: self.restore(2), lambda: None)


if __name__ == "__main__":
    unittest.main()
