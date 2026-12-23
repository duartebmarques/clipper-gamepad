// Pure view logic of the panel (no React, no Steam): unit-tested by tests/model.test.ts.
// The panel, top to bottom: the status line with one small "Change" beside it (and, when the status does not say it,
// where the layouts go); the keyboard picture of both layouts with a short legend; one button, quiet once everything is
// set up; "Use Corsair Web Hub" while gamepad mode is on; the progress of a running job; one message line; "Put the
// keyboard back as it was". What to do next always stands in the status line and names its button by its label.
// Everything else happens inside the backend's setup and reset.

export type Mode = "normal" | "gamepad" | "unknown" | "absent";

/** What brings the keyboard on (gamepad.next_action): nothing; the main button (four reasons); "Put the keyboard back as
 *  it was"; Change; a replug. */
export type Action = "none" | "setup" | "finish setup" | "mode on" | "repair" | "finish reset" | "choose" | "replug";

/** main.py setup_of: whether the keyboard is as one press of the button leaves it. */
export interface Setup {
  state: "set up" | "not set up" | "needs the button again";
  layouts?: Record<string, string>;   // {"3": "standard", "4": "racing"}: the layouts on the keyboard now
  reason: string;          // one plain sentence when the button is needed again, else ""
  note?: string;           // profiles left as they are for good (no button helps), else ""
  line: string;            // main.py setup_line: the one status sentence ("the button" in it: see statusLine)
  action: Action;
}

/** main.py proposal_of: where one press puts the layouts. */
export interface Proposal {
  standard: number | null;
  racing: number | null;
  standard_key?: string | null;
  racing_key?: string | null;
  source: "proposal" | "choice";
  free: number[];                     // profiles 2..5 without the user's own key settings
  free_count?: number;
  custom: Record<string, string>;     // {"2": "key assignments, keys switched off"}
  stale?: string | null;              // why a recorded choice is not used now (line already says it)
  line: string;
}

/** The running setup's or reset's step (main.py Plugin.progress). total may grow once, after the reads. */
export interface Progress {
  job: "setup" | "reset";
  step: number;
  total: number;
  text: string;
}

export interface Status {
  ok: boolean;
  busy?: boolean;          // the plugin is running a job (this panel's or another one's)
  progress?: Progress | null;   // with busy: the job's step
  other?: boolean;         // another program has the keyboard open: not read (message says which)
  reachable?: boolean;     // a session with the keyboard was opened by this read
  mode: Mode;
  active_profile: number | null;
  value?: number | null;   // property 0x011a: 0 off, 9 on, 1 on as an earlier version set it (setup.line says so)
  interrupted?: unknown[]; // changes to the keyboard that were cut off (setup.line says what to press)
  setup?: Setup | null;    // null until the profiles were read once
  proposal?: Proposal | null;
  physical?: Physical | null;   // main.py physical_of (property 0x0041), from a full read; null until one
  message: string;
}

/** The keyboard's physical layout as main.py reads it; the picture draws ISO or ANSI. */
export type Physical = "ansi" | "iso" | "unknown";

/** main.py setup_sync / reset_sync, or guarded()'s failure sentence. */
export interface Result {
  ok: boolean;
  busy?: boolean;
  interrupted?: boolean;
  layouts?: Record<string, string>;
  left?: number[];
  job?: Job;               // set by asResult: the press it answers
  message: string;
}

/** main.py layouts_sync: the two shipped layouts, from the files setup writes. */
export interface Layout {
  name: string;
  title: string;
  keys: Record<string, string>;
  analog: string[];
}
export interface Layouts { ok: boolean; layouts?: Layout[]; message: string }

/** The Change dialog's pick: sent with the press; racing null = no Racing. */
export interface Choice { standard: number; racing: number | null }

export type Job = "setup" | "reset" | "webhub";

export const PROFILES = [1, 2, 3, 4, 5];
export const PROFILE_KEYS = ["Q", "W", "E", "R", "T"];
export const POLL_MS = 2000;
export const PROGRESS_MS = 500;

