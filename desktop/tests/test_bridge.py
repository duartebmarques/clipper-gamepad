"""Unit tests of desktop/bridge.py. No keyboard is touched: the real backend runs with its device calls mocked, and the
process tests start bridge.py beside a small stand-in backend.
Run: python3 -m unittest discover -s desktop/tests -p 'test_*.py'"""
import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
import bridge  # noqa: E402

# A backend whose setup runs until the file "go" appears, then leaves the file "written": a write to the keyboard.
BACKEND = '''
import asyncio, os, time
D = os.environ["HOME"]
def write():
    open(D + "/started", "w").close()
    while not os.path.exists(D + "/go"):
        time.sleep(0.01)
    open(D + "/written", "w").close()
    return {"ok": True}
class Plugin:
    async def setup(self, choice=None):
        return await asyncio.get_running_loop().run_in_executor(None, write)
    async def progress(self):
        return {"busy": os.path.exists(D + "/started"), "progress": None}
'''


class RealBackend(unittest.TestCase):
    """The plugin's own backend behind the bridge, the device calls mocked."""

    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        p = mock.patch.dict(os.environ, {"HOME": home.name})
        p.start()
        cls.addClassCleanup(p.stop)
        os.environ.pop("DECKY_USER_HOME", None)
        cls.home = home.name
        cls.plugin = bridge.load_plugin()
        cls.main = sys.modules["main"]
        cls.gamepad = cls.main.gamepad
        for h in bridge.logging.getLogger("clipper-gamepad").handlers:
            cls.addClassCleanup(h.close)

    def ask(self, line):
        return asyncio.run(bridge.answer(self.plugin, line))

    def call(self, method, *args):
        r = self.ask(json.dumps({"id": 7, "method": method, "args": args}))
        self.assertEqual(r["id"], 7)
        json.dumps(r)
        return r

    def test_the_panels_calls_reach_the_plugin(self):
        with mock.patch.object(self.gamepad, "usb_pid", lambda: None), \
             mock.patch.object(self.gamepad, "Session", side_effect=self.gamepad.NotFound("no keyboard")):
            self.assertEqual(self.call("status", True)["result"]["message"], self.main.MSG_ABSENT)
            for method in ("setup", "reset", "web_hub"):
                self.assertIn(self.main.MSG_ABSENT, self.call(method)["result"]["message"], method)
        self.assertEqual(self.call("progress")["result"], {"busy": False, "progress": None})
        self.assertEqual([x["name"] for x in self.call("layouts")["result"]["layouts"]], ["standard", "racing"])

    def test_the_calls_are_those_of_the_panel(self):
        with open(os.path.join(ROOT, "decky", "src", "index.tsx"), encoding="utf-8") as f:
            panel = set(re.findall(r'callable<.*>\("(\w+)"\)', f.read()))
        self.assertEqual(set(bridge.CALLS), panel)

    def test_other_methods_are_refused(self):
        for method in ("apply", "restore", "set_mode", "__init__", "_write", "lock", None):
            self.assertIn("no such call", self.call(method)["error"], method)

    def test_a_malformed_line_is_an_error_reply(self):
        for line in ("nonsense\n", "[]\n", "3\n", "{}\n", '{"id": 1}\n'):
            self.assertIn("error", self.ask(line), line)
        self.assertIn("error", self.call("progress", 1, 2))

    def no_access(self, installed):
        """A full status while the keyboard is there and closed to this user; `installed`: the system's rule file."""
        err = self.gamepad.NoAccess("cannot open the keyboard (permission denied): x")
        with mock.patch.object(self.gamepad, "usb_pid", lambda: self.gamepad.PID_NORMAL), \
             mock.patch.object(self.gamepad.osplat, "vendor_holders", lambda: []), \
             mock.patch.object(bridge, "INSTALLED", installed), \
             mock.patch.object(self.gamepad, "Session", side_effect=err):
            return self.call("status", True)["result"]

    def test_no_access_offers_to_allow_it(self):
        r = self.no_access(os.path.join(self.home, "none"))
        self.assertFalse(r["ok"])
        self.assertIs(r["access"], True)
        self.assertEqual((r["replug"], r["message"]), (False, bridge.ACCESS_HELP))
        cause, advice = bridge.ACCESS_HELP[:len(bridge.ACCESS_CAUSE)], bridge.ACCESS_HELP[len(bridge.ACCESS_CAUSE):]
        self.assertEqual((cause, advice[:1], advice.count(".")), (bridge.ACCESS_CAUSE, " ", 1))      # two whole sentences

    def test_no_access_with_the_rule_installed_says_replug(self):
        r = self.no_access(os.path.join(ROOT, "udev", bridge.RULE))
        self.assertIs(r["access"], True)
        self.assertEqual((r["replug"], r["message"]), (True, bridge.MSG_REPLUG))
        other = os.path.join(self.home, "other.rules")      # a file of that name with another content is not the rule
        with open(other, "w") as f:
            f.write("# old\n")
        self.assertEqual(self.no_access(other)["message"], bridge.ACCESS_HELP)

    def test_other_failures_do_not_offer_access(self):
        with mock.patch.object(self.gamepad, "usb_pid", lambda: None), \
             mock.patch.object(self.gamepad, "Session", side_effect=self.gamepad.NotFound("no keyboard")):
            self.assertNotIn("access", self.call("status", True)["result"])

    def test_the_terminal_command_copies_the_rule(self):
        rule = os.path.join(self.home, ".local", "share", "clipper-gamepad", bridge.RULE)
        self.assertIn("sudo cp ~/.local/share/clipper-gamepad/" + bridge.RULE, bridge.TERMINAL)
        with open(rule) as a, open(os.path.join(ROOT, "udev", bridge.RULE)) as b:
            self.assertEqual(a.read(), b.read())

    def test_the_log_is_where_the_texts_say(self):
        with mock.patch.object(self.gamepad, "usb_pid", side_effect=ZeroDivisionError("boom")):
            r = self.call("status", True)["result"]
        self.assertIn(bridge.LOG, r["message"])
        self.assertNotIn("Decky", r["message"])
        with open(bridge.LOG.replace("~", self.home, 1), encoding="utf-8") as f:
            self.assertIn("boom", f.read())


