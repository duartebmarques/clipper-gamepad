// The desktop window: one window with the Decky plugin's panel (index.html), and bridge.py, which runs the plugin's
// backend. A call of the page goes to bridge.py's stdin as one JSON line; the reply comes back on its stdout.
const { app, BrowserWindow, ipcMain, screen, session } = require("electron");
const { spawn } = require("node:child_process");
const path = require("node:path");
const readline = require("node:readline");

const NO_PYTHON = "Python 3 was not found. Install python3, then open Clipper Gamepad again.";
let win = null;
let backend = null;
let closing = false;            // the window was closed while a call ran: hidden, and gone when that ends well
let quitting = false;           // the program was asked to end (a signal, a logout), not only its window
const JOBS = ["setup", "reset"];

function startBackend() {
  const env = { ...process.env };
  delete env.LD_LIBRARY_PATH;             // the system's python3 needs the system's libraries, not a launcher's
  delete env.LD_PRELOAD;
  const child = spawn("python3", ["-I", "-B", path.join(__dirname, "bridge.py")],
    { env, stdio: ["pipe", "pipe", "inherit"] });
  const waiting = new Map();
  let nextId = 0, ended = false, missing = false;

  const done = (call, reply) => {         // a job that failed brings the closed window back: its text says what to do
    if (reply.error) call.reject(new Error(reply.error));
    else call.resolve(reply.result);
    if (closing && !quitting && JOBS.includes(call.method) && !reply.result?.ok) show();
    if (closing && !waiting.size) win.close();
  };
  const end = () => {                     // a call without a reply fails: the panel says so
    ended = true;
    const calls = [...waiting.values()];
    waiting.clear();
    for (const call of calls) done(call, { error: "bridge.py ended" });
    if (closing && !calls.length) win.close();
  };
  child.on("exit", end);
  child.on("error", (e) => { missing = e.code === "ENOENT"; end(); });
  child.stdin.on("error", () => {});      // it ended: "exit" tells
  readline.createInterface({ input: child.stdout }).on("line", (line) => {
    const reply = JSON.parse(line);
    const call = waiting.get(reply.id);
    waiting.delete(reply.id);
    if (call) done(call, reply);
  });

  return {
    call(method, args) {
      if (missing && method === "status") {
        return { ok: false, mode: "unknown", active_profile: null, message: NO_PYTHON };
      }
      if (ended) throw new Error("bridge.py ended");
      return new Promise((resolve, reject) => {
        waiting.set(++nextId, { method, resolve, reject });
        child.stdin.write(JSON.stringify({ id: nextId, method, args }) + "\n");
      });
    },
    busy: () => waiting.size > 0,
  };
}

/** The first size: 90 % of the height the desktop leaves free, and as wide as the panel with the whole keyboard then is
 *  (index.html: 1000 to 610, from 760 px on); on a display too narrow for that, as the narrow panel (340 to 540).
 *  Wayland tells neither the pointer nor the display a window will open on: there the smallest display counts. */
function firstSize() {
  const displays = process.env.XDG_SESSION_TYPE === "wayland" ? screen.getAllDisplays()
    : [screen.getDisplayNearestPoint(screen.getCursorScreenPoint())];
  const free = (side) => Math.floor(0.9 * Math.min(...displays.map((d) => d.workAreaSize[side])));
  const height = free("height"), wide = Math.min(free("width"), Math.round(height * 1000 / 610));
  const width = wide >= 760 ? wide : Math.min(free("width"), Math.round(height * 340 / 540));
  return { width, height, minWidth: Math.min(400, free("width")), minHeight: Math.min(300, height) };
}

function show() {
  closing = quitting = false;             // opened again meanwhile: a new use
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

/** This program uses no network. Electron would fetch a spell-check dictionary; no host name resolves in it at all, and
 *  the page loads files only. */
app.commandLine.appendSwitch("host-resolver-rules", "MAP * ~NOTFOUND");
function noNetwork() {
  session.defaultSession.setSpellCheckerLanguages([]);
  session.defaultSession.webRequest.onBeforeRequest((d, answer) => answer({ cancel: !d.url.startsWith("file:") }));
}

function open() {
  noNetwork();
  backend = startBackend();               // one for the program's life; it ends when the program does (its stdin closes)
  win = new BrowserWindow({
    ...firstSize(),
    backgroundColor: "#0e141b",
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true,
                      nodeIntegration: false, spellcheck: false },
  });
  win.removeMenu();
  win.webContents.on("will-navigate", (e) => e.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.on("close", (e) => {                // a write is never cut off, and its result is there when the window is reopened
    closing = backend.busy();
    if (!closing) return;
    e.preventDefault();
    win.hide();
  });
  win.loadFile(path.join(__dirname, "index.html"));
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) show();                      // else still starting
  });
  ipcMain.handle("call", (_event, method, args) => backend.call(method, args));
  app.on("before-quit", () => { quitting = true; });
  app.whenReady().then(open);
}