export const READING = "Reading the keyboard…";
export const ABSENT = "Keyboard not found. Plug it in.";
export const UNREADABLE = "Could not read the keyboard.";
export const WORKING = "Working…";
export const SETUP_LABEL = "Set up the gamepad profiles";
export const CHOOSE_LABEL = "Choose where the layouts go";
export const SETTING_UP = "Setting up…";
export const CHANGE_LABEL = "Change";
export const WEB_HUB_LABEL = "Use Corsair Web Hub";
export const SWITCHING_OFF = "Switching gamepad mode off…";
export const NO_RACING = "Racing has no free profile: press Change to pick one.";   // as main.py proposal_of ends
export const RESET_LABEL = "Put the keyboard back as it was";
export const RESET_CONFIRM = {
  title: "Put the keyboard back as it was?",
  body: "Every profile goes back to how it was before this plugin changed it, keeping changes made to it since " +
    "in other software, and Gamepad mode turns off, so the keyboard types normally again.",
  ok: "Put it back",
};
export const DIALOG = {
  title: "Where the layouts go",
  standard: "Standard",
  racing: "Racing",
  none: "none",
  ok: "Use these",
  kept: "A profile with your own key settings is saved first and comes back with \"Put the keyboard back as it was\".",
  same: "Standard and Racing cannot share a profile.",
};
/** The top line while a job runs. */
export const RUNNING: Record<Job, string> = {
  setup: "Setting up.", reset: "Putting the keyboard back.", webhub: "Switching gamepad mode off.",
};
export const NOT_UNPLUG = "The keyboard may reconnect; do not unplug it.";
export const STARTING = "Starting";
export const NO_PICTURE = "The layout picture could not be read.";
export const HALF_CAPTION = { left: "Left half of the keyboard", right: "Right half" };
export const LEGEND = ["Blue = analog: reacts to how far you press",
                       "L left stick · R right stick · D d-pad",
                       "Quick = Steam's Quick Access menu (the ... button)",
                       "Other keys do nothing on these two profiles"];

export function fnKey(p: number): string {
  return `Fn+${PROFILE_KEYS[p - 1] ?? "?"}`;
}

/** The job that runs, also one this panel did not start (null: none, or its kind is not known). */
function runningJob(s: Status | undefined, job: Job | null): Job | null {
  return job ?? (s?.busy ? s.progress?.job ?? null : null);
}

/** The backend's "press the button" with the label the main button carries. */
export function nameButton(text: string, label = SETUP_LABEL): string {
  return text.replace(/\b(press) the button\b/gi, `$1 "${label}"`);
}

/** Web Hub was just asked for and gamepad mode is still off: its next step is the thing to read (else null). It is long:
 *  the panel gives it the full width, above Change. */
export function webHubNext(s: Status | undefined, last: Result | null): string | null {
  return last?.job === "webhub" && last.ok && s?.ok && s.mode !== "gamepad" && s.setup?.action === "mode on"
    ? last.message : null;
}

/** The one status line: what is so, then the one thing to do, with its button named by its label (setup.action). Unknown
 *  is said as such, never guessed. While a job runs it says only that. */
export function statusLine(s: Status | undefined, job: Job | null = null, choice: Choice | null = null,
                           last: Result | null = null): string {
  if (job || s?.busy) {
    const j = runningJob(s, job);
    return `${j ? RUNNING[j] : WORKING} ${NOT_UNPLUG}`;
  }
  if (!s) return READING;
  if (s.mode === "absent") return s.message || ABSENT;
  if (!s.ok) return s.message || UNREADABLE;
  const u = s.setup;
  if (!u) return READING;
  const next = webHubNext(s, last);
  if (next) return `${u.reason} ${next}`;
  const press = `Press "${buttonLabel(s, choice, null)}"`;
  const act = {
    "finish setup": `${press} to finish it.`,
    "mode on": `${press} to ${s.mode === "gamepad" ? "fix it" : "switch it on"}.`,
    "repair": `${press} to fix it.`,
    "replug": "Unplug and replug the keyboard.",       // the panel reads it again by itself (needsFull)
  }[u.action as string];
  return act ? [u.reason, act, u.note].filter(Boolean).join(" ") : u.line;   // the others name their button themselves
}

