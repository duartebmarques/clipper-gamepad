"""Unit tests of decky/main.py with the device layer (tools/gamepad.py's device calls) mocked.
Run: python3 -m unittest discover -s decky/tests -p 'test_*.py'"""
import asyncio, json, logging, os, re, shutil, sys, tempfile, threading, types, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
DECKY = os.path.dirname(HERE)
sys.modules.setdefault("decky", types.SimpleNamespace(logger=logging.getLogger("decky-test")))
sys.path.insert(0, DECKY)
import main            # noqa: E402
import gamepad         # noqa: E402  (main put tools/ on sys.path)

logging.getLogger("decky-test").disabled = True
REAL_SESSION = gamepad.Session


def run(coro):
    return asyncio.run(coro)


class FakeKb:
    def __init__(self, active=1):
        self.active = active

    pad = None                  # property 0x011a: not read
    physical = 2                # property 0x0041: 2 = ISO

    def use_cache(self):
        pass

    def get(self, prop):
        if prop == gamepad.P_PHYS_LAYOUT:
            return None if self.physical is None else [self.physical, 0]
        if prop == gamepad.P_GAMEPAD:
            return self.pad and [self.pad, 0]
        if prop in gamepad.GAME_PROPS:
            return None             # not read
        assert prop == gamepad.P_ACTIVE
        return None if self.active is None else [self.active - 1, 0]


class FakeSession:
    def __init__(self, kb):
        self.kb = kb

    def __enter__(self):
        return self.kb

    def __exit__(self, *exc):
        return False


def ctx_for(p):
    return {"profile": p, "fid": 28000 + 10 * (p - 1), "amap_fid": 28123 if p == 2 else 28050,
            "plist": [28000 + 10 * i for i in range(5)],
            "keymap_fid": 28001, "prof": bytes([p])}


WORDS = {1: "plain", 2: "gamepad", 3: "plain", 4: "gamepad", 5: "typing"}


def layout_for(_k, ctx):
    if ctx["profile"] == 2:
        return {"kind": "ours", "keys": 23, "map": 28123}
    if ctx["profile"] == 3:
        return {"kind": "none", "keys": 0, "map": None}
    if ctx["profile"] == 4:
        return {"kind": "ours", "keys": None, "map": 28120}
    return {"kind": "other", "keys": 4, "map": 28050}


FAKE_PR = {"standard": 3, "racing": 4, "source": "proposal", "free": [3, 4], "custom": {1: [], 2: ["keys"], 3: [], 4: [],
                                                                                  5: ["unknown"]}, "on": {}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"DECKY_USER_HOME": self.tmp.name,
               "DECKY_PLUGIN_SETTINGS_DIR": os.path.join(self.tmp.name, "settings")}
        self.patches = [mock.patch.dict(os.environ, env),
                        mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL),
                        mock.patch.object(gamepad, "Session", lambda: FakeSession(FakeKb(2))),
                        mock.patch.object(gamepad, "profile_ctx", lambda k, p=None: ctx_for(p)),
                        mock.patch.object(gamepad, "layout_of", layout_for),
                        mock.patch.object(gamepad, "profile_word", lambda k, prof: WORDS[prof[0]]),
                        mock.patch.object(gamepad, "find_backups",
                                          lambda store, fid: ["b"] if fid == 28010 else []),
                        mock.patch.object(gamepad.osplat, "vendor_holders", return_value=[]),
                        mock.patch.object(gamepad, "setup_facts", lambda k, plist, store: []),
                        mock.patch.object(gamepad, "press_facts", lambda k, plist, store, dest: {}),
                        mock.patch.object(gamepad, "proposal", lambda k, plist, store, markers=None: dict(FAKE_PR))]
        for p in self.patches:
            p.start()
        self.plugin = main.Plugin()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()


class Status(Base):
    def test_full(self):
        r = run(self.plugin.status(True))
        self.assertTrue(r["ok"])
        self.assertEqual((r["mode"], r["pid"], r["active_profile"], r["busy"]), ("normal", "2b31", 2, False))
        pr = r["profiles"]
        self.assertEqual(sorted(pr), ["1", "2", "3", "4", "5"])
        self.assertEqual(pr["2"]["layout"], "ours (23 keys)")
        self.assertTrue(pr["2"]["backup"])
        self.assertFalse(pr["1"]["backup"])
        self.assertEqual(pr["3"]["layout"], "none")
        self.assertEqual(pr["4"]["layout"], "ours (unknown keys)")   # unknown stays unknown (CQ5)
        self.assertEqual(pr["1"]["layout"], "other (not made by this tool)")
        self.assertEqual([pr[str(p)]["word"] for p in range(1, 6)], ["plain", "gamepad", "plain", "gamepad", "typing"])
        self.assertEqual(pr["5"]["layout"], "typing")                 # not "other (4 keys)" or "ours (N keys)"

    def test_quick_poll_keeps_cached_profiles(self):
        full = run(self.plugin.status(True))
        with mock.patch.object(gamepad, "profile_ctx", side_effect=AssertionError("no profile reads")):
            r = run(self.plugin.status(False))
        self.assertEqual(r["profiles"], full["profiles"])

    def test_write_makes_next_poll_full(self):
        run(self.plugin.status(True))
        calls = []
        real = gamepad.profile_ctx
        with mock.patch.object(gamepad, "profile_ctx", lambda k, p=None: calls.append(p) or real(k, p)):
            run(self.plugin.status(False))
            self.assertEqual(calls, [])
            with mock.patch.object(gamepad, "cmd_backup", return_value="OK backup"):
                run(self.plugin.backup(2))
            run(self.plugin.status(False))
            self.assertEqual(calls, [1, 2, 3, 4, 5, 1])         # 1 again: the profiles list for the proposal
            run(self.plugin.status(False))
            self.assertEqual(len(calls), 6)

    def test_gamepad_mode_and_unknown_active(self):
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_PAD), \
             mock.patch.object(gamepad, "Session", lambda: FakeSession(FakeKb(None))):
            r = run(self.plugin.status(False))
        self.assertEqual((r["mode"], r["active_profile"]), ("gamepad", None))
        self.assertIn("profile unknown", r["message"])

    def test_absent(self):
        with mock.patch.object(gamepad, "usb_pid", return_value=None):
            r = run(self.plugin.status(True))
        self.assertFalse(r["ok"])
        self.assertEqual(r["mode"], "absent")
        self.assertEqual(r["message"], main.MSG_ABSENT)

    def test_device_error_is_a_message(self):
        def boom():
            raise OSError(5, "Input/output error")
        with mock.patch.object(gamepad, "Session", boom):
            r = run(self.plugin.status(True))
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], main.MSG_IO)              # no OSError/Errno text (Q5)

    def test_session_start_failure(self):
        class Taken:                       # the real Session; the session start gets no reply of ours
            foreign = 0                    # packets seen of another program

            def start(self):
                raise RuntimeError("session start failed: b'\\x00\\x01'")

            def stop(self):
                pass

            def close(self):
                pass
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL), \
             mock.patch.object(gamepad.bp, "Kb", Taken), mock.patch.object(gamepad, "Session", REAL_SESSION):
            for foreign, said in ((1, main.MSG_SESSION),
                                  (0, "The keyboard does not answer. Replug it, then try again.")):   # F4: none is blamed
                Taken.foreign = foreign
                r = run(self.plugin.status(True))
                self.assertFalse(r["ok"])
                self.assertEqual(r["message"], said)              # no raw bytes (Q6)

    def test_backup_date_of_first_backup(self):
        d = os.path.join(main.store(), "backup-x")
        os.makedirs(d)
        with open(os.path.join(d, "manifest.json"), "w") as f:
            json.dump({"created": "2026-12-12T19:05:42+00:00"}, f)
        with mock.patch.object(gamepad, "find_backups", lambda store, fid: [d] if fid == 28010 else []):
            r = run(self.plugin.status(True))
        self.assertEqual(r["profiles"]["2"]["backup_date"], "2026-12-12 19:05")
        self.assertIsNone(r["profiles"]["1"]["backup_date"])

    def test_profile_read_refused(self):
        def ctx(k, p=None):
            if p == 5:
                raise gamepad.Refused("profile 5 does not exist (the keyboard has 4)")
            return ctx_for(p)
        with mock.patch.object(gamepad, "profile_ctx", ctx):
            r = run(self.plugin.status(True))
        self.assertTrue(r["ok"])
        self.assertEqual(r["profiles"]["5"]["layout"], "unknown")
        self.assertEqual(r["profiles"]["5"]["word"], "unknown")
        self.assertIsNone(r["profiles"]["5"]["backup"])
        self.assertIn("does not exist", r["profiles"]["5"]["error"])

    def test_busy_returns_cached(self):
        run(self.plugin.status(True))
        self.plugin.lock.acquire()
        try:
            r = run(self.plugin.status(False))
            w = run(self.plugin.backup(2))
        finally:
            self.plugin.lock.release()
        self.assertTrue(r["busy"])
        self.assertEqual(r["active_profile"], 2)
        self.assertFalse(w["ok"])
        self.assertIn("busy", w["message"])


