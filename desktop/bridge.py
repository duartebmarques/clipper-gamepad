"""The desktop window's backend: the Decky plugin's own Plugin class (decky/main.py), fed through stdin and stdout.

One JSON line per call, {"id": 1, "method": "status", "args": [true]}; one per reply, {"id": 1, "result": ...} or
{"id": 1, "error": "..."}, in the order the calls end (progress is asked for while setup runs). When stdin closes, the
calls that run are finished first: closing the window never cuts a write to the keyboard off.
One call is the window's own: allow_access, which gives this user access to the keyboard after the system's password
window. Started by desktop/main.js; nothing here talks to the keyboard."""
import asyncio
import json
import logging
import logging.handlers
import os
import shutil
import signal
import subprocess
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the repo, or its same tree in the AppImage
CALLS = ("status", "setup", "reset", "web_hub", "progress", "layouts",  # what decky/src/index.tsx calls; but the last
         "allow_access")                                                # one: only after a status with "access": true
DATA = os.path.join("~", ".local", "share", "clipper-gamepad")          # as decky/main.py store()
LOG = os.path.join(DATA, "clipper-gamepad.log")
RULE = "70-clipper.rules"
INSTALLED = "/etc/udev/rules.d/" + RULE
ACCESS_CAUSE = "The keyboard is there, but this user may not open it."
ACCESS_HELP = ACCESS_CAUSE + (" Allow access once: your system asks for a password, then installs a small rule for this "
                              "keyboard.")          # the advice is one sentence of its own: a page may drop it once it is over
MSG_REPLUG = ("The access rule is installed, but this user still may not open the keyboard. Unplug the keyboard and plug "
              "it in again; if that does not help, restart the computer.")
MSG_ALLOWED = "Access to the keyboard is allowed."
MSG_CANCELLED = "Cancelled: nothing was changed. The keyboard stays closed to this user until you allow access."
MSG_NOT_ALLOWED = ("Your system refused: the password was wrong, or this user may not change system settings. Nothing was "
                   "changed. Try again, or ask whoever manages this computer.")
MSG_WAITING = "Your system is already asking for the password. Look for its window."
MSG_NO_PASSWORD = "Nobody entered the password in time. Nothing was changed. Try again."
MSG_UNFINISHED = ("The system has not finished installing the access rule. Wait a minute, then "
                  "unplug and replug the keyboard.")
TERMINAL = ("Run this once in a terminal, then unplug and replug the keyboard: "
            f"sudo cp {DATA}/{RULE} /etc/udev/rules.d/ && sudo udevadm control -R")
MSG_NO_WINDOW = "This system could not show its password window. " + TERMINAL
MSG_FAILED = f"The access rule could not be installed (details are in {LOG}). " + TERMINAL

ALLOW_WAIT = 180                        # seconds for finding and typing the password, and for the work after it
# What root runs, a constant. The rule comes through stdin: root cannot read this program's files inside a mounted
# AppImage, and must not read one that the user can change. It appears under its name only when complete. Exit 3 = a step
# failed; 126 and 127 are pkexec's own.
AS_ROOT = """umask 022; new=/etc/udev/rules.d/.70-clipper.rules.new
mkdir -p /etc/udev/rules.d && cat > "$new" && test -s "$new" && chmod 0644 "$new" &&
mv -f "$new" /etc/udev/rules.d/70-clipper.rules &&
udevadm control --reload && udevadm trigger --subsystem-match=hidraw || exit 3
udevadm settle --timeout=10 || true"""
ALLOW = ("--disable-internal-agent", "/bin/sh", "-c", AS_ROOT)          # without a password window: fail, ask no terminal


def rule_text():
    with open(os.path.join(ROOT, "udev", RULE), "rb") as f:
        return f.read()


def rule_installed():
    try:
        with open(INSTALLED, "rb") as f:
            return f.read() == rule_text()
    except OSError:
        return False