/** Whether the next status read must read the profiles too: until the last one read the keyboard well (unplugged, held by
 *  Web Hub, or a profile that gave no answer: what was known before is outdated once that is over). */
export function needsFull(last: Status | undefined): boolean {
  return !last?.ok || last.setup?.action === "replug";
}

/** The sentence under the status line, or "": the user's pick from the Change dialog (not yet sent); once set up only
 *  what the status line does not say (it names the profiles); where the layouts are when the button is needed again;
 *  else the backend's proposal sentence (which says "as you chose" for a pick it keeps, and why an earlier pick is
 *  not used). Nothing while the keyboard is put back, or while finishing that is what to press for. */
export function destinationLine(s: Status | undefined, choice: Choice | null, job: Job | null = null): string {
  if (runningJob(s, job) === "reset") return "";
  if (choice) {
    const std = `Standard goes on profile ${choice.standard} (${fnKey(choice.standard)})`;
    return choice.racing === null ? `${std}; no Racing, as you chose.`
      : `${std}, Racing on ${choice.racing} (${fnKey(choice.racing)}), as you chose.`;
  }
  const pr = s?.proposal;
  if (s?.setup?.action === "finish reset") return "";
  if (s?.setup?.state === "set up") return pr && pr.racing === null && pr.source !== "choice" ? NO_RACING : "";
  return placedLine(s) ?? pr?.line ?? "";
}

/** The keyboard carries the layouts exactly where one press puts them (e.g. gamepad mode is off): where they are;
 *  null otherwise, and after an interrupted change (the proposal says what one press does). */
function placedLine(s: Status | undefined): string | null {
  const u = s?.setup, pr = s?.proposal;
  if (!u?.layouts || !pr || s?.interrupted?.length || (pr.racing === null && pr.source !== "choice")) return null;
  const at = (n: string) => Number(Object.keys(u.layouts!).find((p) => u.layouts![p] === n) ?? 0) || null;
  const std = at("standard"), rac = at("racing");
  if (!std || std !== pr.standard || rac !== pr.racing) return null;
  return rac ? `Standard is on profile ${std}, Racing on ${rac}.` : `Standard is on profile ${std}; no Racing.`;
}

/** The keyboard can be talked to, or this panel's job runs (the keyboard reconnects during it). */
export function showControls(s: Status | undefined, job: Job | null): boolean {
  return job !== null || (!!s && s.ok && s.mode !== "absent");
}

/** Change and the sentence under the status line: in every state the keyboard can be set up from, also after the setup (the
 *  owner: "option to manually change if user doesn't like the idea"): Change, then the button, moves the layouts. Also
 *  while a job runs (Change is disabled then), so that the picture below does not jump. */
export function showDestination(s: Status | undefined, job: Job | null): boolean {
  return showControls(s, job) && !!s?.proposal && !!s?.setup;
}

/** No free profile and no pick yet: the button opens the Change dialog instead of running. */
export function needsChoice(s: Status | undefined, choice: Choice | null): boolean {
  return !choice && !!s?.proposal && s.proposal.standard === null;
}

/** A press runs only when the keyboard is ready and no job runs (one job at a time; the backend refuses too). */
export function canPress(s: Status | undefined, job: Job | null): boolean {
  return job === null && !!s && s.ok && s.mode !== "absent" && !s.busy;
}

/** The way back is offered once there is something to put back (not on a keyboard never set up). */
export function showReset(s: Status | undefined, job: Job | null): boolean {
  if (job === "reset") return true;
  return showControls(s, job) && !!s?.setup && s.setup.state !== "not set up";
}