class Mode(Base):
    HUB = "(gamepad.web_hub_text, read from the keyboard: OneButton)"

    def setUp(self):
        super().setUp()
        p = mock.patch.object(gamepad, "web_hub_text", lambda off, back: self.HUB)
        p.start()
        self.addCleanup(p.stop)

    def test_on_calls_onoff(self):
        with mock.patch.object(gamepad, "cmd_onoff", return_value="OK pid=2b53 mode=gamepad") as m:
            r = run(self.plugin.set_mode(True))
        m.assert_called_once_with(1)
        self.assertEqual(r, {"ok": True, "message": main.MSG_PAD_ON})

    def test_on_already_is_checked_for_the_other_keys(self):
        kb = FakeKb()
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_PAD), \
             mock.patch.object(gamepad, "Session", lambda: FakeSession(kb)), \
             mock.patch.object(gamepad, "cmd_onoff", return_value="OK pid=2b53 mode=gamepad") as m:
            kb.pad = 9
            self.assertEqual(run(self.plugin.set_mode(True)), {"ok": True, "message": main.MSG_PAD_ON})
            m.assert_not_called()
            kb.pad = 1                              # as an earlier version set it
            self.assertEqual(run(self.plugin.set_mode(True)), {"ok": True, "message": main.MSG_PAD_ON})
            m.assert_called_once_with(1)
            m.return_value = "FAIL pid=2b53 mode=gamepad"           # its value was not read back, now it reads 1
            self.assertEqual(run(self.plugin.set_mode(True)), {"ok": False, "message": main.MSG_PAD_SILENT})
            kb.pad = None
            with mock.patch.object(gamepad.time, "sleep"):
                self.assertEqual(run(self.plugin.set_mode(True)), {"ok": False, "message": main.MSG_PAD_UNSURE})

    def test_web_hub(self):
        value = [0]                                 # property 0x011a as read, before and after the switch
        with mock.patch.object(gamepad, "read_pad_value", lambda tries=1: value.pop(0)), \
             mock.patch.object(gamepad, "set_mode", return_value=True) as m:
            self.assertEqual(run(self.plugin.web_hub()), {"ok": True, "message": self.HUB})
            m.assert_not_called()                   # off already
            with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_PAD):
                value += [9, 0, 9, 9]
                self.assertEqual(run(self.plugin.web_hub()), {"ok": True, "message": self.HUB})
                m.assert_called_once_with(0)
                m.return_value = False
                self.assertEqual(run(self.plugin.web_hub()), {"ok": False, "message": main.MSG_WEB_HUB_FAILED})
                m.side_effect = gamepad.Busy("the keyboard is busy with another program; try again")
                r = run(self.plugin.web_hub())
                self.assertEqual((r["ok"], r["message"]), (False, main.MSG_SESSION + " " + main.MSG_WEB_HUB_FAILED))
        with mock.patch.object(gamepad, "usb_pid", return_value=None):
            self.assertEqual(run(self.plugin.web_hub()), {"ok": False, "message": main.MSG_ABSENT})

    def failing_switch(self, error, before, after, value, on=None):
        """The panel's reply when the switch raises error: USB id before and after it, property 0x011a as read then
        (an exception: not readable). on None: the Web Hub button."""
        pid = [before]

        def cmd(*_a, **_kw):
            pid[0] = after
            raise error

        def read(tries=1):
            if isinstance(value, Exception):
                raise value
            return value
        with mock.patch.object(gamepad, "usb_pid", lambda: pid[0]), mock.patch.object(gamepad, "wait_for"), \
             mock.patch.object(gamepad, "cmd_webhub", cmd), mock.patch.object(gamepad, "cmd_onoff", cmd), \
             mock.patch.object(gamepad, "read_pad_value", read), \
             mock.patch.object(gamepad, "Session", lambda: FakeSession(FakeKb())):
            return run(self.plugin.web_hub() if on is None else self.plugin.set_mode(on))

    def test_a_failed_switch_says_what_the_keyboard_is_in(self):
        pad, normal = gamepad.PID_PAD, gamepad.PID_NORMAL
        busy, io = gamepad.Busy(gamepad.BUSY), RuntimeError("no reply")
        session, no_io = main.MSG_SESSION + " ", main.MSG_IO + " "
        still_on = "Gamepad mode is still on, so Web Hub does not find the keyboard. Try again."
        unsure = "Whether Gamepad mode is off could not be confirmed. Try again."
        for name, args, ok, said in (
                ("hub, before the switch", (busy, pad, pad, busy), False, session + still_on),
                ("hub, before the switch, no reply", (io, pad, pad, 9), False, no_io + still_on),
                ("hub, after it landed", (io, pad, normal, 0), True, self.HUB),
                ("hub, after it, busy", (busy, pad, normal, busy), False, session + unsure),
                ("hub, after it, no answer", (io, pad, normal, None), False, no_io + unsure),
                ("hub, keyboard gone", (io, pad, None, None), False, main.MSG_GONE),
                ("hub, no answer at all", (gamepad.NoAnswer(gamepad.NO_ANSWER), pad, pad, busy), False, "The keyboard does "
                 "not answer. Replug it, then try again. Gamepad mode is still on, so Web Hub does not find the keyboard."),
                ("hub, value 2 kept", (io, normal, normal, 2), False, no_io + still_on),
                ("off, before the switch", (busy, pad, pad, busy, False), False,
                 session + "Gamepad mode did not switch off; it is still on. Try again."),
                ("off, after it landed", (io, pad, normal, busy, False), True, main.MSG_PAD_OFF),
                ("on, before the switch", (busy, normal, normal, busy, True), False,
                 session + "Gamepad mode did not switch on; it is off. Try again."),
                ("on, after it landed", (io, normal, pad, 9, True), True, main.MSG_PAD_ON),
                ("on, after it, unread", (io, normal, pad, busy, True), False, no_io + main.MSG_PAD_UNSURE),
                ("on, keyboard gone", (io, normal, None, None, True), False, main.MSG_GONE)):
            with self.subTest(name):
                self.assertEqual(self.failing_switch(*args), {"ok": ok, "message": said})

    def test_a_switch_that_lost_its_reply_is_waited_for(self):
        """The SET landed but its reply did not arrive: the keyboard still shows the old USB id for a moment."""
        pid = [gamepad.PID_PAD]

        def reconnects(want, timeout=20):
            pid[0] = want
            return True
        with mock.patch.object(gamepad, "usb_pid", lambda: pid[0]), \
             mock.patch.object(gamepad, "wait_for", reconnects), \
             mock.patch.object(gamepad, "cmd_webhub", side_effect=RuntimeError("SET 0x11a=0: no reply")), \
             mock.patch.object(gamepad, "read_pad_value", lambda tries=1: 0):
            self.assertEqual(run(self.plugin.web_hub()), {"ok": True, "message": self.HUB})

    def test_web_hub_read_back_fails_after_the_switch(self):
        """The tool's own command: the switch landed, its read-back finds no answer and calls it a failure."""
        for later, want in ((0, {"ok": True, "message": self.HUB}),
                            (None, {"ok": False, "message": "Whether Gamepad mode is off could not be confirmed. Try "
                                                            "again."})):
            value = [9, None, later]
            with mock.patch.object(gamepad, "read_pad_value", lambda tries=1: value.pop(0)), \
                 mock.patch.object(gamepad, "set_mode", return_value=True):
                self.assertEqual(run(self.plugin.web_hub()), want)

    def test_already(self):
        with mock.patch.object(gamepad, "cmd_onoff") as m:
            r = run(self.plugin.set_mode(False))
        m.assert_not_called()
        self.assertEqual(r, {"ok": True, "message": main.MSG_PAD_OFF})

    def test_fail_reenumeration(self):
        with mock.patch.object(gamepad, "cmd_onoff", return_value="FAIL pid=None mode=normal"), \
             mock.patch.object(gamepad, "usb_pid", side_effect=[gamepad.PID_NORMAL, None]):
            r = run(self.plugin.set_mode(True))
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], main.MSG_GONE)
        with mock.patch.object(gamepad, "cmd_onoff", return_value="FAIL pid=2b31 mode=normal"):
            r = run(self.plugin.set_mode(True))
        self.assertEqual(r["message"], "Gamepad mode did not switch on; it is off. Try again.")

    def test_bad_arg(self):
        for bad in ("yes", 1, None):
            r = run(self.plugin.set_mode(bad))
            self.assertFalse(r["ok"])
            self.assertIn("true or false", r["message"])

    def test_absent(self):
        with mock.patch.object(gamepad, "usb_pid", return_value=None):
            r = run(self.plugin.set_mode(True))
        self.assertEqual(r, {"ok": False, "message": main.MSG_ABSENT})

    def test_unplugged_during_write(self):     # Session refuses when the keyboard vanished
        with mock.patch.object(gamepad, "usb_pid", return_value=None), \
             mock.patch.object(gamepad, "Session", REAL_SESSION):
            r = run(self.plugin.backup(2))
        self.assertEqual(r, {"ok": False, "message": main.MSG_ABSENT + " " + main.NOT_SAVED})     # W4


class Layouts(Base):
    def test_lists_shipped_layouts(self):
        r = run(self.plugin.list_layouts())
        self.assertTrue(r["ok"])
        self.assertIn({"name": "racing", "keys": 28, "error": None}, r["layouts"])

    def test_invalid_layout_listed_with_error(self):
        d = tempfile.mkdtemp(dir=self.tmp.name)
        with open(os.path.join(d, "bad.json"), "w") as f:
            f.write('{"W": "rt"}')
        with mock.patch.object(main, "LAYOUT_DIR", d):
            r = run(self.plugin.list_layouts())
        self.assertEqual(r["layouts"][0]["name"], "bad")
        self.assertIsNone(r["layouts"][0]["keys"])
        self.assertIn("unknown key 'W'", r["layouts"][0]["error"])

    def test_missing_dir(self):
        with mock.patch.object(main, "LAYOUT_DIR", os.path.join(self.tmp.name, "nope")):
            r = run(self.plugin.list_layouts())
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], main.MSG_NO_LAYOUTS)       # no path (Q8)


