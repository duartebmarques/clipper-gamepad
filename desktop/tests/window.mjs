// Checks of the built program (desktop/build.sh first) with a stand-in backend, off screen: Electron's headless platform,
// an empty home, no keyboard. Usage: node desktop/tests/window.mjs [net|write|signal|quit|copy|hidden ...]   (needs strace for net,
// kwin_wayland and dbus-run-session for hidden: only a real compositor tells a page that its window is minimized)
// Prints one line per check; exit 1 when one failed.
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const HERE = import.meta.dirname, PORT = 9417, MAIN = 9418;
const D = fs.mkdtempSync(path.join(os.tmpdir(), "clipper-window-"));
const APP = path.join(D, "app");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = 0;
const check = (ok, what) => { console.log(`${ok ? "ok  " : "FAIL"} ${what}`); if (!ok) failed++; };
const until = async (f, ms = 15000) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(100)) { const r = await f(); if (r) return r; }
  return null;
};

// setup writes until the file "go" is there; "polls" gets a character per status read, "backends" one per backend.
const BACKEND = `
import asyncio, os, time
H = os.environ["HOME"]
def note(name):
    with open(os.path.join(H, name), "a") as f: f.write("x")
note("backends")
SET = {"state": "not set up", "layouts": {}, "reason": "", "note": "", "line": "Not set up yet.", "action": "setup"}
PRO = {"standard": 3, "racing": 4, "source": "proposal", "free": [3, 4], "custom": {}, "line": "Standard goes on 3."}
class Plugin:
    busy = False
    async def status(self, full=False):
        note("polls")
        if os.path.exists(os.path.join(H, "command")):
            return {"ok": False, "mode": "unknown", "active_profile": None, "message": "Run this: sudo a ~/b && sudo c"}
        return {"ok": True, "mode": "normal", "active_profile": 1, "setup": SET, "proposal": PRO, "busy": self.busy, "message": ""}
    async def layouts(self): return {"ok": False, "message": "no picture here"}
    async def progress(self):
        return {"busy": self.busy, "progress": {"job": "setup", "step": 2, "total": 5, "text": "the stand-in writes"} if self.busy else None}
    def write(self):
        note("started")
        while not os.path.exists(os.path.join(H, "go")): time.sleep(0.05)
        note("written")
        if os.path.exists(os.path.join(H, "fail")): return {"ok": False, "message": "The stand-in failed. Try again."}
        return {"ok": True, "message": "The stand-in is done."}
    async def setup(self, choice=None):
        self.busy = True
        try: return await asyncio.get_running_loop().run_in_executor(None, self.write)
        finally: self.busy = False
`;

const started = [];
function start(home, args = [], wrap = []) {
  return run(home, [...wrap, path.join(APP, "AppRun"), "--ozone-platform=headless", "--mute-audio", ...args]);
}
function run(home, [cmd, ...rest], env = {}) {
  const p = spawn(cmd, rest, { cwd: "/", stdio: ["ignore", "ignore", fs.openSync(path.join(home, "stderr"), "a")], detached: true,
                               env: { HOME: home, PATH: process.env.PATH, LANG: "C.UTF-8", ...env } });
  started.push(p);
  return p;
}
const home = (name) => { const h = path.join(D, name); fs.mkdirSync(h); return h; };
const size = (h, name) => { try { return fs.statSync(path.join(h, name)).size; } catch { return 0; } };
const go = (h) => fs.writeFileSync(path.join(h, "go"), "");
const DEBUG = [`--remote-debugging-port=${PORT}`, `--inspect=${MAIN}`];
const targets = async (port) => {
  try { return (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).filter((t) => port === MAIN || t.type === "page"); } catch { return []; }
};
const pages = () => targets(PORT);
async function evaluator(port) {
  const t = (await until(async () => { const p = await targets(port); return p.length && p; }))?.[0];
  if (!t) throw new Error(`nothing to debug on port ${port}`);
  const ws = new WebSocket(t.webSocketDebuggerUrl), waiting = new Map();
  let n = 0;
  await new Promise((r) => { ws.onopen = r; });
  ws.onmessage = (m) => { const d = JSON.parse(m.data); waiting.get(d.id)?.(d.result?.result?.value); waiting.delete(d.id); };
  ws.onclose = () => { for (const r of waiting.values()) r(undefined); };
  const ev = (expression) => new Promise((r) => {
    if (ws.readyState !== WebSocket.OPEN) return r(undefined);
    waiting.set(++n, r);
    ws.send(JSON.stringify({ id: n, method: "Runtime.evaluate", params: { expression, returnByValue: true, awaitPromise: true } }));
  });
  ev.end = () => ws.close();
  return ev;
}
async function page() {
  const ev = await evaluator(PORT);
  // win.close() is what the title bar's button does; window.close() in the page would end the page itself
  const win = async (does) => {
    const main = await evaluator(MAIN);
    await main(`process.mainModule.require("electron").BrowserWindow.getAllWindows()[0].${does}()`);
    main.end();                            // the program does not end while its debugger is connected
    await sleep(300);
  };
  return { ev, text: async () => (await ev("document.body.innerText")) ?? "", hidden: () => ev("document.hidden"),
           shown: async () => (await ev("document.hidden")) === false, close: () => win("close"), minimize: () => win("minimize") };
}
async function writing(h) {              // the program with a write that runs
  const p = start(h, DEBUG), w = await page();
  await until(() => w.ev("(()=>{const b=[...document.querySelectorAll('button')].find(b=>b.textContent.startsWith('Set up'));b?.click();return !!b})()"));
  check(await until(() => size(h, "started")), "a write runs");
  return { p, w };
}
const ended = (p) => until(() => p.exitCode !== null || p.signalCode !== null);