export function buttonLabel(s: Status | undefined, choice: Choice | null, job: Job | null): string {
  if (job === "setup") return SETTING_UP;
  return needsChoice(s, choice) ? CHOOSE_LABEL : SETUP_LABEL;
}

/** Nothing is left for the main button to do: it stays pressable, but does not look like a step still missing. */
export function mainQuiet(s: Status | undefined, choice: Choice | null, job: Job | null): boolean {
  return s?.setup?.action === "none" && !choice && job !== "setup";
}

/** "Use Corsair Web Hub" (gamepad mode off, the state in which Web Hub finds the keyboard): only while there is a
 *  gamepad mode to switch off and one press of the main button brings it back. */
export function showWebHub(s: Status | undefined, job: Job | null): boolean {
  return job === "webhub" || (showControls(s, job) && s?.mode === "gamepad" && s.setup?.state === "set up");
}

export function webHubLabel(job: Job | null): string {
  return job === "webhub" ? SWITCHING_OFF : WEB_HUB_LABEL;
}

export function resetLabel(job: Job | null): string {
  return job === "reset" ? WORKING : RESET_LABEL;
}

/** The progress display while a job runs: "Step k of n", the step's text, the bar's filled part (steps done). */
export function progressView(p: Progress | null | undefined): { head: string; text: string; done: number } {
  if (!p || !(p.total > 0)) return { head: STARTING, text: "", done: 0 };
  const k = Math.min(Math.max(p.step, 1), p.total);
  return { head: `Step ${k} of ${p.total}`, text: p.text, done: (k - 1) / p.total };
}

/** The progress to show: this panel's setup or reset, or a job the plugin already runs (the panel was reopened during
 *  it). Web Hub's one step has none. */
export function showProgress(s: Status | undefined, job: Job | null): boolean {
  return job === null ? !!s?.busy : job !== "webhub";
}

/** A progress() reply says the plugin's job has ended while this panel runs none (the panel was reopened during
 *  it, or its own call was lost): the status must be read again. busy decides; the step text is display only. */
export function jobEnded(reply: { busy: boolean } | null | undefined, job: Job | null): boolean {
  return job === null && !!reply && reply.busy === false;
}

/** The Change dialog's pick after a job: a setup or reset that ended well has used or dropped it (the backend keeps a
 *  pick it set up); anything else leaves it for the next press. */
export function choiceAfter(job: Job, ok: boolean, choice: Choice | null): Choice | null {
  return ok && job !== "webhub" ? null : choice;
}

/** The one message line: the last result, unless a job runs (the status line says so) or it is Web Hub's next step, which
 *  the status line shows, or which is over once gamepad mode is on. warn: it failed (icon and amber). */
export function messageLine(s: Status | undefined, job: Job | null, last: Result | null): { text: string; warn: boolean } | null {
  if (job || s?.busy || !last) return null;
  if (last.job === "webhub" && last.ok && (webHubNext(s, last) || s?.mode === "gamepad")) return null;
  return { text: last.message, warn: !last.ok };
}

/** A press's reply, its button named by its label; a missing or malformed one becomes a readable Result. */
export function asResult(r: unknown, job: Job): Result {
  if (r && typeof r === "object" && "ok" in r && "message" in r) {
    return { ...(r as Result), job, message: nameButton(String(r.message)) };
  }
  const label = { setup: SETUP_LABEL, reset: RESET_LABEL, webhub: WEB_HUB_LABEL }[job];
  return { ok: false, job, message: `No reply from the plugin. Close and reopen this menu, then press "${label}" again.` };
}

// --- The Change dialog ------------------------------------------------------------------------------------------
export const NONE = 0;     // the Racing list's "none" (Steam's Dropdown finds the shown option by data)

export interface Option { data: number; label: string }

export function profileOptions(pr: Proposal | null | undefined, racing: boolean): Option[] {
  const opts = PROFILES.map((n) => ({ data: n, label: `${n} - ${optionWord(pr?.custom?.[String(n)])}` }));
  return racing ? [...opts, { data: NONE, label: DIALOG.none }] : opts;
}