class Writes(Base):
    def test_backup(self):
        with mock.patch.object(gamepad, "cmd_backup", return_value="OK backup of profile 2 in X") as m:
            r = run(self.plugin.backup(2))
        m.assert_called_once_with(None, 2, os.path.join(self.tmp.name, ".local", "share", "clipper-gamepad"))
        self.assertEqual(r, {"ok": True, "message": "Backup of profile 2 saved"})   # no file id, no path (U11)

    def test_profile_checked(self):
        for bad in (0, 6, "2", True, None, 2.0):
            for call in (lambda p: self.plugin.backup(p), lambda p: self.plugin.restore(p),
                         lambda p: self.plugin.apply("racing", p)):
                r = run(call(bad))
                self.assertFalse(r["ok"], bad)
                self.assertIn("The profile must be a number from 1 to 5, not ", r["message"])

    def test_apply_refuses_unknown_layout(self):
        with mock.patch.object(gamepad, "cmd_apply") as m:
            for bad in ("../tools/x", "racing.json", "/etc/passwd", "", None):
                r = run(self.plugin.apply(bad, 2))
                self.assertFalse(r["ok"])
                self.assertIn("There is no layout named ", r["message"])
                self.assertNotIn("'", r["message"])
        m.assert_not_called()

    def test_apply_without_backup_says_back_up_first(self):
        # the real refusal of tools/gamepad.py (file id, path, CLI hint) becomes a panel sentence (Q1)
        with mock.patch.object(gamepad, "find_backups", lambda store, fid: []):
            r = run(self.plugin.apply("racing", 1))
        self.assertEqual(r, {"ok": False, "message": "Back up profile 1 first. Nothing on the keyboard was changed."})
        self.assertFalse(os.path.exists(main.applied_path()))

    def test_apply_message_is_short_and_names_the_profile_key(self):
        with mock.patch.object(gamepad, "cmd_apply", return_value=gamepad.cycle_if_pad(
                False, "layout racing.json (23 keys) on profile 2: remaps 28100-28122, map 28123")):
            r = run(self.plugin.apply("racing", 2))
        self.assertEqual(r, {"ok": True, "message": "racing applied to profile 2 (28 keys). "
                                                    "Switch the keyboard to profile 2 (Fn+W) to use it."})

    def test_apply_landed_but_cycle_failed_is_recorded(self):   # a review finding
        run(self.plugin.status(True))
        with mock.patch.object(gamepad, "set_mode", return_value=False), \
             mock.patch.object(gamepad, "cmd_apply", lambda *a: gamepad.cycle_if_pad(True, "layout racing.json")), \
             mock.patch.object(gamepad, "layout_of", lambda k, c: {"kind": "ours", "keys": 23, "map": 28125}):
            r = run(self.plugin.apply("racing", 2))
            s = run(self.plugin.status(True))
        self.assertFalse(r["ok"])
        self.assertTrue(r["landed"])                                   # the panel says "Almost done", not "Failed"
        self.assertIn("gamepad mode did not restart", r["message"])
        self.assertEqual(s["profiles"]["2"]["layout"], "racing (23 keys)")

    def test_apply_readback_failure(self):
        with mock.patch.object(gamepad, "cmd_apply", return_value="FAIL readback mismatch in files [28100]; run restore"):
            r = run(self.plugin.apply("racing", 2))
        self.assertEqual(r, {"ok": False, "profile": 2,
                             "message": "Profile 2 may be only partly changed: the keyboard did not read back what "
                                        "was written. Press Restore profile 2 to put it back."})
        self.assertFalse(os.path.exists(main.applied_path()))

    def test_restore_landed_but_cycle_failed_forgets_name(self):
        main.write_applied({"2": {"name": "racing", "map": 28123, "keys": 23}})
        with mock.patch.object(gamepad, "set_mode", return_value=False), \
             mock.patch.object(gamepad, "cmd_restore", lambda *a: gamepad.cycle_if_pad(True, "profile 2 restored")):
            r = run(self.plugin.restore(2))
        self.assertFalse(r["ok"])
        self.assertTrue(r["landed"])
        self.assertIn("gamepad mode did not restart", r["message"])
        self.assertEqual(main.read_applied(), {})

    def test_apply_records_name_then_restore_forgets(self):
        with mock.patch.object(gamepad, "cmd_apply", return_value="OK layout racing.json (23 keys) on profile 2") as m:
            r = run(self.plugin.apply("racing", 2))
        self.assertTrue(r["ok"])
        self.assertEqual(m.call_args.args[0], os.path.join(main.LAYOUT_DIR, "racing.json"))
        self.assertEqual(m.call_args.args[1], 2)
        s = run(self.plugin.status(True))
        self.assertEqual(s["profiles"]["2"]["layout"], "racing (23 keys)")
        with mock.patch.object(gamepad, "cmd_restore", return_value="OK profile 2 restored from B") as m2:
            r2 = run(self.plugin.restore(2))
        m2.assert_called_once_with(None, 2, main.store())
        self.assertEqual(r2, {"ok": True, "message": "Profile 2 restored from its backup"})
        with open(main.applied_path()) as f:
            self.assertEqual(json.load(f), {})

    def test_a_failure_says_what_happened_to_the_keyboard(self):     # W4
        with mock.patch.object(gamepad, "cmd_apply", side_effect=OSError(5, "Input/output error")):
            r = run(self.plugin.apply("racing", 2))
            self.assertEqual(r, {"ok": False, "message": main.MSG_IO + " Nothing on the keyboard was changed."})
            gamepad.write_json(gamepad.marker_path(main.store(), 28010), {"command": "apply", "profile": 2})
            r = run(self.plugin.apply("racing", 2))   # a write had begun: the tool's marker is there
            self.assertEqual(r["message"], main.MSG_IO + " Profile 2 may be only partly changed; the warning above "
                                                         "says what to press.")
        with mock.patch.object(gamepad, "cmd_backup", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(run(self.plugin.backup(2))["message"], main.MSG_IO + " " + main.NOT_SAVED)
        with mock.patch.object(gamepad, "cmd_onoff", side_effect=gamepad.Busy(gamepad.BUSY)):
            self.assertEqual(run(self.plugin.set_mode(True))["message"], main.MSG_SESSION + " Gamepad mode did not switch "
                                                                         "on; it is off. Try again.")

    def test_backup_before_says_which_backup_restore_uses(self):    # W5
        def backup(name, files):
            d = os.path.join(main.store(), name)
            os.makedirs(d)
            with open(os.path.join(d, "manifest.json"), "w") as f:
                json.dump({"created": "2026-12-12T19:05:42+00:00", "files": [{"id": i} for i in files]}, f)
            return d
        clean, ours = backup("b1", [28010]), backup("b2", [28010, 28123])
        for found, want in (([clean], True), ([ours], False), ([], None)):
            with mock.patch.object(gamepad, "find_backups", lambda store, fid, f=found: f if fid == 28010 else []):
                self.assertEqual(main.status_sync(True)["profiles"]["2"]["backup_before"], want)

    def test_restore_without_backup(self):
        with mock.patch.object(gamepad, "cmd_restore", side_effect=gamepad.Refused("no backup of profile 3 in S")):
            r = run(self.plugin.restore(3))
        self.assertEqual(r, {"ok": False, "message": "No backup of profile 3 to restore. Nothing on the keyboard was "
                                                     "changed."})

    def test_unexpected_exception_is_a_message(self):
        with mock.patch.object(gamepad, "cmd_backup", side_effect=KeyError("x")):
            r = run(self.plugin.backup(2))
        self.assertFalse(r["ok"])
        self.assertIn("KeyError", r["message"])
        self.assertFalse(self.plugin.lock.locked())

    def test_one_job_at_a_time(self):
        started, release = threading.Event(), threading.Event()

        def slow(*_a):
            started.set()
            release.wait(5)
            return "OK backup"

        async def both():
            with mock.patch.object(gamepad, "cmd_backup", slow):
                t = asyncio.ensure_future(self.plugin.backup(2))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                second = await self.plugin.restore(2)
                release.set()
                return await t, second
        first, second = run(both())
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertIn("busy", second["message"])


# Texts of gamepad.cmd_typing in the shape typing_one and cmd_typing print them (tools/gamepad.py).
def part(p, same=False):
    t = (f"profile {p}: 61 keys type, 25 factory Fn combinations set, kept 0 of your assignments, map 3108{p}, "
         f"0 new and 86 shared pool files, backup /home/x/.local/share/clipper-gamepad/backup-1-p{p}")
    return t + (", already so: nothing written" if same else ", deleted 0 unused, readback verified")


class Typing(Base):
    def typing(self, text=None, profile=None, exc=None):
        with mock.patch.object(gamepad, "cmd_typing", side_effect=exc, return_value=text) as m:
            r = run(self.plugin.typing(profile) if profile is not None else self.plugin.typing())
        return r, m

    def test_all_profiles(self):
        msg = "OK " + "; ".join([part(1), part(3), part(4, True), part(5, True)]) + "; left alone: 2 (gamepad)"
        r, m = self.typing(gamepad.cycle_if_pad(False, msg[3:]))
        m.assert_called_once_with(None, main.store())
        self.assertEqual(r, {"ok": True, "message": "Profiles 1 and 3 now type; 4, 5 already did. "
                                                    "Profile 2 keeps the gamepad layout."})

    def test_one_profile_and_rerun(self):
        r, m = self.typing("OK " + part(3), profile=3)
        m.assert_called_once_with(3, main.store())
        self.assertEqual(r, {"ok": True, "message": "Profile 3 now types."})
        r, _m = self.typing("OK " + "; ".join([part(1, True), part(3, True)]) + "; left alone: 2 (gamepad), 5 (unknown)")
        self.assertEqual(r, {"ok": True, "message": "Profiles 1 and 3 already type; nothing written. Profile 2 keeps "
                                                    "the gamepad layout. Profile 5 could not be read and stays as it is."})

    def test_nothing_to_do(self):
        r, _m = self.typing("OK no profile to make typing; left alone: 1 (gamepad), 2 (gamepad)")
        self.assertEqual(r, {"ok": False, "message": "No profile to make type. Profiles 1 and 2 keep the gamepad layout."})

    def test_cycle_failed_and_readback(self):
        with mock.patch.object(gamepad, "set_mode", return_value=False):
            text = gamepad.cycle_if_pad(True, part(1) + "; left alone: 2 (gamepad)")
        r, _m = self.typing(text)
        self.assertFalse(r["ok"])
        self.assertTrue(r["landed"])
        self.assertEqual(r["message"], "Profile 1 now types. Profile 2 keeps the gamepad layout. "
                                       "But gamepad mode did not restart. Turn Gamepad mode off and on.")
        # cmd_typing's failure line: done parts; not done: N (why); left alone; not reached; done; run again
        r, _m = self.typing("FAIL " + part(1) + "; not done: 3 (" + part(3)[:-len(", deleted 0 unused, readback verified")]
                            + ", deleted 0 unused: readback mismatch in files [31002]; run: gamepad.py restore "
                            "--profile 3); left alone: 2 (gamepad); not reached: 4, 5; done: 1; run the same "
                            "command again to finish, gamepad mode cycled")
        self.assertEqual(r, {"ok": False, "profile": 3, "profiles": [3], "message": "Profile 1 now types. Profile 3 may be only partly "
                             "changed: the keyboard did not read back what was written. Profiles 4 and 5 were not reached. Profile 2 keeps the gamepad layout. "
                             "Press Restore profile 3 to put it back."})

    def test_refusals_are_panel_sentences(self):
        cases = [
            ("profile 2 is a gamepad profile (a layout from apply or a gamepad assignment); typing leaves it as it "
             "is. To make it type, first: gamepad.py restore --profile 2", 2,
             "Profile 2 has a gamepad layout. Open profile 2 in the list and press Restore first. Nothing on the "
             "keyboard was changed."),
            ("profile 4 holds files of this tool but /home/x/.local/share/clipper-gamepad has no backup from "
             "before them; nothing written", 4,
             "Profile 4 was left as it is: this plugin changed it earlier without a backup from before, so it "
             "cannot safely change it again. Use it as it is now; its line below says what it does."),
            ("cannot read the physical layout (property 0x0041); nothing written", None,
             "Could not tell whether the keyboard is ANSI or ISO, so nothing was written. Try again."),
            ("physical layout 7 (property 0x0041) is not known to this tool", None,
             "This keyboard's key layout is not known to this plugin; nothing written."),
            ("profile 3: assignment map 31073: bad length", 3, "Profile 3 could not be made to type "
                                                              "(details are in the Decky log). The profile list "
                                                              "shows what changed."),
            ("cannot read profile file 28020 to see which ids it uses (the keyboard did not answer; it may be busy "
             "with another program; nothing written)", None,
             "The profiles could not be made to type (details are in the Decky log). Nothing was written."),
        ]
        for text, prof, want in cases:
            r, _m = self.typing(profile=prof, exc=gamepad.Refused(text))
            self.assertEqual(r, {"ok": False, "message": want}, text)
            for dev in ("gamepad.py", "/home", "0x0041", "31073", "--profile"):
                self.assertNotIn(dev, r["message"])

    def test_checks_profile_busy_and_dirty(self):
        for bad in (0, 6, "2", True, 2.0):
            r, m = self.typing("OK", profile=bad)
            self.assertIn("The profile must be a number from 1 to 5, not ", r["message"])
            m.assert_not_called()
        self.plugin.lock.acquire()
        try:
            r = run(self.plugin.typing())
        finally:
            self.plugin.lock.release()
        self.assertEqual((r["ok"], r["busy"]), (False, True))
        self.plugin.dirty = False
        self.typing("OK " + part(1))
        self.assertTrue(self.plugin.dirty)                 # the next poll re-reads the profiles
        with mock.patch.object(gamepad, "cmd_typing", side_effect=gamepad.Busy(gamepad.BUSY)):
            r = run(self.plugin.typing())
        self.assertEqual(r, {"ok": False, "message": main.MSG_SESSION + " " + main.UNCHANGED})   # no marker: W4
        r, _m = self.typing("FAIL " + part(1) + "; not done: 2 (the keyboard is busy with another program (its "
                            "packets arrive on the command channel, e.g. Web Hub open in a browser); close it and "
                            "try again; nothing written); not reached: 3; done: 1; run the same command again to "
                            "finish, but the gamepad mode cycle failed (run off, then on)")
        self.assertEqual(r, {"ok": False, "profile": 2, "profiles": [2], "message": "Profile 1 now types. Profile 2 was not changed: "
                             "another program is using the keyboard. Profile 3 was not reached. Close it, then press "
                             "the same button again to finish. Then turn Gamepad mode off and on."})

    def test_backup_path_with_semicolon_is_not_cut(self):     # L3 of an earlier review: `[^;]*` cut here
        r, _m = self.typing("OK " + part(1).replace("backup-1-p1", "my; backups/b-p1")
                            .replace("readback verified", "already so: nothing written") + "; " + part(3))
        self.assertEqual(r["message"], "Profile 3 now types; 1 already did.")


class JobLock(Base):
    def test_cancelled_call_keeps_the_lock_until_the_thread_ends(self):
        # L3 of an earlier review: the panel closing (or Decky unloading) cancels the awaiting call; the
        # worker thread still writes, so a second job must stay out until that thread has finished.
        started, release = threading.Event(), threading.Event()

        def slow(*_a):
            started.set()
            release.wait(5)
            return "OK backup"

        async def scenario():
            with mock.patch.object(gamepad, "cmd_backup", slow):
                t = asyncio.ensure_future(self.plugin.backup(2))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                t.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t
                during = await self.plugin.restore(2)          # the first thread is still in the keyboard
                release.set()
                for _ in range(100):                           # the thread ends; its callback frees the lock
                    if not self.plugin.lock.locked():
                        break
                    await asyncio.sleep(0.01)
                return during, self.plugin.lock.locked()
        during, locked = run(scenario())
        self.assertEqual((during["ok"], during.get("busy")), (False, True))
        self.assertFalse(locked)


class TypingOnFakeKeyboard(unittest.TestCase):
    """The real cmd_typing and status on tools/test_gamepad's FileDevice (a keyboard dump: 5 plain
    profiles): the panel texts follow the tool's real output, and the words follow the writes."""
    def setUp(self):
        sys.path.insert(0, os.path.join(os.path.dirname(DECKY), "tools"))
        import test_gamepad as tg
        tg.need_bk()
        self.tg = tg
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        orig = {int(n[:-4]): tg.backup(n[:-4]) for n in os.listdir(tg.BK) if n[:-4].isdigit()}
        self.dev = tg.FileDevice(orig)
        for p in (mock.patch.dict(os.environ, {"DECKY_USER_HOME": self.tmp.name,
                                               "DECKY_PLUGIN_SETTINGS_DIR": os.path.join(self.tmp.name, "s")}),
                  mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL),
                  mock.patch.object(gamepad.osplat, "vendor_holders", lambda: []),      # not the real keyboard's
                  mock.patch.object(gamepad.osplat, "open_vendor", lambda: self.dev)):
            p.start()
            self.addCleanup(p.stop)

    def words(self):
        s = main.guarded(main.status_sync, True)
        self.assertTrue(s["ok"], s)
        return [s["profiles"][str(p)]["word"] for p in range(1, 6)], s

    def test_typing_then_restore(self):
        self.assertEqual(self.words()[0], ["plain"] * 5)
        lay = os.path.join(self.tmp.name, "pad.json")
        with open(lay, "w") as f:
            f.write(self.tg.RACING4)
        self.assertTrue(gamepad.cmd_backup(None, 2, main.store()).startswith("OK"))
        self.assertTrue(gamepad.cmd_apply(lay, 2, main.store()).startswith("OK"))
        r = main.guarded(main.typing_sync, None)
        self.assertEqual(r, {"ok": True, "message": "Profiles 1, 3, 4 and 5 now type. Profile 2 keeps the gamepad layout."})
        words, s = self.words()
        self.assertEqual(words, ["typing", "gamepad", "typing", "typing", "typing"])
        self.assertEqual(s["profiles"]["1"]["layout"], "typing")
        self.assertTrue(s["profiles"]["1"]["backup"])                  # typing made the backup Restore uses
        r = main.guarded(main.typing_sync, None)
        self.assertEqual(r["message"], "Profiles 1, 3, 4 and 5 already type; nothing written. "
                                       "Profile 2 keeps the gamepad layout.")
        self.assertEqual(main.guarded(main.typing_sync, 2)["message"],
                         "Profile 2 has a gamepad layout. Open profile 2 in the list and press Restore first. "
                         "Nothing on the keyboard was changed.")
        self.assertEqual(main.guarded(main.restore_sync, 3), {"ok": True, "message": "Profile 3 restored from its backup"})
        self.assertEqual(self.words()[0], ["typing", "gamepad", "plain", "typing", "typing"])
        self.assertEqual(main.guarded(main.typing_sync, 3), {"ok": True, "message": "Profile 3 now types."})


sys.path.insert(0, os.path.join(os.path.dirname(DECKY), "tools"))
import test_faults as tf   # noqa: E402  (tools/test_faults.py: a fake keyboard that fails on purpose)
from re import escape as re_escape   # noqa: E402