const checks = {
  /** A fresh profile asks the network for nothing: neither Chromium's own log nor the system calls show an address. */
  async net() {
    const h = home("net"), log = path.join(h, "net.json"), calls = path.join(h, "calls");
    const p = start(h, [`--log-net-log=${log}`, "--net-log-capture-mode=Everything"],
      ["strace", "-f", "-qq", "-e", "trace=connect,sendto,sendmsg,sendmmsg", "-o", calls]);
    check(await until(() => size(h, "polls"), 60000), "the page runs");
    await sleep(25000);
    const electron = spawnSync("pgrep", ["-P", p.pid]).stdout.toString().trim();
    process.kill(Number(electron), "SIGTERM");
    await ended(p);
    const urls = [...new Set(fs.readFileSync(log, "utf8").match(/\b(?:https?|wss?):\/\/[^"\\ ]+/g) ?? [])];
    check(size(h, "net.json") > 1000 && urls.length === 0, `no address in the net log: ${urls.join(" ") || "none"}`);
    const inet = fs.readFileSync(calls, "utf8").split("\n").filter((l) => /AF_INET/.test(l));
    check(size(h, "calls") > 0 && inet.length === 0, `no internet socket used: ${inet.slice(0, 3).join(" | ") || "none"}`);
  },
  /** Closed during a write and started again: the same backend and page, with the job's progress and then its result. */
  async write() {
    const h = home("write"), { p, w } = await writing(h);
    await w.close();
    check(await until(w.hidden), "closed during the write: the window is hidden");
    const second = start(h);
    check((await ended(second)) && second.exitCode === 0, "the second start ends");
    check(await until(w.shown), "and the window is shown again");
    check(await until(async () => /Step 2 of 5/.test(await w.text())), "with the running job's progress");
    check(size(h, "backends") === 1 && (await pages()).length === 1, "one backend, one window");
    go(h);
    check(await until(async () => /The stand-in is done/.test(await w.text())), "the job's result is shown");
    await sleep(1000);
    check(p.exitCode === null && (await w.shown()), "the window stays");
    await w.close();
    check((await ended(p)) && p.exitCode === 0, "closing it then ends the program");
    // closed, and the job fails: the window comes back by itself and says so
    const f = home("write1"), c = await writing(f);
    fs.writeFileSync(path.join(f, "fail"), "");
    await c.w.close();
    check(await until(c.w.hidden), "closed during a write that fails: hidden first");
    go(f);
    check(await until(c.w.shown), "then the window comes back");
    check(await until(async () => /The stand-in failed\. Press "Set up the gamepad profiles" again/.test(await c.w.text())),
      "with what failed and what to press");
    await sleep(1000);
    check(c.p.exitCode === null && (await c.w.shown()), "and stays");
    await c.w.close();
    check((await ended(c.p)) && c.p.exitCode === 0, "closing it then ends the program");
    // closed and not opened again: it ends by itself, after the write
    const g = home("write2"), b = await writing(g);
    await b.w.close();
    await sleep(1500);
    check(b.p.exitCode === null && !size(g, "written"), "closed again during a write: the program waits for it");
    go(g);
    check((await ended(b.p)) && size(g, "written") === 1, "and ends when it is done");
  },
  /** A logout or a closed terminal: the signal reaches every process of the program. */
  async signal() {
    for (const s of ["SIGTERM", "SIGHUP"]) {
      const h = home(s), { p } = await writing(h);
      process.kill(-p.pid, s);
      await sleep(1500);
      check(!size(h, "written"), `${s}: the write is still running`);
      go(h);
      check(await until(() => size(h, "written")), `${s}: the write finished`);
      check(await ended(p), `${s}: the program ended`);
    }
  },
  /** Asked to end (the program alone, not its backend) during a write that then fails: it ends, no window comes back. */
  async quit() {
    const h = home("quit"), { p } = await writing(h);
    fs.writeFileSync(path.join(h, "fail"), "");
    process.kill(p.pid, "SIGTERM");
    await sleep(1500);
    check(p.exitCode === null && !size(h, "written"), "asked to end: it waits for the write");
    go(h);
    check(await ended(p), "and ends when that failed");
  },
  /** The Copy button beside a terminal command: the command is on the clipboard (this headless platform's own). */
  async copy() {
    const h = home("copy");
    fs.writeFileSync(path.join(h, "command"), "");
    const p = start(h, DEBUG), w = await page();
    await until(() => w.ev("(()=>{const b=[...document.querySelectorAll('button')].find(b=>b.textContent==='Copy');b?.click();return !!b})()"));
    check(await until(async () => /Copied/.test(await w.text()), 5000), "pressed: it says so");
    const main = await evaluator(MAIN);
    const got = await main('process.mainModule.require("electron").clipboard.readText()');
    main.end();
    check(got === "sudo a ~/b && sudo c", `the clipboard holds the command: ${got}`);
    await w.close();
    check(await ended(p), "the program ended");
  },
  /** Nobody sees the window: the keyboard is left alone. */
  async hidden() {
    const h = home("hidden"), runtime = path.join(h, "run"), script = path.join(h, "start.sh");
    fs.mkdirSync(runtime, { mode: 0o700 });
    fs.writeFileSync(script, `#!/bin/sh\nexec "${path.join(APP, "AppRun")}" --mute-audio ${DEBUG.join(" ")}\n`, { mode: 0o755 });
    const p = run(h, ["dbus-run-session", "--", "kwin_wayland", "--virtual", "--width", "1280", "--height", "800",
      "--socket", "wl-clipper-test", "--exit-with-session", script], { XDG_RUNTIME_DIR: runtime, XDG_SESSION_TYPE: "wayland" });
    const w = await page();
    check(await until(() => size(h, "polls") > 2), "a shown window reads the status again and again");
    await w.minimize();
    check(await until(w.hidden, 3000), "minimized: the page is hidden");
    await sleep(500);
    const before = size(h, "polls");
    await sleep(5000);
    check(size(h, "polls") === before, "and reads nothing");
    await w.close();
    check(await ended(p), "the program ended");
  },
};

const clean = () => {
  for (const p of started) try { process.kill(-p.pid, "SIGKILL"); } catch { /* ended */ }
  spawnSync("sleep", ["0.3"]);
  fs.rmSync(D, { recursive: true, force: true });
};
for (const s of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(s, () => { clean(); process.exit(1); });    // cut off: leave nothing
try {
  fs.cpSync(path.join(HERE, "..", "out", "AppDir"), APP, { recursive: true, verbatimSymlinks: true });
  fs.writeFileSync(path.join(APP, "resources", "app", "decky", "main.py"), BACKEND);
  for (const name of process.argv.length > 2 ? process.argv.slice(2) : Object.keys(checks)) {
    console.log(`== ${name}`);
    await checks[name]();
  }
} catch (e) {
  check(false, String(e.stack));
} finally {
  if (process.env.KEEP) spawnSync("sh", ["-c", `cat ${D}/*/stderr > ${process.env.KEEP}/last`]);
  clean();
}
console.log(failed ? `window: FAIL ${failed} check(s)` : "window: OK");
process.exit(failed ? 1 : 0);