class AllowAccess(unittest.TestCase):
    """allow_access with a stand-in pkexec, the only program on PATH: nothing here can ask for or use real rights."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        self.bin = os.path.join(self.d, "bin")
        os.mkdir(self.bin)
        p = mock.patch.dict(os.environ, {"PATH": self.bin})
        p.start()
        self.addCleanup(p.stop)
        self.plugin = bridge.with_access(object)()

    def program(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)

    def allow(self):
        r = asyncio.run(bridge.answer(self.plugin, '{"id": 1, "method": "allow_access", "args": []}'))
        return r["result"]

    def test_success_hands_root_the_fixed_command_and_the_rule(self):
        self.program("pkexec", f'printf "%s\\0" "$@" > {self.d}/args; /bin/cat > {self.d}/stdin\n')
        self.assertEqual(self.allow(), {"ok": True, "message": bridge.MSG_ALLOWED})
        with open(self.d + "/args") as f:
            self.assertEqual(f.read().split("\0")[:-1], ["--disable-internal-agent", "/bin/sh", "-c", bridge.AS_ROOT])
        with open(self.d + "/stdin", "rb") as a, open(os.path.join(ROOT, "udev", bridge.RULE), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_pkexec_does_not_see_the_login_shell(self):
        """It refuses to work for a user whose SHELL is not in /etc/shells; everything else it needs stays."""
        self.program("pkexec", f'/usr/bin/env > {self.d}/env; /bin/cat > /dev/null\n')
        with mock.patch.dict(os.environ, {"SHELL": "/home/x/bin/fish", "XDG_SESSION_ID": "3"}):
            self.assertTrue(self.allow()["ok"])
        with open(self.d + "/env") as f:
            env = f.read().splitlines()
        self.assertEqual([e for e in env if e.startswith("SHELL=/home/x")], [])
        self.assertIn("XDG_SESSION_ID=3", env)

    def test_the_command_holds_nothing_from_outside(self):
        """The same text under another user, home, language and place of the program; and no path but the system's."""
        out = []
        for n in "ab":
            d = os.path.join(self.d, n + "; touch x")
            os.makedirs(d)
            shutil.copy(os.path.join(ROOT, "desktop", "bridge.py"), d)
            out.append(subprocess.run([sys.executable, "-B", "-c", "import bridge; print(repr(bridge.ALLOW))"], cwd=d,
                                      env={"HOME": d, "USER": n, "LANG": n, "PYTHONPATH": d}, text=True, check=True,
                                      capture_output=True).stdout)
        self.assertEqual(out, [repr(bridge.ALLOW) + "\n"] * 2)
        self.assertEqual(set(re.findall(r"(?<!\w)/[\w./-]+", bridge.AS_ROOT)),
                         {"/etc/udev/rules.d", "/etc/udev/rules.d/.70-clipper.rules.new", bridge.INSTALLED})
        self.assertEqual(set(re.findall(r"\$.\w*", bridge.AS_ROOT)), {"$new"})
        with self.assertRaises(TypeError):                  # and the page has no way to hand anything in
            asyncio.run(self.plugin.allow_access("x"))

    def as_root(self, rule, udevadm="exit 0"):
        """Run the very text root gets, with the system's folder moved into the test's and a stand-in udevadm."""
        rules = os.path.join(self.d, "rules.d")
        self.assertEqual(bridge.AS_ROOT.count("/etc/"), 3)
        self.program("udevadm", f'echo "$*" >> {self.d}/udevadm\n{udevadm}\n')
        r = subprocess.run(["/bin/sh", "-c", bridge.AS_ROOT.replace("/etc/udev/rules.d", rules)], input=rule,
                           env={"PATH": self.bin + ":/usr/bin:/bin"}, capture_output=True, timeout=60)
        return r.returncode, rules

    def test_what_root_runs_installs_the_rule(self):
        code, rules = self.as_root(bridge.rule_text())
        self.assertEqual(code, 0)
        self.assertEqual(os.listdir(rules), [bridge.RULE])
        path = os.path.join(rules, bridge.RULE)
        self.assertEqual(os.stat(path).st_mode & 0o7777, 0o644)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), bridge.rule_text())
        with open(self.d + "/udevadm") as f:
            self.assertEqual(f.read().splitlines(),
                             ["control --reload", "trigger --subsystem-match=hidraw", "settle --timeout=10"])

    def test_what_root_runs_reports_a_failed_step(self):
        self.assertEqual(self.as_root(bridge.rule_text(), "exit 1")[0], 3)
        self.assertEqual(self.as_root(bridge.rule_text(), "exit 127")[0], 3)    # never taken for pkexec's own 127
        code, rules = self.as_root(b"")                                         # the window's program died: no empty rule
        self.assertEqual(code, 3)
        with open(os.path.join(rules, bridge.RULE), "rb") as f:
            self.assertEqual(f.read(), bridge.rule_text())

    def test_each_failure_says_what_happened(self):
        prefix = "Error executing command as another user: "                    # pkexec's own words (polkit 127)
        for code, err, message in (
                (126, prefix + "Request dismissed", bridge.MSG_CANCELLED),
                (127, prefix + "Not authorized", bridge.MSG_NOT_ALLOWED),
                (127, prefix + "No authentication agent found.", bridge.MSG_NO_WINDOW),
                (127, "pkexec must be setuid root", bridge.MSG_NO_WINDOW),
                (3, "mkdir: read-only file system", bridge.MSG_FAILED)):
            with self.subTest(err=err):
                self.program("pkexec", f'echo "{err}" >&2; exit {code}\n')
                self.assertEqual(self.allow(), {"ok": False, "message": message})

    def test_no_pkexec_gives_the_terminal_command(self):
        r = self.allow()
        self.assertFalse(r["ok"])
        self.assertIn(bridge.TERMINAL, r["message"])

    def test_a_pkexec_that_cannot_start(self):
        self.program("pkexec", "")
        with open(os.path.join(self.bin, "pkexec"), "w") as f:
            f.write("#!/no/such/shell\n")
        with self.assertLogs("clipper-gamepad", "ERROR"):
            self.assertEqual(self.allow(), {"ok": False, "message": bridge.MSG_FAILED})

    def hanging(self):
        self.program("pkexec", f"echo $$ > {self.d}/new; /bin/mv {self.d}/new {self.d}/pid; exec /bin/sleep 600\n")

    def pid(self):
        with open(self.d + "/pid") as f:
            return int(f.read())

    def test_a_hang_ends_and_leaves_no_process(self):
        self.hanging()
        with mock.patch.object(bridge, "ALLOW_WAIT", 2):
            self.assertEqual(self.allow(), {"ok": False, "message": bridge.MSG_NO_PASSWORD})
        with self.assertRaises(ProcessLookupError):
            os.kill(self.pid(), 0)

    def test_a_hang_after_the_password_is_not_called_unchanged(self):
        self.hanging()
        kill, killed = subprocess.Popen.kill, []

        def end():
            for p in killed:
                kill(p)
                p.wait()
        self.addCleanup(end)

        def refused(p):                     # what the system answers once the process is root's
            killed.append(p)
            raise PermissionError(1, "Operation not permitted")
        with mock.patch.object(bridge, "ALLOW_WAIT", 1), mock.patch.object(subprocess.Popen, "kill", refused):
            self.assertEqual(self.allow(), {"ok": False, "message": bridge.MSG_UNFINISHED})

    def test_the_window_stays_usable_and_asks_once(self):
        self.hanging()

        async def both():
            first = asyncio.create_task(self.plugin.allow_access())
            end = time.monotonic() + 20
            while not os.path.exists(self.d + "/pid"):
                self.assertLess(time.monotonic(), end, "pkexec did not start")
                await asyncio.sleep(0.01)
            try:
                second = await self.plugin.allow_access()   # answered while the first one waits
                self.assertFalse(first.done())
            finally:
                os.kill(self.pid(), signal.SIGKILL)
            await first
            return second, self.plugin.asking
        with mock.patch.object(bridge, "ALLOW_WAIT", 30):       # so a second pkexec would fail this test, not hang it
            self.assertEqual(asyncio.run(both()), ({"ok": False, "message": bridge.MSG_WAITING}, False))