class PanelOnFaultyKeyboard(tf.FaultBase):
    """The real tool on a fake keyboard that fails at a chosen write step (tools/test_faults.py): the panel
    texts follow the tool's real interrupted, busy, not-done and left-alone texts, and status shows the
    tool's pending marker until the write is finished."""
    def setUp(self):
        tf.FaultBase.setUp(self)        # also Review3's setUp
        p = mock.patch.object(main, "store", lambda: self.store)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"DECKY_PLUGIN_SETTINGS_DIR": os.path.join(self.store, "s")})
        p.start()
        self.addCleanup(p.stop)

    def status(self):
        s = main.guarded(main.status_sync, True)
        self.assertTrue(s["ok"], s)
        return s

    def test_interrupted_typing_is_named_and_shown_until_finished(self):
        self.dev.fault(tf.at_step(3))                         # the run is cut off at its third write step
        r = main.guarded(main.typing_sync, 1)
        self.assertEqual(r, {"ok": False, "interrupted": True, "profile": 1,
                             "message": "Profile 1 may be only partly changed. Press the same button again to finish."})
        self.dev.heal()
        s = self.status()
        self.assertEqual([(i["profile"], i["command"]) for i in s["interrupted"]], [(1, "typing")])
        self.assertRegex(s["interrupted"][0]["started"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertIn("interrupted: typing on profile 1", gamepad.cmd_status(None, self.store))  # the same marker
        self.assertEqual(main.guarded(main.typing_sync, 1), {"ok": True, "message": "Profile 1 now types."})
        self.assertEqual(self.status()["interrupted"], [])

    def test_all_profiles_stop_at_one_and_name_each_outcome(self):
        self.pad()
        self.dev.fault(lambda cmd, f, s: cmd == gamepad.bp.C_WBEGIN and f == 28023, "drop", 2)
        r = main.guarded(main.typing_sync, None)
        # the keymap is rewritten in place: the tool says it may be cut off and Restore repairs it (66997c3)
        self.assertEqual(r, {"ok": False, "profile": 3, "profiles": [3], "interrupted": True, "message":
                             "Profiles 1 and 2 now type. Profile 3 may be only partly changed: one of its files may "
                             "be cut off. Profiles 4 and 5 were not reached. Press Restore profile 3 to repair it."})
        self.dev.heal()
        r = main.guarded(main.typing_sync, None)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.status()["interrupted"], [])

    def test_left_alone_without_backup_is_said_and_the_rest_done(self):
        import shutil
        self.assertTrue(gamepad.cmd_typing(3, self.store).startswith("OK"))
        for d in gamepad.find_backups(self.store, 28020):
            shutil.rmtree(d)
        r = main.guarded(main.typing_sync, None)
        self.assertEqual(r, {"ok": True, "message": "Profiles 1, 2, 4 and 5 now type. Profile 3 was left as it is: "
                             "this plugin changed it earlier without a backup from before, so it cannot safely "
                             "change it again. Use it as it is now; its line below says what it does."})

    def test_busy_before_the_first_write(self):
        self.dev.foreign = True
        r = main.guarded(main.typing_sync, None)
        self.assertEqual(r, {"ok": False, "message": "Another program is using the keyboard, for example Web Hub in a "
                                                     "browser. Close it, then try again. Nothing was written."})
        self.dev.foreign = False
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 4242)", "brave (pid 7)"]):
            r = main.guarded(main.typing_sync, 1)
        self.assertEqual(r["message"], "Another program (brave) is using the keyboard. Close it, then try again. "
                                       "Nothing was written.")
        self.assertEqual(self.changed(), [])

    def blocked(self):
        """Profile 1's typing run killed at its keymap write, then every backup of profile 1 deleted."""
        import shutil
        self.dev.fault(lambda cmd, f, s: cmd == gamepad.bp.C_WBEGIN and f == 28003)
        self.assertIn("stopped half-way", self.typing(1))
        self.dev.heal()
        for d in gamepad.find_backups(self.store, 28000):
            shutil.rmtree(d)

    def test_blocked_says_the_state_and_offers_no_command_line(self):
        self.blocked()
        before = dict(self.dev.files)
        want = ("Profile 1 may be only partly changed: making it type was interrupted earlier, and no backup of it "
                "from before this tool changed it is left, so it cannot be put back. Now it {}. Nothing was "
                'written. To go on, press "Keep profile 1 as it is" under profile 1.')
        for fn, args in ((main.restore_sync, (1,)), (main.typing_sync, (1,)), (main.backup_sync, (1,))):
            with self.subTest(fn=fn.__name__):
                r = main.guarded(fn, *args)
                self.assertFalse(r["ok"])
                self.assertRegex(r["message"], "^" + re_escape(want).replace(r"\{\}", "(types|holds) [a-zA-Z ]+") + "$")
                for dev in ("gamepad.py", "clear-interrupted", "/", "pending-", "--profile"):
                    self.assertNotIn(dev, r["message"])
        self.assertEqual(self.dev.files, before)
        r = main.guarded(main.typing_sync, None)                  # the others are set up; profile 1 is named
        self.assertFalse(r["ok"])
        self.assertTrue(r["message"].startswith("Profiles 2, 3, 4 and 5 now type. Profile 1 may be only partly "
                                                "changed: making it type was interrupted earlier"), r["message"])
        self.assertNotIn("gamepad.py", r["message"])
        self.assertNotIn("Nothing was written", r["message"])      # profiles 2-5 were
        s = self.status()
        self.assertEqual([(i["profile"], i["command"], i["blocked"]) for i in s["interrupted"]], [(1, "typing", True)])

    def test_keep_a_blocked_profile_as_it_is(self):       # W1: the panel's way out of the blocked case
        self.blocked()
        before = dict(self.dev.files)
        r = run(main.Plugin().clear_interrupted(1))
        self.assertEqual(r, {"ok": True, "message": "Profile 1 is kept as it is now: it types in Gamepad mode. Nothing "
                             "on the keyboard was changed. Its key mapping may have been cut short by the interrupted "
                             "change; this plugin cannot repair that, because Restore and the typing button need a "
                             "backup from before, and none is left. Back up works for it again and saves it as it "
                             "is now."})
        self.assertEqual(self.dev.files, before)              # only read the keyboard
        self.assertEqual(self.status()["interrupted"], [])
        self.assertTrue(gamepad.cmd_backup(None, 1, self.store).startswith("OK"))   # the tool's promise
        self.assertEqual(main.guarded(main.clear_sync, 1), {"ok": True, "message": "Profile 1 had no interrupted "
                                                            "change to forget. Nothing on the keyboard was changed."})

    def test_keep_is_refused_while_a_backup_can_put_it_back(self):
        self.dev.fault(tf.at_step(3))
        main.guarded(main.typing_sync, 1)
        self.dev.heal()
        before = dict(self.dev.files)
        r = main.guarded(main.clear_sync, 1)
        self.assertEqual(r, {"ok": False, "profile": 1, "message": "Profile 1 can still be put back: press Restore "
                                                                   "profile 1. Nothing on the keyboard was changed."})
        self.assertEqual([i["profile"] for i in self.status()["interrupted"]], [1])   # the record stays
        self.assertEqual(self.dev.files, before)

    def test_status_says_an_interrupted_write_can_be_put_back(self):
        self.dev.fault(tf.at_step(3))
        main.guarded(main.typing_sync, 1)
        self.dev.heal()
        self.assertEqual([i["blocked"] for i in self.status()["interrupted"]], [False])

    def test_host_mode_left_by_an_interrupted_run_blames_no_program(self):
        """N3 of an earlier review: the data folder is gone, so nothing tells whose writing mode it is; no program holds the keyboard."""
        self.dev.props[3] = 2
        self.assertEqual(main.guarded(main.setup_sync), {
            "ok": False, "message": "The keyboard is still in its writing mode; an interrupted change may have left it so. "
                                    "Unplug and replug the keyboard, then try again. Nothing was written."})

    def test_interrupted_apply_then_restore(self):
        self.assertTrue(gamepad.cmd_backup(None, 2, self.store).startswith("OK"))
        self.dev.fault(tf.at_step(4))
        r = main.guarded(main.apply_sync, "racing", 2)
        self.assertEqual(r, {"ok": False, "interrupted": True, "profile": 2,
                             "message": "Profile 2 may be only partly changed. Press Restore profile 2 to put it back."})
        self.dev.heal()
        self.assertEqual([(i["profile"], i["command"]) for i in self.status()["interrupted"]], [(2, "apply")])
        self.assertEqual(main.guarded(main.restore_sync, 2), {"ok": True, "message": "Profile 2 restored from its backup"})
        self.assertEqual(self.status()["interrupted"], [])
        self.assertEqual(self.changed(), [])


class Review3(tf.FaultBase):
    """The third review (an earlier review): H1, M1, L1-L4 and C3, on the fake keyboard."""
    setUp, status, blocked = (PanelOnFaultyKeyboard.setUp, PanelOnFaultyKeyboard.status,
                              PanelOnFaultyKeyboard.blocked)

    def kill_typing(self, p):
        self.dev.fault(lambda cmd, f, s: cmd == gamepad.bp.C_WBEGIN and f == 28003 + 10 * (p - 1))
        self.assertIn("stopped half-way", self.typing(p))
        self.dev.heal()

    def drop_backups(self, *profiles):
        import shutil
        for p in profiles:
            for d in gamepad.find_backups(self.store, 28000 + 10 * (p - 1)):
                shutil.rmtree(d)

    # H1: the 2 s poll keeps "blocked", so the Keep button stays
    def test_h1_poll_keeps_blocked(self):
        self.blocked()
        pl = main.Plugin()
        want = [{"profile": 1, "command": "typing", "blocked": True}]
        strip = lambda r: [{k: i[k] for k in ("profile", "command", "blocked")} for i in r["interrupted"]]  # noqa: E731
        self.assertEqual(strip(run(pl.status(True))), want)
        for _ in range(2):
            self.assertEqual(strip(run(pl.status(False))), want)        # the poll path (index.tsx, full=false)
        self.assertTrue(run(pl.clear_interrupted(1))["ok"])
        self.assertEqual(run(pl.status(False))["interrupted"], [])       # the record is gone: so is the warning
        self.assertEqual(run(pl.status(False))["interrupted"], [])

    def test_h1_poll_places_a_marker_that_names_no_profile(self):
        self.blocked()
        gamepad.write_json(gamepad.marker_path(self.store, 28000), {"backup": None})   # hand-edited: no profile
        pl = main.Plugin()
        for full in (True, False):
            with self.subTest(full=full):
                r = run(pl.status(full))["interrupted"]
                self.assertEqual([(i["profile"], i["blocked"]) for i in r], [(1, True)])

    # M1: every blocked or failed profile of an all-profiles run is named and carried
    def test_m1_two_blocked_profiles_are_both_named(self):
        self.kill_typing(1)
        self.kill_typing(2)
        self.drop_backups(1, 2)
        r = main.guarded(main.typing_sync, None)
        self.assertFalse(r["ok"])
        self.assertEqual((r["profile"], r["profiles"]), (1, [1, 2]))
        self.assertTrue(r["message"].startswith("Profiles 3, 4 and 5 now type. Profile 1 may be only partly changed"),
                        r["message"])
        for p in (1, 2):
            self.assertIn(f'press "Keep profile {p} as it is" under profile {p}.', r["message"])
        self.assertNotIn("gamepad.py", r["message"])

    def test_m1_blocked_then_failed_names_both(self):
        self.kill_typing(1)
        self.drop_backups(1)
        self.dev.fault(lambda cmd, f, s: cmd == gamepad.bp.C_WBEGIN and f == 28023)      # profile 3's keymap
        r = main.guarded(main.typing_sync, None)
        self.dev.heal()
        self.assertEqual((r["ok"], r["profile"], r["profiles"], r.get("interrupted")), (False, 1, [1, 3], True))
        self.assertIn('press "Keep profile 1 as it is" under profile 1.', r["message"])
        self.assertIn("Profile 3 may be only partly changed", r["message"])
        self.assertTrue(r["message"].endswith("Profiles 4 and 5 were not reached. Press Restore profile 3 to repair "
                                              "it."), r["message"])

    # L1: Keep says what it cannot repair
    def test_l1_keep_of_a_cut_off_keymap_says_nothing_can_repair_it(self):
        self.dev.fault(lambda cmd, f, s: cmd == gamepad.bp.C_WCHUNK and f == 28003, "drop", None)
        self.assertIn("may be cut off", self.typing(1))
        self.dev.heal()
        self.drop_backups(1)
        r = main.guarded(main.clear_sync, 1)
        self.assertTrue(r["ok"], r)
        self.assertIn("Its key mapping may have been cut short by the interrupted change; this plugin cannot repair "
                      "that, because Restore and the typing button need a backup from before, and none is left.",
                      r["message"])
        # what the sentence claims: the typing button leaves the profile alone, Restore has nothing
        t = main.guarded(main.typing_sync, None)
        self.assertIn("Profile 1 was left as it is", t["message"])
        self.assertIn("No backup of profile 1 to restore.", main.guarded(main.restore_sync, 1)["message"])

    # L2: a press during the plugin's own poll waits for it
    def test_l2_press_during_a_poll_waits_for_it(self):
        started, release = threading.Event(), threading.Event()
        real = main.status_sync

        def slow(*a):
            started.set()
            release.wait(5)
            return real(*a)

        async def both():
            pl = main.Plugin()
            with mock.patch.object(main, "status_sync", slow):
                poll = asyncio.ensure_future(pl.status(True))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                press = asyncio.ensure_future(pl.backup(1))
                await asyncio.sleep(0.2)
                self.assertFalse(press.done())                  # waits; does not fail with a busy text
                release.set()
                return await poll, await press
        polled, pressed = run(both())
        self.assertTrue(polled["ok"], polled)
        self.assertEqual(pressed, {"ok": True, "message": "Backup of profile 1 saved"})

    def test_two_presses_during_one_poll_only_one_runs(self):
        # an earlier review: a double tap that lands during the plugin's own status read must not write twice
        started, release = threading.Event(), threading.Event()
        real = main.status_sync

        def slow(*a):
            started.set()
            release.wait(5)
            return real(*a)

        async def all3():
            pl = main.Plugin()
            with mock.patch.object(main, "status_sync", slow):
                poll = asyncio.ensure_future(pl.status(True))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                a = asyncio.ensure_future(pl.backup(1))
                b = asyncio.ensure_future(pl.backup(1))
                await asyncio.sleep(0.2)
                release.set()
                return await poll, await a, await b
        _polled, a, b = run(all3())
        done = [r for r in (a, b) if r.get("ok")]
        busy = [r for r in (a, b) if r.get("busy")]
        self.assertEqual(len(done), 1, (a, b))
        self.assertEqual(busy, [{"ok": False, "busy": True, "message": main.MSG_BUSY}], (a, b))

    def test_l2_press_during_a_long_poll_gives_a_plain_sentence(self):
        started, release = threading.Event(), threading.Event()

        def slow(*_a):
            started.set()
            release.wait(5)
            return {"ok": True, "profiles": None, "message": ""}

        async def both():
            pl = main.Plugin()
            with mock.patch.object(main, "status_sync", slow), mock.patch.object(main, "POLL_WAIT", 0.2):
                poll = asyncio.ensure_future(pl.status(True))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                r = await pl.backup(1)
                release.set()
                await poll
                return r
        r = run(both())
        self.assertEqual(r, {"ok": False, "busy": True, "message": "Clipper Gamepad is still busy with the keyboard. Try "
                                                                   "again in a moment. Nothing was written."})

    # L3: the poll leaves a command-line run alone
    def test_l3_poll_backs_off_while_another_process_holds_the_keyboard(self):
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["python3 (pid 4242)", "python3 (pid 7)"]), \
             mock.patch.object(gamepad, "Session", side_effect=AssertionError("opened a session")):
            for full in (True, False):
                r = main.guarded(main.status_sync, full)
                self.assertEqual((r["ok"], r["other"]), (False, True))
                self.assertEqual(r["message"], "Another program (python3) is using the keyboard. Close it when you are done "
                                               "with it: until then Clipper Gamepad leaves the keyboard alone.")
        self.assertTrue(self.status()["ok"])

    # L4: the fallback backup is named in the result
    def test_l4_restore_names_the_fallback_backup(self):
        import shutil
        self.kill_typing(1)
        used = gamepad.read_markers(self.store)[28000]["backup"]
        other = os.path.join(self.store, "backup-copy-p1")
        shutil.copytree(used, other)
        shutil.rmtree(used)
        when = main.short_time(gamepad.manifest(other)["created"])
        self.assertEqual(main.guarded(main.restore_sync, 1), {"ok": True, "message": (
            f"Profile 1 restored from its backup. It used the backup from {when}, because the one the interrupted "
            "change used is gone.")})

    def test_l4_typing_names_the_fallback_backup(self):
        import shutil
        self.kill_typing(1)
        used = gamepad.read_markers(self.store)[28000]["backup"]
        shutil.copytree(used, os.path.join(self.store, "backup-copy-p1"))
        shutil.rmtree(used)
        r = main.guarded(main.typing_sync, 1)
        self.assertTrue(r["ok"], r)
        self.assertRegex(r["message"], r"^Profile 1 now types\. Profile 1: it used the backup from "
                                       r"\d{4}-\d\d-\d\d \d\d:\d\d, because the one the interrupted change used is gone\.$")

    # C3: the backend checks the profile of Keep before the tool
    def test_c3_keep_checks_the_profile_itself(self):
        with mock.patch.object(gamepad, "cmd_clear_interrupted", side_effect=AssertionError("tool called")):
            for bad in (0, 6, "x", True, None, 2.0):
                r = run(main.Plugin().clear_interrupted(bad))
                self.assertFalse(r["ok"])
                self.assertTrue(r["message"].startswith("The profile must be a number from 1 to 5, not "), r["message"])
                self.assertNotIn("'", r["message"])
        self.assertEqual(main.guarded(main.clear_sync, "x")["message"], "The profile must be a number from 1 to 5, "
                         "not x. Nothing on the keyboard was changed.")