/** A profile's word in the dialog, from the backend's custom words (gamepad.CUSTOM): a profile the setup leaves as it
 *  is says so (choosing it is refused with a sentence that says why); one the backend could not read says that. */
export function optionWord(custom: string | undefined): string {
  if (!custom) return "free";
  if (custom.includes("changed outside this tool since")) return "left as it is: changed outside this tool since";
  if (custom.includes("no copy from before")) return "left as it is: no copy from before";
  if (custom.includes("could not be read")) return "could not be read";
  return "your own key settings, kept in a backup";
}

/** What the dialog shows first: the pick not yet sent, else the proposal, else 3 and 4 (no free profile). */
export function dialogStart(pr: Proposal | null | undefined, choice: Choice | null): { standard: number; racing: number } {
  if (choice) return { standard: choice.standard, racing: choice.racing ?? NONE };
  if (pr?.standard == null) return { standard: 3, racing: 4 };
  return { standard: pr.standard, racing: pr.racing ?? NONE };
}

/** null: the pick can be used; else the one sentence the dialog shows instead of its note. */
export function choiceProblem(standard: number, racing: number): string | null {
  return standard === racing ? DIALOG.same : null;
}

export function toChoice(standard: number, racing: number): Choice {
  return { standard, racing: racing === NONE ? null : racing };
}

/** The option a dropdown reports. Steam's Dropdown calls onChange(option, dropdown, event) with the option object
 *  of rgOptions, never a DOM event; anything else is ignored rather than guessed (returns null). */
export function pickedData(o: unknown): number | null {
  if (o && typeof o === "object" && "data" in o && typeof (o as { data: unknown }).data === "number") {
    return (o as { data: number }).data;
  }
  return null;
}

/** The argument list of the setup call: none (the proposal), or the user's pick. */
export function setupArgs(choice: Choice | null): [] | [Choice] {
  return choice ? [choice] : [];
}

// --- The keyboard picture ---------------------------------------------------------------------------------------
export const UNIT = 18;          // px per key unit across, in the picture's own coordinates (scaled to the panel's width)
export const ROW_H = 18;         // px per row
export const BOARD_UNITS = 15;   // key units across the whole keyboard
export const HALF_UNITS = 8;     // key units across each of the two stacked halves of the picture
export const MIN_VISIBLE = 0.75; // units of a key that must lie inside a half for it to be drawn there
export const ROWS = 5;

export type Role = "lstick" | "rstick" | "trigger" | "face" | "bumper" | "dpad" | "system";

const CONTROL: Record<string, [string, Role]> = {
  ls_up: ["↑", "lstick"], ls_down: ["↓", "lstick"], ls_left: ["←", "lstick"], ls_right: ["→", "lstick"],
  rs_up: ["↑", "rstick"], rs_down: ["↓", "rstick"], rs_left: ["←", "rstick"], rs_right: ["→", "rstick"],
  dpad_up: ["↑", "dpad"], dpad_down: ["↓", "dpad"], dpad_left: ["←", "dpad"], dpad_right: ["→", "dpad"],
  lt: ["LT", "trigger"], rt: ["RT", "trigger"],
  a: ["A", "face"], b: ["B", "face"], x: ["X", "face"], y: ["Y", "face"],
  lb: ["LB", "bumper"], rb: ["RB", "bumper"], ls_click: ["L3", "bumper"], rs_click: ["R3", "bumper"],
  back: ["Select", "system"], start: ["Start", "system"], guide: ["Steam", "system"],
  "keys:lctrl+2": ["Quick", "system"],     // Ctrl+2: Steam's Quick Access in Gaming Mode
};

/** A control's label (at most 2 characters, or a word: Select, Start, Steam, Quick) and role; another keyboard key ("key:a") or an unknown control: "?". */
export function controlFace(control: string | undefined): { label: string; role: Role } | null {
  if (!control) return null;
  const c = CONTROL[control];
  return c ? { label: c[0], role: c[1] } : { label: "?", role: "system" };
}