class Process(unittest.TestCase):
    """bridge.py as main.js starts it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name
        for sub in ("desktop", "decky", "udev"):
            os.makedirs(os.path.join(self.d, sub))
        shutil.copy(os.path.join(ROOT, "desktop", "bridge.py"), os.path.join(self.d, "desktop"))
        shutil.copy(os.path.join(ROOT, "udev", bridge.RULE), os.path.join(self.d, "udev"))
        with open(os.path.join(self.d, "decky", "main.py"), "w") as f:
            f.write(BACKEND)
        self.p = subprocess.Popen([sys.executable, "-I", "-B", os.path.join(self.d, "desktop", "bridge.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd="/",
                                  env={**os.environ, "HOME": self.d})
        self.addCleanup(self.stop)

    def stop(self):
        self.p.kill()
        self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except OSError:
                pass

    def path(self, name):
        return os.path.join(self.d, name)

    def ask(self, **call):
        self.p.stdin.write(json.dumps(call) + "\n")
        self.p.stdin.flush()

    def reply(self):
        killer = threading.Timer(20, self.p.kill)       # a missing reply ends the test instead of hanging it
        killer.start()
        try:
            return json.loads(self.p.stdout.readline() or "null")
        finally:
            killer.cancel()

    def started(self):
        """The write runs: progress() answers meanwhile and says so."""
        for n in range(2000):
            self.ask(id=100 + n, method="progress", args=[])
            r = self.reply()
            self.assertEqual(r["id"], 100 + n)
            if r["result"]["busy"]:
                return
        self.fail("setup did not start")

    def test_progress_answers_while_setup_runs(self):
        self.ask(id=1, method="setup", args=[])
        self.started()
        self.assertFalse(os.path.exists(self.path("written")))
        open(self.path("go"), "w").close()
        self.assertEqual(self.reply(), {"id": 1, "result": {"ok": True}})

    def test_a_malformed_line_does_not_end_it(self):
        self.p.stdin.write("nonsense\n")
        self.p.stdin.flush()
        self.assertIsNone(self.reply()["id"])
        self.ask(id=2, method="progress", args=[])
        self.assertEqual(self.reply()["id"], 2)

    def test_closing_the_window_lets_a_write_finish(self):
        self.ask(id=1, method="setup", args=[])
        self.started()
        self.p.stdin.close()                            # the window closed, and its program is gone
        self.p.stdout.close()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.p.wait(0.5)
        open(self.path("go"), "w").close()
        self.assertEqual(self.p.wait(20), 0)
        self.assertTrue(os.path.exists(self.path("written")))

    def test_a_logout_or_closed_terminal_lets_a_write_finish(self):
        for name in ("SIGTERM", "SIGHUP", "SIGINT"):
            with self.subTest(signal=name):
                self.stop()
                self.setUp()
                self.ask(id=1, method="setup", args=[])
                self.started()
                self.p.send_signal(getattr(signal, name))
                self.p.stdin.close()
                with self.assertRaises(subprocess.TimeoutExpired):
                    self.p.wait(0.3)
                open(self.path("go"), "w").close()
                self.assertEqual(self.p.wait(20), 0)
                self.assertTrue(os.path.exists(self.path("written")))

    def test_it_ends_when_the_window_closes(self):
        self.p.stdin.close()
        self.assertEqual(self.p.wait(20), 0)


if __name__ == "__main__":
    unittest.main()