import test_setup as ts   # noqa: E402  (tools/test_setup.py: the fake keyboard with gamepad mode as state)

PANEL_SET_UP_2 = ("Standard is now on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type as before. Switch profiles "
                  "with Fn+Q to Fn+T.")


NOT_SET_UP = {"state": "not set up", "layouts": {}, "reason": "", "note": "", "line": "Not set up yet.", "action": "setup"}


class OneButton(ts.SetupBase):
    """The panel's two calls, setup(profile) and reset(), on the real tool and the fake keyboard; status gives
    what the small panel needs (reachable, mode, which profile is the gamepad, set up or not and why)."""
    def setUp(self):
        ts.SetupBase.setUp(self)
        for p in (mock.patch.object(main, "store", lambda: self.store),
                  mock.patch.dict(os.environ, {"DECKY_PLUGIN_SETTINGS_DIR": os.path.join(self.store, "s")})):
            p.start()
            self.addCleanup(p.stop)

    def status(self, pl=None, full=True):
        s = run((pl or main.Plugin()).status(full))
        self.assertTrue(s["ok"], s)
        return s

    def test_setup_then_reset(self):
        self.assertEqual(self.status()["setup"], NOT_SET_UP)
        r = run(main.Plugin().setup({"standard": 2, "racing": None}))
        self.assertEqual(r, {"ok": True, "message": PANEL_SET_UP_2, "layouts": {"2": "standard"}, "left": []})
        s = self.status()
        self.assertEqual((s["reachable"], s["mode"], s["active_profile"]), (True, "gamepad", 1))
        self.assertEqual(s["setup"], {"state": "set up", "layouts": {"2": "standard"}, "reason": "", "note": "", "line":
                                      "Standard on profile 2 (Fn+W). The other profiles type. Switch profiles with "
                                      "Fn+Q to Fn+T.", "action": "none"})
        self.assertEqual(s["profiles"]["2"]["layout"], "standard (28 keys)")   # its d-pad takes the 4 own keys
        r = run(main.Plugin().setup({"standard": 2, "racing": None}))
        self.assertEqual(r["message"], "Standard is already on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type as "
                                       "before; nothing was changed. Switch profiles with Fn+Q to Fn+T.")
        r = run(main.Plugin().reset())
        self.assertEqual(r, {"ok": True, "left": [], "message": "Every profile this tool changed is back as it was. "
                                                                "Gamepad mode is off, so the keyboard types normally."})
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.tool_files(), [])
        s = self.status()
        self.assertEqual((s["mode"], s["setup"]), ("normal", NOT_SET_UP))
        self.assertEqual(run(main.Plugin().reset())["message"], "Nothing to put back: no profile holds changes of "
                         "this tool. Gamepad mode is off, so the keyboard types normally.")

    def test_another_program_at_reset_and_setup_nothing_is_switched(self):
        """An earlier review: the panel said "Nothing was written." with gamepad mode switched off."""
        self.assertTrue(run(main.Plugin().setup())["ok"])
        self.cycles.clear()
        busy = "Another program (brave) is using the keyboard. Close it, then try again. "
        for call in (lambda: main.Plugin().reset(), lambda: main.Plugin().setup({"standard": 2, "racing": None})):
            with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
                self.assertEqual(run(call()), {"ok": False, "message": busy + "Nothing was written."})
            self.assertEqual((self.cycles, self.pid, self.dev.props[gamepad.P_GAMEPAD]), ([], gamepad.PID_PAD, 9))

    def test_a_reset_stopped_after_the_switch_says_the_mode_is_off(self):
        self.assertTrue(run(main.Plugin().setup())["ok"])
        real = gamepad.Session
        for error, pid, said in (
                (gamepad.Busy(gamepad.BUSY), gamepad.PID_NORMAL,
                 main.MSG_SESSION + " No profile was changed. Gamepad mode is off now."),
                (OSError(5, "Input/output error"), gamepad.PID_NORMAL,
                 main.MSG_IO + " No profile was changed. Gamepad mode is off now."),
                (OSError(19, "No such device"), None, main.MSG_ABSENT + " No profile was changed. The keyboard is not "
                 "found now, so whether Gamepad mode is on cannot be seen.")):
            self.set_mode(1)
            switched = []

            def switch(v, store=None):
                self.set_mode(v)
                self.pid = pid
                switched.append(v)
                return True

            def session():                       # none after the switch
                if switched:
                    raise error
                return real()
            with mock.patch.object(gamepad, "Session", session), mock.patch.object(gamepad, "set_mode", switch):
                self.assertEqual(run(main.Plugin().reset()), {"ok": False, "message": said})

    def test_f1_put_back_after_a_failed_switch_says_the_mode_it_reads(self):
        again = 'press "Put the keyboard back as it was" again.'
        for pid, said in ((gamepad.PID_NORMAL, "Gamepad mode is off now, but no profile was put back yet; " + again),
                          (None, "The keyboard is not found now, so no profile was put back. Plug it in, then " + again)):
            self.assertTrue(run(main.Plugin().setup())["ok"])

            def lost(v, store=None):
                self.pid = pid
                raise RuntimeError("SET 0x11a=0 failed: timeout")
            with mock.patch.object(gamepad, "set_mode", lost), mock.patch.object(gamepad, "wait_for"):
                self.assertEqual(run(main.Plugin().reset())["message"], said)
            self.pid = gamepad.PID_PAD

    def test_f5_setup_names_the_program_in_the_way_of_the_game_mode_settings(self):
        self.assertTrue(run(main.Plugin().setup())["ok"])
        self.set_mode(0)
        self.dev.props[0x00ec] = 1
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
            r = run(main.Plugin().setup())
        self.assertTrue(r["message"].endswith(
            "could not be switched off, so the gamepad profiles may respond badly while it is on. Another program (brave) is "
            "using the keyboard. Close it, then press the button again."), r["message"])

    LOST = OSError(19, "No such device")

    def test_a_reset_that_fails_after_its_writes_does_not_say_nothing_was_changed(self):
        """An earlier review 1 and 2: USB fails once the profiles are back; the mode was off already (as the
        Web Hub button leaves it), or this reset switched it off."""
        partly = main.MSG_IO + (' The keyboard may be only partly changed; press "Put the keyboard back as it was" again '
                                "to finish it.")
        for mode, said in ((0, partly), (1, partly + " Gamepad mode is off now.")):
            self.assertTrue(run(main.Plugin().setup())["ok"])
            self.set_mode(mode)
            self.dev.written.clear()
            with mock.patch.object(gamepad, "delete_orphans", side_effect=self.LOST):
                r = run(main.Plugin().reset())
            self.assertTrue(self.dev.written)
            self.assertEqual(r, {"ok": False, "message": said})
            self.assertTrue(run(main.Plugin().reset())["ok"])                   # the step it names finishes it
            self.assertEqual((self.changed(), self.tool_files()), ([], []))

    def test_a_setup_that_fails_between_two_profiles_does_not_say_nothing_was_changed(self):
        real = gamepad.setup_pad

        def second_fails(k, p, *a):
            if p == 4:
                raise self.LOST
            return real(k, p, *a)
        with mock.patch.object(gamepad, "setup_pad", second_fails):
            r = run(main.Plugin().setup())
        self.assertTrue(self.dev.written)
        self.assertEqual(r, {"ok": False, "message": main.MSG_IO + " The keyboard may be only partly changed; press the "
                                                                   "button again to finish it."})
        self.assertTrue(run(main.Plugin().setup())["ok"])

    def test_a_failure_before_any_write_says_nothing_was_changed(self):
        nothing = {"ok": False, "message": main.MSG_IO + " " + main.UNCHANGED}
        for mode in (0, 1):
            self.assertTrue(run(main.Plugin().setup())["ok"])
            self.set_mode(mode)
            self.dev.written.clear()
            self.cycles.clear()
            with mock.patch.object(gamepad, "profile_ctx", side_effect=self.LOST):
                self.assertEqual(run(main.Plugin().reset()), nothing)
                self.assertEqual(run(main.Plugin().setup({"standard": 2, "racing": None})), nothing)
            self.assertEqual((self.dev.written, self.cycles), ([], []))

    def test_proposal_then_one_press_puts_both_layouts(self):
        s = self.status()
        self.assertEqual(s["proposal"], {
            "standard": 3, "racing": 4, "standard_key": "Fn+E", "racing_key": "Fn+R", "source": "proposal",
            "free": [3, 4], "free_count": 2,
            "custom": {"2": "key assignments, keys switched off", "5": "actuation file not known"}, "stale": None,
            "since": [], "now": {}, "line": "Standard goes on profile 3 (Fn+E), Racing on 4 (Fn+R)."})
        self.assertEqual(s["physical"], "iso")          # the dump's property 0x0041 reads 2
        r = run(main.Plugin().setup())
        self.assertEqual(r, {"ok": True, "layouts": {"3": "standard", "4": "racing"}, "left": [], "message":
                             "Standard is now on profile 3 (Fn+E) and Racing is now on profile 4 (Fn+R), and profiles "
                             "1, 2 and 5 type as before. Switch profiles with Fn+Q to Fn+T."})
        s = self.status()
        self.assertEqual(s["setup"], {"state": "set up", "layouts": {"3": "standard", "4": "racing"}, "reason": "",
                                      "note": "", "line": "Standard on profile 3 (Fn+E), Racing on 4 (Fn+R). The other "
                                                          "profiles type. Switch profiles with Fn+Q to Fn+T.",
                                      "action": "none"})
        self.assertEqual(s["on"], {"3": "standard", "4": "racing"})
        r = run(main.Plugin().setup({"standard": 5, "racing": None}))          # the Change dialog
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.status()["proposal"]["line"], "Standard is on profile 5 (Fn+T); no Racing, as you chose.")
        self.assertTrue(run(main.Plugin().reset())["ok"])
        self.assertEqual(self.status()["proposal"]["source"], "proposal")
        self.assertEqual(self.changed(), [])

    def pulled_at(self, n, fn, *args):
        """The keyboard unplugged as step n of fn starts, and plugged in again after it -> fn's result."""
        def pull(step, total, text):
            self.dev.dead = self.dev.dead or step == n
        r = main.guarded(fn, *args, pull)
        self.dev.heal()
        return r

    def test_a_move_that_failed_names_where_the_layouts_are(self):
        self.assertTrue(run(main.Plugin().setup())["ok"])
        move, goes = {"standard": 1, "racing": 2}, "Standard goes on profile 1 (Fn+Q), Racing on 2 (Fn+W), as you chose."
        self.assertFalse(self.pulled_at(3, main.setup_sync, move)["ok"])
        s = self.status()
        self.assertEqual((s["setup"]["layouts"], s["proposal"]["now"]), ({"3": "standard", "4": "racing"},) * 2)
        self.assertEqual(s["proposal"]["line"], goes + " Now Standard is on profile 3 (Fn+E) and Racing is on profile 4 (Fn+R).")
        lines = set()
        for n in range(4, 7):                     # further on, each time from the start
            self.assertTrue(run(main.Plugin().setup({"standard": 3, "racing": 4}))["ok"])
            self.assertFalse(self.pulled_at(n, main.setup_sync, move)["ok"])
            s = self.status()
            self.assertEqual(s["setup"]["layouts"], s["on"])
            lines.add((*s["on"].items(), s["proposal"]["line"]))
        self.assertIn((goes + " No profile carries a complete layout now.",), lines)
        self.assertIn((("1", "standard"), "Standard is on profile 1 (Fn+Q), Racing goes on 2 (Fn+W), as you chose."), lines)

    def test_a_setup_that_stopped_between_the_layouts_names_the_one_that_is_there(self):
        r = self.pulled_at(3, main.setup_sync, None)
        self.assertFalse(r["ok"], r)
        s = self.status()
        self.assertEqual((s["setup"]["layouts"], s["proposal"]["line"]),
                         ({"3": "standard"}, "Standard is on profile 3 (Fn+E), Racing goes on 4 (Fn+R)."))

    def test_a_put_back_that_did_not_finish_is_told_by_the_status_itself(self):
        """Also in a program opened after it: nothing but the store and the keyboard tells it."""
        cut = ('Putting the keyboard back was interrupted. Press "Put the keyboard back as it was" to finish it; "Set up the '
               'gamepad profiles" sets them up again instead.')
        for n in range(2, 5):
            with self.subTest(step=n):
                self.assertTrue(run(main.Plugin().setup())["ok"])
                self.assertFalse(self.pulled_at(n, main.reset_sync)["ok"])
                self.assertEqual((self.status()["setup"]["line"], self.status()["setup"]["action"]), (cut, "finish reset"))
                self.assertTrue(run(main.Plugin().reset())["ok"])
                self.assertEqual(self.status()["setup"]["line"], "Not set up yet.")

    def test_game_mode_settings_not_switched_off_are_told_by_the_status_also_in_a_poll(self):
        pl = main.Plugin()
        self.dev.fault(lambda c, f, s: c == gamepad.bp.C_GET and f in gamepad.GAME_PROPS, "drop", None)
        self.assertTrue(run(pl.setup())["ok"])
        for full in (True, False):
            u = self.status(pl, full=full)["setup"]
            self.assertEqual((u["state"], u["action"], u["line"]), ("needs the button again", "repair",
                "The press-depth (actuation) and Rapid Trigger settings of the keyboard's own Game Mode (Fn+G) could not be "
                "switched off, so the gamepad profiles may respond badly while it is on. Press the button to fix it."))
        self.dev.heal()
        self.assertTrue(run(pl.setup())["ok"])
        self.assertEqual(self.status(pl)["setup"]["action"], "none")

    def test_poll_follows_the_mode_with_the_last_profiles(self):
        pl = main.Plugin()
        run(pl.setup({"standard": 3, "racing": None}))
        self.assertEqual(self.status(pl)["setup"]["state"], "set up")
        self.set_mode(0)                                  # e.g. turned off in a terminal
        s = self.status(pl, full=False)
        self.assertEqual(s["setup"], {"state": "needs the button again", "layouts": {"3": "standard"}, "reason": "Gamepad mode is off.",
                                      "note": "", "line": "Gamepad mode is off. Press the button to switch it on.",
                                      "action": "mode on"})

    def test_web_hub_and_back_and_value_1(self):
        pl = main.Plugin()
        self.assertTrue(run(pl.setup())["ok"])
        s = self.status(pl)
        self.assertEqual((s["value"], s["mode"], s["setup"]["state"]), (9, "gamepad", "set up"))
        self.assertEqual(run(pl.web_hub()), {"ok": True, "message": "Now open Corsair's Web Hub page "      # (the status line
            "(https://www.corsair.com/web-hub) in Chrome, Edge or Brave. When you are done, close it and "  # says it is off)
            'press "Set up the gamepad profiles". Until then type on profile 1, 2 or 5 (Fn+Q, Fn+W, Fn+T).'})
        s = self.status(pl, full=False)
        self.assertEqual((s["value"], s["mode"], s["setup"]["line"]),
                         (0, "normal", "Gamepad mode is off. Press the button to switch it on."))
        self.dev.written.clear()
        r = run(pl.setup())
        self.assertTrue(r["ok"])
        self.assertEqual(r["message"], "Gamepad mode is on again. The gamepad layouts are where they were.")
        self.assertEqual(self.dev.written, [])
        self.assertEqual(self.status(pl)["setup"]["state"], "set up")
        self.dev.props[gamepad.P_GAMEPAD] = 1                     # a poll sees the lost flag
        s = self.status(pl, full=False)
        self.assertEqual((s["value"], s["setup"]["state"], s["setup"]["line"]),
                         (1, "needs the button again", "Your other profiles do not type in gamepad mode yet. "
                                                       "Press the button to fix it."))
        self.assertTrue(run(pl.setup())["ok"])
        self.assertEqual((self.dev.written, self.status(pl)["value"]), ([], 9))

    def test_game_mode_is_carried_by_the_two_buttons(self):
        pl, fa, ec = main.Plugin(), 0x00fa, 0x00ec
        self.dev.props.update({fa: 1, ec: 1})
        r = run(pl.setup())
        self.assertTrue(r["ok"], r)
        self.assertIn(ts.GameMode.OFF, r["message"])
        s = self.status(pl)
        self.assertEqual((self.dev.props[fa], self.dev.props[ec], s["game_mode"], s["setup"]["action"]), (0, 0, [], "none"))
        self.dev.props[ec] = 1                    # a poll sees it, and the one button fixes it
        s = self.status(pl, full=False)
        self.assertEqual((s["game_mode"], s["setup"]["action"], s["setup"]["line"]),
                         (["Rapid Trigger"], "repair", "The keyboard's own Game Mode (Fn+G) has its Rapid Trigger "
                                                       "setting on, which makes the gamepad profiles respond badly. Press the button to fix it."))
        self.dev.fault(lambda c, f, s: c == gamepad.bp.C_SET and f == ec, "drop", None)
        r = run(pl.setup())
        self.dev.heal()
        self.assertIn("may respond badly while it is on. Press the button again.", r["message"])
        self.assertTrue(run(pl.setup())["ok"])
        self.assertEqual(self.status(pl)["setup"]["state"], "set up")
        self.dev.fault(lambda c, f, s: c == gamepad.bp.C_SET and f == fa, "drop", None)
        r = run(pl.reset())
        self.dev.heal()
        self.assertTrue(r["ok"], r)
        self.assertIn('could not be put back; press "Put the keyboard back as it was" again.', r["message"])
        self.assertEqual(self.status(pl)["setup"]["action"], "finish reset")     # so the panel still offers it
        self.assertTrue(run(pl.reset())["ok"])
        self.assertEqual((self.dev.props[fa], self.dev.props[ec], self.status(pl)["setup"]), (1, 1, NOT_SET_UP))

    def test_after_an_interrupted_reset_the_way_back_finishes_it(self):
        """An earlier review Q2: the main button would set up again, so the line names the other one."""
        self.assertTrue(run(main.Plugin().setup())["ok"])
        self.dev.fault(tf.at_step(self.dev.steps + 10))
        r = main.guarded(main.reset_sync)
        self.assertTrue(r["interrupted"])
        self.dev.heal()
        for full in (True, False):
            pl = main.Plugin()
            s = self.status(pl)
            s = s if full else self.status(pl, full=False)
            self.assertEqual((s["setup"]["state"], s["setup"]["action"], s["setup"]["line"]),
                             ("needs the button again", "finish reset", "Putting the keyboard back was interrupted. Press "
                              "\"Put the keyboard back as it was\" to finish it; \"Set up the gamepad profiles\" sets them "
                              "up again instead."))
        self.assertTrue(run(main.Plugin().reset())["ok"])
        self.assertEqual((self.changed(), self.status()["setup"]), ([], NOT_SET_UP))

    def test_web_hub_and_back_without_the_data_folder(self):
        """An earlier review Q1."""
        self.assertTrue(run(main.Plugin().setup())["ok"])
        ts.WayBack.lose(self)
        self.assertTrue(run(main.Plugin().web_hub())["ok"])
        s = self.status()
        self.assertEqual((s["setup"]["action"], s["proposal"]["standard"], s["proposal"]["racing"]), ("mode on", 3, 4))
        self.dev.written.clear()
        r = run(main.Plugin().setup())
        self.assertEqual((r["ok"], r["message"]), (True, "Gamepad mode is on again. The gamepad layouts are where they were."))
        self.assertEqual((self.dev.written, self.status()["setup"]["state"]), ([], "set up"))

    def test_actuation_not_changed_and_no_racing_are_said_in_the_message(self):
        """An earlier review Q4, Q5."""
        r = run(main.Plugin().setup({"standard": 5, "racing": 4}))
        self.assertIn(" On profile 5 (Fn+T) the analog keys may react only at the keyboard's normal distance, not at a light "
                      "touch: this tool could not change that setting there; press Change to choose another profile.", r["message"])
        run(main.Plugin().setup({"standard": 3, "racing": None}))
        self.assertIn(" Racing is not set up, as you chose; profile 4 (Fn+R) is free for it: press Change to put it there.",
                      run(main.Plugin().setup())["message"])

    def test_interrupted_setup_says_press_again_or_put_back(self):
        self.dev.fault(tf.at_step(60))
        r = main.guarded(main.setup_sync, {"standard": 2, "racing": None})
        self.assertFalse(r["ok"])
        self.assertTrue(r["interrupted"])
        self.assertRegex(r["message"], r"^The setup stopped half-way while changing profile \d; press the button "
                                       r"again to finish it, or press \"Put the keyboard back as it was\" to undo it\.")
        self.assertNotIn("gamepad.py", r["message"])
        self.dev.heal()
        s = self.status()
        self.assertEqual((s["setup"]["reason"], s["setup"]["action"]),
                         ("A change to the keyboard was interrupted.", "finish setup"))
        self.assertEqual(main.guarded(main.setup_sync, {"standard": 2, "racing": None})["message"], PANEL_SET_UP_2)

    def test_unplugged_mid_setup_names_the_changed_profile_and_the_button(self):
        """An error that leaves setup_run (the keyboard gone mid-write) after it changed another profile than
        the picked one: the sentence names that profile and the panel's one button, never "nothing changed"
        or the old panel's warnings."""
        self.assertTrue(main.guarded(main.setup_sync, {"standard": 3, "racing": None})["ok"])
        self.dev.steps = 0
        real = self.dev.write

        def gone(p):
            if self.dev.steps >= 8:                               # while profile 3 goes back to its original
                raise OSError(19, "No such device")
            return real(p)
        self.dev.write = gone
        r = main.guarded(main.setup_sync, {"standard": 4, "racing": None})
        marked = sorted(m["profile"] for m in gamepad.read_markers(self.store).values())
        self.assertEqual(marked, [3])
        self.assertEqual(r, {"ok": False, "message": f"{main.MSG_IO} {main.listed(marked)} may be only partly "
                                                     "changed; press the button again to finish it."})
        self.dev.write = real
        self.assertEqual(main.guarded(main.setup_sync, {"standard": 4, "racing": None})["layouts"], {"4": "standard"})

    def test_left_profile_is_named_in_plain_words(self):
        f = self.dev.files
        f[28095] = gamepad.bp.remap_file(gamepad.bp.R_GAMEPAD, 0)
        f[28096] = gamepad.bp.assignment_map([(4, 28095)])
        f[28030] = gamepad.bp.profile_file(f[28030], 28096)
        r = main.guarded(main.setup_sync, {"standard": 2, "racing": None})
        self.assertEqual(r, {"ok": True, "layouts": {"2": "standard"}, "left": [4], "message":
                             "Standard is now on profile 2 (Fn+W), and profiles 1, 3 and 5 type as before. Switch "
                             "profiles with Fn+Q to Fn+T. Profile 4 was left as it is: it has gamepad "
                             "buttons that this tool did not make."})
        self.assertEqual(self.status()["setup"], {
            "state": "set up", "layouts": {"2": "standard"}, "reason": "", "note": "Profile 4 keeps its own gamepad buttons.",
            "line": "Standard on profile 2 (Fn+W). Profile 4 keeps its own gamepad buttons; the other profiles type. "
                    "Switch profiles with Fn+Q to Fn+T.", "action": "none"})

    def test_busy_and_bad_profile(self):
        with mock.patch.object(gamepad.osplat, "vendor_holders", lambda: ["brave (pid 7)"]):
            r = main.guarded(main.setup_sync, {"standard": 2, "racing": None})
        self.assertEqual(r, {"ok": False, "message": "Another program (brave) is using the keyboard. Close it, then "
                                                     "try again. Nothing was written."})
        self.assertEqual(main.guarded(main.setup_sync, "x"),
                         {"ok": False, "message": "The choice must name a profile for Standard and one (or none) for "
                                                  "Racing, not x. Nothing on the keyboard was changed."})
        for bad, said in (({"standard": 0, "racing": 3}, "Standard's profile must be a number from 1 to 5, not 0."),
                          ({"standard": 2, "racing": "3"}, "Racing's profile must be a number from 1 to 5 or none, not 3."),
                          ({"standard": 3, "racing": 3}, "Standard and Racing cannot both go on profile 3."),
                          ({"standard": 2}, "The choice must name a profile for Standard and one (or none) for Racing")):
            self.assertTrue(main.guarded(main.setup_sync, bad)["message"].startswith(said), bad)
        self.assertFalse(os.path.exists(os.path.join(self.store, gamepad.DEST_FILE)))
        self.assertEqual(self.changed(), [])

    def test_progress_while_the_button_runs_takes_no_lock(self):
        """S6: the panel polls progress() about every 0.5 s while setup runs; it answers from memory, and a status
        poll during the job carries the same step."""
        started, release = threading.Event(), threading.Event()
        real = gamepad.setup_run

        def slow(choice, st, progress=None):
            def gated(step, total, text):
                progress(step, total, text)
                if text == "Profile 3: writing Standard":
                    started.set()
                    release.wait(5)
            return real(choice, st, gated)

        async def scenario():
            pl = main.Plugin()
            await pl.status(True)
            self.assertEqual(await pl.progress(), {"busy": False, "progress": None})
            with mock.patch.object(gamepad, "setup_run", slow):
                t = asyncio.ensure_future(pl.setup())
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                during = await pl.progress()
                poll = await pl.status(False)
                release.set()
                done = await t
            return during, poll, done, await pl.progress()
        during, poll, done, after = run(scenario())
        step = {"job": "setup", "step": 2, "total": 5, "text": "Profile 3: writing Standard"}
        self.assertEqual(during, {"busy": True, "progress": step})
        self.assertEqual((poll["busy"], poll["progress"]), (True, step))
        self.assertTrue(done["ok"], done)
        self.assertEqual(after, {"busy": False, "progress": None})

    def test_a_cancelled_setup_leaves_no_step_and_rereads_the_profiles(self):
        """L4 of an earlier review: the panel closing (or Decky unloading) cancels the awaiting setup()
        call while the worker thread still writes. busy stays true until that thread ends; then progress() shows no
        step of it (not the last one, which would read as a job still running), and the next status reads the
        profiles again (the job changed them), not the poll's cached ones."""
        started, release = threading.Event(), threading.Event()
        real = gamepad.setup_run

        def slow(choice, st, progress=None):
            def gated(step, total, text):
                progress(step, total, text)
                if text == "Profile 3: writing Standard":
                    started.set()
                    release.wait(5)
            return real(choice, st, gated)

        async def scenario():
            pl = main.Plugin()
            before = await pl.status(True)
            with mock.patch.object(gamepad, "setup_run", slow):
                t = asyncio.ensure_future(pl.setup())
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                t.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t
                during = await pl.progress()
                release.set()
                for _ in range(500):                    # the worker ends; its callback frees the lock
                    if not pl.lock.locked():
                        break
                    await asyncio.sleep(0.01)
            return before, during, await pl.progress(), await pl.status(False)
        before, during, after, poll = run(scenario())
        self.assertEqual(before["setup"]["state"], "not set up")
        self.assertEqual(during["busy"], True)
        self.assertEqual(after, {"busy": False, "progress": None})
        self.assertEqual(poll["setup"]["state"], "set up")      # a full read, though the panel asked for a poll
        self.assertEqual(poll["on"], {"3": "standard", "4": "racing"})

    def test_b1_a_profile_changed_after_a_reset_can_be_chosen(self):
        """B1 of an earlier review, replayed: the user switches a key off on profile 4, sets
        up (Standard alone on 3), puts the keyboard back, switches a key off on profile 3, then picks Standard 3 and
        Racing 4 in the Change dialog. Before dd7938d profile 3 was refused and the status said "Press the button to
        fix it", which repeated the refusal; now both go on and the status says set up."""
        files = self.dev.files

        def key_off(fid):                               # key a: normal function off (the user's own key setting)
            km = bytearray(files[fid])
            km[2 + 4] &= ~1
            files[fid] = bytes(km)
        key_off(28033)                                  # profile 4's key-mapping file
        self.assertEqual(self.status()["proposal"]["line"],
                         "Standard goes on profile 3 (Fn+E). Racing has no free profile: press Change to pick one.")
        self.assertTrue(run(main.Plugin().setup())["ok"])
        self.assertTrue(run(main.Plugin().reset())["ok"])
        key_off(28023)                                  # profile 3's
        s = self.status()
        self.assertEqual((s["proposal"]["standard"], s["proposal"]["custom"]["3"]), (None, "keys switched off"))
        r = run(main.Plugin().setup({"standard": 3, "racing": 4}))
        self.assertEqual(r, {"ok": True, "layouts": {"3": "standard", "4": "racing"}, "left": [], "message":
                             "Standard is now on profile 3 (Fn+E) and Racing is now on profile 4 (Fn+R), and profiles "
                             "1, 2 and 5 type as before. Switch profiles with Fn+Q to Fn+T."})
        s = self.status()
        self.assertEqual(s["setup"]["state"], "set up")
        self.assertEqual(s["proposal"]["line"], "Standard is on profile 3 (Fn+E), Racing on 4 (Fn+R), as you chose.")
        self.assertIn("nothing was changed", run(main.Plugin().setup())["message"])

    def test_b4_b5_changes_made_outside_keep_the_layouts_and_a_put_back_does_not_ask_for_the_button(self):
        """B4 and B5 of an earlier review (decky/preview/fixtures.py build_since, build_left): set up,
        then the user changes an actuation on profile 3 and a secondary actuation on profile 4 in other software: still
        set up, the layouts stay, a press changes nothing. Then the user gives key x of profile 1 an own remap and puts
        the keyboard back: profile 1 is left as it is, and the status says "not set up" without asking for the button."""
        f, bp = self.dev.files, gamepad.bp
        self.assertTrue(run(main.Plugin().setup())["ok"])
        a = bytearray(f[28025])
        a[bp.actuation_entries(bytes(a))[29]] = 10
        f[28025] = bytes(a)
        sec = bytearray(f[28036])
        sec[5] = 31
        f[28036] = bytes(sec)
        s = self.status()
        self.assertEqual((s["setup"]["state"], s["proposal"]["line"], s["proposal"]["since"]),
                         ("set up", "Standard is on profile 3 (Fn+E), Racing on 4 (Fn+R).", [3, 4]))
        self.assertEqual(s["setup"]["line"], "Standard on profile 3 (Fn+E), Racing on 4 (Fn+R). Profiles 3 and 4 keep "
                         "the changes made to them outside this tool; the other profiles type. Switch profiles with "
                         "Fn+Q to Fn+T.")
        r = run(main.Plugin().setup())
        self.assertEqual(r["message"], "Standard is already on profile 3 (Fn+E) and Racing is already on profile 4 "
                         "(Fn+R), and profiles 1, 2 and 5 type as before; nothing was changed. Switch profiles with Fn+Q "
                         "to Fn+T. Profiles 3 and 4 keep the changes made to them outside this tool since this tool "
                         "changed them.")
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x1b)
        # profile 1 with the typing setup of an earlier version
        self.assertTrue(gamepad.cmd_typing(1, self.store).startswith("OK"))
        amap = bp.field(f[28000], bp.AMAP_OFS)
        f[amap] = bp.assignment_map([], [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)] if key == 27 else acts)
                                         for key, acts in bp.parse_assignment_map(f[amap])])
        r = run(main.Plugin().reset())
        self.assertIn("Profile 1 was left as it is", r["message"])
        s = self.status()
        self.assertEqual((s["setup"]["state"], s["setup"]["line"]), ("not set up", "Not set up. Profile 1 keeps the "
                         "typing setup this tool gave it, as it was changed outside this tool since and putting it back "
                         "would undo that change."))
        self.assertNotIn("Press the button", s["setup"]["line"])

    def test_the_line_never_promises_a_press_that_is_refused(self):
        """M2 of an earlier review in the panel: a full read and the polls after it say to choose
        another profile while a press is refused, and to press only when the press works."""
        f, bp, W = self.dev.files, gamepad.bp, gamepad.KEYS["w"]
        p = main.Plugin()
        self.assertTrue(run(p.setup())["ok"])
        f[28060] = bp.remap_file(bp.R_KEYBOARD, 0x29)
        amap, good = bp.field(f[28020], bp.AMAP_OFS), dict(f)

        def own(key):                                   # the user gives a key of profile 3 an own action
            f[amap] = bp.assignment_map([], [e for e in bp.parse_assignment_map(good[amap]) if e[0] != key]
                                        + [(key, [(0, 28060, bp.OPT_PRESS_RELEASE, 0)])])
        own(25)                                         # v, and z at 1.0 mm, both in no layout
        a = bytearray(f[28025])
        a[bp.actuation_entries(bytes(a))[gamepad.KEYS["z"]]] = 10
        f[28025] = bytes(a)
        self.set_mode(0)
        s = run(p.status(True))
        self.assertIn("Gamepad mode is off. Press the button to switch it on.", s["setup"]["line"])
        self.assertTrue(run(p.setup())["ok"])
        self.assertEqual((run(p.status(True))["setup"]["state"], f[28025]), ("set up", bytes(a)))
        own(W)                                          # a key of Standard itself
        line = ("Profile 3 cannot get Standard: it was changed outside this tool after this tool changed it, and putting "
                "it back would undo that change. Press Change to choose another profile.")
        self.assertEqual(run(p.status(True))["setup"]["line"], line)
        self.set_mode(0)
        self.assertEqual(run(p.status())["setup"]["line"], line)      # a poll
        self.assertFalse(run(p.setup())["ok"])
        self.assertTrue(run(p.setup({"standard": 5, "racing": 4}))["ok"])

    def test_racing_without_a_place_for_standard_asks_for_change(self):
        f = self.dev.files
        self.assertTrue(run(main.Plugin().setup())["ok"])
        for fid in (28020, 28023, 28025):
            f[fid] = self.orig[fid]
        km = bytearray(f[28023])
        km[2 + 4] &= ~1                                 # profile 3: no layout any more, key a switched off
        f[28023] = bytes(km)
        s = self.status()
        self.assertEqual(s["setup"]["line"], "Every profile from 2 to 5 carries your own key settings or a gamepad "
                                             "layout. Press Change to choose where the layouts go.")
        self.assertEqual((s["proposal"]["line"], s["on"]), ("Every profile from 2 to 5 carries your own key settings or a "
                                                            "gamepad layout. Choose where the layouts go. Now Racing is on "
                                                            "profile 4 (Fn+R).", {"4": "racing"}))

    def test_no_destination_asks_for_change_not_the_button(self):
        self.assertEqual(main.setup_line("needs the button again", None, gamepad.NO_FREE.format(n=5), ""),
                         "Every profile from 2 to 5 carries your own key settings. Press Change to choose where the "
                         "layouts go.")
        self.assertEqual(main.setup_line("needs the button again", {3: "standard"}, "profile 3 cannot get Standard: "
                                         "it was changed outside this tool after this tool changed it, and putting it "
                                         "back would undo that change", ""),
                         "Profile 3 cannot get Standard: it was changed outside this tool after this tool changed it, "
                         "and putting it back would undo that change. Press Change to choose another profile.")

    def test_a_stale_choice_is_said_before_the_proposal(self):
        with open(os.path.join(self.store, gamepad.DEST_FILE), "w") as fh:
            fh.write('{"standard": 9, "racing": 3}')
        pr = self.status()["proposal"]
        self.assertEqual((pr["source"], pr["stale"], pr["line"]), (
            "proposal", "profile 9 is not on this keyboard", "Your earlier choice is not used: profile 9 is not on this "
            "keyboard. Standard goes on profile 3 (Fn+E), Racing on 4 (Fn+R)."))
        self.assertTrue(run(main.Plugin().setup())["message"].startswith(
            "Your earlier choice of profiles is not used: profile 9 is not on this keyboard."))

    def test_physical_layout_for_the_picture(self):
        self.assertEqual(main.physical_of(None), "unknown")          # the GET failed
        for raw, want in ((2, "iso"), (1, "ansi"), (3, "unknown"), (0, "unknown")):
            self.dev.props[0x41] = raw
            with self.subTest(raw=raw):
                self.assertEqual(self.status()["physical"], want)
        self.assertIsNone(main.guarded(main.status_sync, False)["physical"])     # a poll does not read it

    def test_layouts_as_data_for_the_picture(self):
        r = run(main.Plugin().layouts())
        self.assertTrue(r["ok"], r)
        std, rac = r["layouts"]
        self.assertEqual((std["name"], std["title"], rac["name"], rac["title"]), ("standard", "Standard", "racing", "Racing"))
        self.assertEqual(len(std["keys"]), 28)
        self.assertEqual((std["keys"]["w"], rac["keys"]["w"], rac["keys"]["s"], std["keys"]["lwin"]),
                         ("ls_up", "rt", "lt", "guide"))
        self.assertEqual(std["analog"], ["w", "a", "s", "d", "i", "j", "k", "l", "capslock", "semicolon"])
        self.assertEqual(sorted(rac["analog"]), sorted(std["analog"]))
        self.assertEqual({k for k in std["keys"] if std["keys"][k] != rac["keys"][k]}, {"w", "s"})

    def test_a_second_press_while_one_runs_is_busy(self):
        started, release = threading.Event(), threading.Event()
        real = gamepad.setup_run

        def slow(*a):
            started.set()
            release.wait(5)
            return real(*a)

        async def scenario():
            pl = main.Plugin()
            with mock.patch.object(gamepad, "setup_run", slow):
                t = asyncio.ensure_future(pl.setup({"standard": 2, "racing": None}))
                await asyncio.get_running_loop().run_in_executor(None, started.wait, 5)
                during = await pl.reset()
                release.set()
                return during, await t
        during, first = run(scenario())
        self.assertEqual(during, {"ok": False, "busy": True, "message": main.MSG_BUSY})
        self.assertTrue(first["ok"], first)