def allow_access_sync():
    """Install the rule as root through pkexec, which shows the system's password window; {"ok", "message"}."""
    log = logging.getLogger("clipper-gamepad")
    pkexec = shutil.which("pkexec")
    if not pkexec:
        log.warning("allow access: no pkexec")
        return {"ok": False, "message": MSG_NO_WINDOW}
    try:
        rule = rule_text()
        p = subprocess.Popen([pkexec, *ALLOW], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             cwd="/", env={k: v for k, v in os.environ.items() if k != "SHELL"})   # pkexec refuses a
                                                    # shell that /etc/shells does not list; it is of no use here
    except OSError:
        log.exception("allow access: could not start")
        return {"ok": False, "message": MSG_FAILED}
    try:
        err = p.communicate(rule, ALLOW_WAIT)[1].decode(errors="replace").strip()
    except subprocess.TimeoutExpired:
        log.warning("allow access: no end after %s s", ALLOW_WAIT)
        try:
            p.kill()                        # possible only until the password is accepted: after that it is root's
        except PermissionError:
            return {"ok": False, "message": MSG_UNFINISHED}
        p.wait()
        return {"ok": False, "message": MSG_NO_PASSWORD}
    finally:
        p.stdin.close()
        p.stderr.close()
    log.info("allow access: pkexec ended with %s: %s", p.returncode, err)
    if p.returncode == 0:
        return {"ok": True, "message": MSG_ALLOWED}
    if p.returncode == 126:
        return {"ok": False, "message": MSG_CANCELLED}
    if p.returncode == 127:                 # refused, or pkexec itself could not work: only its text tells them apart
        return {"ok": False, "message": MSG_NOT_ALLOWED if "Not authorized" in err else MSG_NO_WINDOW}
    return {"ok": False, "message": MSG_FAILED}


def with_access(base):
    """The plugin's backend class, and what only the window can do: ask the system for access to the keyboard."""
    class Plugin(base):
        asking = False

        async def status(self, full=False):
            r = await super().status(full)
            if not r.get("ok") and ACCESS_HELP in r.get("message", ""):
                r = dict(r, access=True, replug=rule_installed())
                if r["replug"]:
                    r["message"] = MSG_REPLUG
            return r

        async def allow_access(self):
            if self.asking:
                return {"ok": False, "message": MSG_WAITING}
            self.asking = True
            try:
                return await asyncio.get_running_loop().run_in_executor(None, allow_access_sync)
            finally:
                self.asking = False
    return Plugin


def load_plugin():
    """decky/main.py, with a stand-in for the `decky` module of Decky Loader: a log file and the texts that differ."""
    logger = logging.getLogger("clipper-gamepad")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        data = os.path.expanduser(DATA)
        os.makedirs(data, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(os.path.expanduser(LOG), maxBytes=500_000, backupCount=1,
                                                       encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        shutil.copyfile(os.path.join(ROOT, "udev", RULE), os.path.join(data, RULE))     # for TERMINAL: root cannot
    except OSError as e:                                                                # read inside a mounted AppImage
        print(f"clipper-gamepad: no log: {e}", file=sys.stderr)
        handler = logging.NullHandler()
    logger.addHandler(handler)
    sys.modules["decky"] = types.SimpleNamespace(logger=logger, LOG_NAME=LOG, ACCESS_HELP=ACCESS_HELP)
    sys.path.insert(0, os.path.join(ROOT, "decky"))
    import main
    return with_access(main.Plugin)()


async def answer(plugin, line):
    """One call's reply; whatever is wrong with the call becomes its error."""
    call_id = None
    try:
        call = json.loads(line)
        call_id, method, args = call["id"], call["method"], call["args"]
        if method not in CALLS:
            raise ValueError(f"no such call: {method}")
        return {"id": call_id, "result": await getattr(plugin, method)(*args)}
    except Exception as e:  # noqa: BLE001 - one bad call must not end the others
        return {"id": call_id, "error": f"{type(e).__name__}: {e}"}


async def serve(plugin, read, write):
    """Answer the calls of read() (one line; "" = the window is closed), several at once, then finish those that run."""
    async def one(line):
        write(json.dumps(await answer(plugin, line)) + "\n")
    running = set()
    while line := await asyncio.get_running_loop().run_in_executor(None, read):
        task = asyncio.create_task(one(line))
        running.add(task)
        task.add_done_callback(running.discard)
    await asyncio.gather(*running)


def send(text):
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except OSError:                         # the window is gone: the call's work is done, nobody reads the reply
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


if __name__ == "__main__":
    # Ctrl+C, a closed terminal, a logout: they end the window, whose end closes stdin; a write that runs still ends well.
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_IGN)
    asyncio.run(serve(load_plugin(), sys.stdin.readline, send))