type Row = [string, number][];   // [key name, width in units]; names not in the tool's KEYS (fn, iso_*) are never bound
const ones = (ks: string) => ks.split(" ").map((k): [string, number] => [k, 1]);
const ROW0: Row = [["esc", 1], ...ones("1 2 3 4 5 6 7 8 9 0 minus equal"), ["backspace", 2]];
// Fn's place in the bottom row is not known from this keyboard (design D6); drawn left of right Alt.
const ROW4: Row = [["lctrl", 1.25], ["lwin", 1.25], ["lalt", 1.25], ["space", 6.25], ["fn", 1.25], ["ralt", 1.25],
  ["menu", 1.25], ["rctrl", 1.25]];
export const BOARD: Record<"ansi" | "iso", Row[]> = {
  ansi: [ROW0,
    [["tab", 1.5], ...ones("q w e r t y u i o p lbracket rbracket"), ["backslash", 1.5]],
    [["capslock", 1.75], ...ones("a s d f g h j k l semicolon apostrophe"), ["enter", 2.25]],
    [["lshift", 2.25], ...ones("z x c v b n m comma period slash"), ["rshift", 2.75]],
    ROW4],
  iso: [ROW0,
    [["tab", 1.5], ...ones("q w e r t y u i o p lbracket rbracket"), ["enter", 1.5]],
    [["capslock", 1.75], ...ones("a s d f g h j k l semicolon apostrophe iso_hash"), ["enter", 1.25]],
    [["lshift", 1.25], ["iso_backslash", 1], ...ones("z x c v b n m comma period slash"), ["rshift", 2.75]],
    ROW4],
};

// What is printed on the keys, where that is not the key's own letter or digit.
const KEY_NAME: Record<string, string> = {
  esc: "Esc", tab: "Tab", capslock: "Caps", lshift: "Shift", rshift: "Shift", lctrl: "Ctrl", rctrl: "Ctrl",
  lalt: "Alt", ralt: "Alt", lwin: "Win", menu: "Menu", fn: "Fn", space: "Space", enter: "Enter", backspace: "Bksp",
  minus: "-", equal: "=", lbracket: "[", rbracket: "]", backslash: "\\", semicolon: ";", apostrophe: "'",
  comma: ",", period: ".", slash: "/", iso_hash: "#", iso_backslash: "\\",
};
const isCharKey = (key: string) => /^[a-z0-9]$/.test(key);
/** The name on the key itself: W, Tab, Shift, ; ... (an unknown key: its name in the layout file). */
export function keyName(key: string): string {
  return isCharKey(key) ? key.toUpperCase() : KEY_NAME[key] ?? key;
}
/** The key's name in a sentence: a key that exists twice says which one ("left Shift"). */
export function keyNameInText(key: string): string {
  const side = /^([lr])(shift|ctrl|alt)$/.exec(key)?.[1];
  return (side ? (side === "l" ? "left " : "right ") : "") + keyName(key);
}
/** The small text in a key's corner: its name when it is bound; an unbound letter or digit helps to find the others,
 *  and Fn is what the texts say to press (both drawn dimly); any other unbound key stays empty. */
export function cornerText(c: KeyCap): string {
  return c.top || isCharKey(c.name) || c.name === "fn" ? keyName(c.name) : "";
}

export interface KeyCap {
  name: string;
  x: number; y: number; w: number;       // in units
  part?: "upper" | "lower";              // ISO Enter: one key over two rows (drawn once, from its upper part)
  top: { label: string; role: Role } | null;      // the control of the layout drawn
  analog: boolean;
}