class FourCases(ts.SetupBase):
    """The four starting states the panel cannot resolve by other buttons (an earlier review,
    "Cannot be resolved from the panel"): the status line and each result are one plain sentence that is true
    and ends in one of the panel's two actions, a replug, or a plain fact; no file id, path or command."""
    PLAIN = re.compile(r"gamepad\.py|/|\b\d{5}\b|--profile")
    setUp, status = OneButton.setUp, OneButton.status

    def line(self):
        s = self.status()
        self.assertNotRegex(s["setup"]["line"], self.PLAIN)
        return s["setup"]["line"]

    def press(self, fn, *a):
        r = main.guarded(fn, *a)
        self.assertNotRegex(r["message"].replace(gamepad.WEB_HUB_PAGE, ""), self.PLAIN)
        return r

    def test_foreign_profile_then_reset(self):
        f = self.dev.files
        f[28095] = gamepad.bp.remap_file(gamepad.bp.R_GAMEPAD, 0)
        f[28096] = gamepad.bp.assignment_map([(4, 28095)])
        f[28030] = gamepad.bp.profile_file(f[28030], 28096)
        self.orig = dict(f)
        self.assertEqual(self.line(), "Not set up yet.")
        self.assertTrue(self.press(main.setup_sync, {"standard": 2, "racing": None})["ok"])
        self.assertEqual(self.line(), "Standard on profile 2 (Fn+W). Profile 4 keeps its own gamepad buttons; the "
                                      "other profiles type. Switch profiles with Fn+Q to Fn+T.")
        r = self.press(main.reset_sync)
        self.assertEqual(r, {"ok": True, "left": [], "message": "Every profile this tool changed is back as it was. "
                                                                "Gamepad mode is off, so the keyboard types normally."})
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.line(), "Not set up yet.")

    def test_two_gamepads_one_without_copy(self):
        self.assertTrue(self.press(main.setup_sync, {"standard": 2, "racing": None})["ok"])
        for d in gamepad.find_backups(self.store, 28010):
            shutil.rmtree(d)
        self.assertTrue(gamepad.cmd_backup(None, 3, self.store).startswith("OK"))
        self.assertTrue(gamepad.cmd_apply(gamepad.DEFAULT_LAYOUT, 3, self.store).startswith("OK"))
        self.assertEqual(self.line(), "Profile 3 is a gamepad but not one of the profiles chosen for the layouts. Press "
                                      "the button to fix it.")
        r = self.press(main.setup_sync, {"standard": 3, "racing": None})
        self.assertTrue(r["ok"], r)
        self.assertRegex(r["message"], r"^Standard is now on profile 3 \(Fn\+E\), and profiles 1, 4 and 5 type as before\. "
                         r"Switch profiles with Fn\+Q to Fn\+T\. No copy of profile 2 from before this tool changed it is "
                         r"left, so it is not back as it was: this tool's gamepad buttons were taken off it and its keys "
                         r"type again; your own assignments on it stay; its former gamepad keys still react at a light "
                         r"touch\.$")
        self.assertEqual(self.line(), "Standard on profile 3 (Fn+E). The other profiles type. Switch profiles with "
                                      "Fn+Q to Fn+T.")
        r = self.press(main.reset_sync)
        self.assertEqual((r["ok"], r["message"]), (True, "Every profile this tool changed is back as it was. Gamepad mode "
                                                         "is off, so the keyboard types normally."))
        self.assertEqual(self.line(), "Not set up yet.")

    def test_reset_without_any_backup(self):
        """An earlier review M1 from the panel: the way back is offered and works with the data folder gone."""
        self.assertTrue(self.press(main.setup_sync)["ok"])
        shutil.rmtree(self.store)
        os.makedirs(self.store)
        self.assertTrue(self.press(main.web_hub_sync)["ok"])
        self.assertEqual(self.status()["setup"]["state"], "needs the button again")     # "not set up" would hide the way back
        r = self.press(main.reset_sync)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["message"].startswith("No copy of profile 3 from before this tool changed it is left, so it is "
                                                "not back as it was"), r)
        self.assertTrue(r["message"].endswith("Gamepad mode is off, so the keyboard types normally."), r)
        self.assertEqual(self.line(), "Not set up yet.")

    def test_interrupted_without_backup_cut_short(self):
        self.dev.fault(lambda c, f, s: c == gamepad.bp.C_WCHUNK and f == 28003, "drop", None)
        self.assertIn("stopped half-way", self.typing(1))
        self.dev.heal()
        for d in gamepad.find_backups(self.store, 28000):
            shutil.rmtree(d)
        self.assertEqual(self.line(), "A change to the keyboard was interrupted. Press the button to finish it.")
        r = self.press(main.setup_sync, {"standard": 2, "racing": None})
        self.assertEqual(r, {"ok": True, "layouts": {"2": "standard"}, "left": [1], "message":
                             "Standard is now on profile 2 (Fn+W), and profiles 3, 4 and 5 type as before. Switch "
                             "profiles with Fn+Q to Fn+T. Profile 1 was left as it is: an earlier change to it "
                             "was interrupted and cut part of its settings short, and no copy of it from before is left, "
                             "so it could not be repaired. As far as this tool can tell, it now types, also in gamepad "
                             "mode; \"Put the keyboard back as it was\" leaves it so."})
        self.assertEqual(self.line(), "Standard on profile 2 (Fn+W). Profile 1 could not be repaired after an "
                                      "interrupted change and stays as it is; the other profiles type. Switch profiles "
                                      "with Fn+Q to Fn+T.")
        r = self.press(main.reset_sync)
        self.assertEqual(r, {"ok": False, "left": [1], "message":
                             "Profile 2 is back as it was. Gamepad mode is off; whether profile 1 types could not be "
                             "checked. Profile 1 was left as it is: an earlier change to it was interrupted and cut part "
                             "of its settings short, and no copy of it from before is left, so it could not be repaired. "
                             "As far as this tool can tell, it now types, also in gamepad mode."})
        self.assertEqual(self.line(), "Not set up. Profile 1 could not be repaired after an interrupted change and stays "
                                      "as it is.")

    def test_profile_that_cannot_be_read(self):
        self.dev.fault(lambda c, f, s: c == gamepad.bp.C_OPEN and f == 28050, "drop", None)
        self.assertEqual(self.line(), "Profile 2 could not be read. Unplug and replug the keyboard, then press the button "
                                      "again.")
        self.assertEqual(self.press(main.setup_sync, {"standard": 3, "racing": None}), {
            "ok": False, "layouts": {}, "left": [], "message": "Profile 2 could not be read, so nothing was changed; "
            "press the button again, and if that does not help, unplug and replug the keyboard first."})
        self.assertEqual(self.press(main.reset_sync), {
            "ok": False, "left": [], "message": "Profile 2 could not be read, so no profile was put back; press "
            "\"Put the keyboard back as it was\" again, and if that does not help, unplug and replug the keyboard first. Gamepad mode is off; whether "
            "profile 2 types could not be checked."})
        self.assertEqual(self.changed(), [])
        self.dev.heal()                                           # the replug
        self.assertTrue(self.press(main.setup_sync, {"standard": 3, "racing": None})["ok"])
        self.assertEqual(self.line(), "Standard on profile 3 (Fn+E). The other profiles type. Switch profiles with "
                                      "Fn+Q to Fn+T.")

    # ---- an earlier review M1, M2, M3, L2: the panel's words for the same states
    def test_refused_gamepad_profile_leaves_the_mode_off(self):
        self.assertTrue(self.press(main.setup_sync, {"standard": 2, "racing": None})["ok"])
        with mock.patch.object(gamepad, "apply_one", side_effect=gamepad.Refused("planted")):
            r = self.press(main.setup_sync, {"standard": 3, "racing": None})
        self.assertEqual(r, {"ok": False, "layouts": {}, "left": [], "message":
                             "Profile 3 could not get Standard: this tool cannot change it safely; the details "
                             "are in the Decky log. Gamepad mode is off, so "
                             "every profile types."})
        self.assertEqual(self.pid, gamepad.PID_NORMAL)
        self.assertEqual(self.line(), "Not set up yet.")          # 2 is back as it was, 3 was not changed

    def test_profile_without_key_mapping_file(self):
        f = self.dev.files
        f[28030] = ts.no_keymap(f[28030])
        self.orig = dict(f)
        self.assertEqual(self.line(), "Not set up yet.")          # nothing is to be changed on it: not named
        self.assertEqual(self.press(main.setup_sync, {"standard": 2, "racing": None}), {"ok": True, "layouts": {"2": "standard"}, "left": [], "message":
                         "Standard is now on profile 2 (Fn+W), and profiles 1, 3, 4 and 5 type as before. Switch "
                         "profiles with Fn+Q to Fn+T."})
        self.assertEqual(self.line(), "Standard on profile 2 (Fn+W). The other profiles type. Switch profiles with "
                                      "Fn+Q to Fn+T.")

    def test_reset_when_the_mode_does_not_switch_off(self):
        self.assertTrue(self.press(main.setup_sync, {"standard": 2, "racing": None})["ok"])
        real = self.set_mode
        with mock.patch.object(gamepad, "set_mode", lambda v, store=None: False if v == 0 else real(v, store)):
            r = self.press(main.reset_sync)
        self.assertEqual(r, {"ok": False, "left": [], "message":
                             "Gamepad mode did not switch off, so no profile was put back: gamepad mode is still on and "
                             "every profile is as it was; press \"Put the keyboard back as it was\" again."})

    def test_missing_file_is_a_fact(self):
        del self.dev.files[28050]
        self.assertEqual(self.line(), "Not set up. Profile 2 names a file the keyboard does not have, so this tool "
                                      "cannot change it.")
        self.assertEqual(self.press(main.setup_sync, {"standard": 2, "racing": None}), {"ok": False, "layouts": {}, "left": [], "message":
                         "Profile 2 could not get Standard: it names a file the keyboard does not have; press Change "
                         "to choose another profile. Nothing was changed, and gamepad mode is off."})


if __name__ == "__main__":
    unittest.main()