/** Every key of the board with what it does in one layout; drawn from the backend's layout data only. */
export function keyCaps(layout: Layout | undefined, board: "ansi" | "iso" = "ansi"): KeyCap[] {
  const caps: KeyCap[] = [];
  BOARD[board].forEach((row, y) => {
    let x = 0;
    for (const [name, w] of row) {
      caps.push({
        name, x, y, w,
        ...(board === "iso" && name === "enter" ? { part: y === 1 ? "upper" as const : "lower" as const } : {}),
        top: controlFace(layout?.keys[name]),
        analog: !!layout?.analog.includes(name),
      });
      x += w;
    }
  });
  return caps;
}

/** The keys of one half of the picture, x counted from the half's own left edge. A key across the cut is drawn with
 *  its part inside the half, when that is wide enough to read (MIN_VISIBLE); a smaller part is left out: the halves
 *  overlap by one unit, so the other half shows that key. */
export function halfCaps(caps: KeyCap[], half: "left" | "right"): KeyCap[] {
  const from = half === "left" ? 0 : BOARD_UNITS - HALF_UNITS, to = from + HALF_UNITS;
  return caps.flatMap((c) => {
    const x = Math.max(c.x, from), w = Math.min(c.x + c.w, to) - x;
    return w >= Math.min(MIN_VISIBLE, c.w) ? [{ ...c, x: x - from, w }] : [];
  });
}

/** The board to draw: the keyboard's own when known; the last one known while it is not (unplugged, not read yet);
 *  ANSI when none was ever read (the bound keys sit in the same places on both). */
export function boardOf(physical: Physical | null | undefined, lastKnown: "ansi" | "iso" | null): "ansi" | "iso" {
  if (physical === "ansi" || physical === "iso") return physical;
  return lastKnown ?? "ansi";
}

/** Keys a layout binds that the picture has no place for (they would be invisible): should stay empty. */
export function unplaced(layouts: Layout[], board: "ansi" | "iso" = "ansi"): string[] {
  const placed = new Set(BOARD[board].flat().map(([n]) => n));
  return [...new Set(layouts.flatMap((l) => Object.keys(l.keys)))].filter((k) => !placed.has(k)).sort();
}

// One layout in the picture, two colours: the user found the two layouts mixed on one keyboard in seven colours
// confusing (2026-12-21). White text is at least 4.5:1 on both, both at least 3:1 on the panel (model.test.ts).
export const KEY_ANALOG = "#1a73cf", KEY_BUTTON = "#626d7c";
export function keyFill(c: KeyCap): string {
  return c.analog ? KEY_ANALOG : KEY_BUTTON;
}
const OWNER: Partial<Record<Role, string>> = { lstick: "L", rstick: "R", dpad: "D" };
/** The text for a control: stick and d-pad directions carry their owner's letter (L, R, D). */
export function faceText(f: { label: string; role: Role }): string {
  return (OWNER[f.role] ?? "") + f.label;
}
export const WORD_SIZE = 6;      // Select, Start, Steam, Quick: the largest at which Start keeps a margin on Esc, one unit wide
/** Font size of a key's control, in the picture's coordinates: a word WORD_SIZE; else 9, or less where the key is too narrow to leave
 *  a margin of 1.5 on both sides (0.78 em: a wide bold capital; a drawn arrow takes as much). */
export function faceSize(f: { label: string; role: Role }, width: number): number {
  if (f.label.length > 2) return WORD_SIZE;
  return Math.min(9, (width - 3) / (0.78 * faceText(f).length));
}

/** The second layout in one short sentence (one line of the panel for the shipped two): what it does differently from the first; "" without a second layout. */
export function differenceLine(layouts: Layout[]): string {
  const [a, b] = layouts;
  if (!a || !b) return "";
  const names = [...new Set([...Object.keys(a.keys), ...Object.keys(b.keys)])].filter((k) => a.keys[k] !== b.keys[k]);
  if (!names.length) return `The same as ${a.title}.`;
  const parts = names.map((k) => {
    const f = controlFace(b.keys[k]);
    return `${keyNameInText(k)} = ${f ? faceText(f) : "nothing"}`.replace(/ /g, "\u00a0");   // never broken over two lines
  });
  return `As ${a.title}, but ${parts.join(", ")}.`;
}
