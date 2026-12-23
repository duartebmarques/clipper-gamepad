// Panel view logic. Run: node --test decky/tests/model.test.ts (Node >= 23.6 strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  ABSENT, CHOOSE_LABEL, DIALOG, LEGEND, NONE, READING, RESET_LABEL, SETTING_UP, SETUP_LABEL,
  STARTING, SWITCHING_OFF, UNREADABLE, WEB_HUB_LABEL, WORKING, asResult, boardOf, buttonLabel, canPress, choiceAfter,
  choiceProblem, controlFace, cornerText, destinationLine, dialogStart, differenceLine, faceSize, faceText, halfCaps, jobEnded, keyCaps, keyFill, keyName,
  mainQuiet, messageLine, nameButton, needsChoice, needsFull, pickedData, profileOptions, progressView, resetLabel, setupArgs,
  showControls, showDestination, showProgress, showReset, showWebHub, statusLine, toChoice, unplaced, webHubLabel, webHubNext,
} from "../src/model.ts";
import type { Action, Layout, Proposal, Result, Status } from "../src/model.ts";

const prop34: Proposal = {
  standard: 3, racing: 4, source: "proposal", free: [3, 4, 5],
  custom: { "2": "key assignments, keys switched off" }, line: "Standard goes on profile 3 (Fn+E), Racing on 4 (Fn+R).",
};
const fresh: Status = {
  ok: true, busy: false, reachable: true, mode: "normal", active_profile: 1, message: "", proposal: prop34,
  setup: { state: "not set up", action: "setup", reason: "", line: "Not set up yet." },
};
const setUp: Status = { ...fresh, mode: "gamepad", value: 9,
  setup: { state: "set up", action: "none", reason: "", layouts: { "3": "standard", "4": "racing" },
           line: "Standard on profile 3 (Fn+E), Racing on 4 (Fn+R). The other profiles type. Switch profiles with Fn+Q to Fn+T." } };
const both = { "3": "standard", "4": "racing" };
// main.py setup_of's own answers (setup_line, gamepad.next_action): "the button" in its line is named here
const again = (action: Action, reason: string, act: string, s: Partial<Status> = {}, note = ""): Status =>
  ({ ...fresh, ...s, setup: { state: "needs the button again", action, reason, note, layouts: both,
                              line: `${reason} ${act}${note && ` ${note}`}` } });
const modeOff = again("mode on", "Gamepad mode is off.", "Press the button to switch it on.", { value: 0 });
const value1 = again("mode on", "Your other profiles do not type in gamepad mode yet.", "Press the button to fix it.",
  { mode: "gamepad", value: 1 });
const repair = again("repair", "Profiles 3 and 4 are missing part of their setup.", "Press the button to fix it.",
  { mode: "gamepad", value: 9 }, "Profile 1 stays as it is.");
const setupCut = again("finish setup", "A change to the keyboard was interrupted.", "Press the button to finish it.");
const RESET_CUT_LINE = "Putting the keyboard back was interrupted. Press \"Put the keyboard back as it was\" to finish it; " +
  "\"Set up the gamepad profiles\" sets them up again instead.";
const resetCut = again("finish reset", "Putting the keyboard back was interrupted.", RESET_CUT_LINE.slice(43));
const refused = again("choose", "Profile 3 cannot get Standard: its settings are damaged.", "Press Change to choose another profile.");
const replug = again("replug", "Profile 2 could not be read.", "Unplug and replug the keyboard, then press the button again.");
const HUB_NEXT = "Now open Corsair's Web Hub page in a Chromium-based browser. When you are done, close it and press " +
  "\"Set up the gamepad profiles\".";
const hubOk: Result = { ok: true, job: "webhub", message: HUB_NEXT };
const oneFree: Status = { ...fresh, proposal: { ...prop34, racing: null, free: [3],
  line: "Standard goes on profile 3 (Fn+E). Racing has no free profile: press Change to pick one." } };
const noneFree: Status = { ...fresh, proposal: { ...prop34, standard: null, racing: null, free: [],
  line: "Every profile from 2 to 5 carries your own key settings. Choose where the layouts go." } };
const absent: Status = { ok: false, mode: "absent", active_profile: null, message: "Keyboard not found. Plug it in." };
const other: Status = { ok: false, other: true, mode: "normal", active_profile: null,
  message: "Another program (brave) is using the keyboard; this panel leaves it alone until it is done." };

test("status line: one plain sentence per state", () => {
  assert.equal(statusLine(undefined), READING);
  assert.equal(statusLine(fresh), "Not set up yet.");
  assert.equal(statusLine(setUp), setUp.setup!.line);
  assert.equal(statusLine(absent), "Keyboard not found. Plug it in.");
  assert.equal(statusLine({ ...absent, message: "" }), ABSENT);
  assert.equal(statusLine(other), other.message);
  assert.equal(statusLine({ ...other, message: "" }), UNREADABLE);
  // reachable but the profiles not read yet: unknown, not "not set up" (CQ5)
  assert.equal(statusLine({ ...fresh, setup: null }), READING);
});

test("status line: names the button to press by its label, as setup.action says; never \"the button\"", () => {
  assert.equal(statusLine(modeOff), 'Gamepad mode is off. Press "Set up the gamepad profiles" to switch it on.');
  assert.equal(statusLine(value1),
    'Your other profiles do not type in gamepad mode yet. Press "Set up the gamepad profiles" to fix it.');
  assert.equal(statusLine(repair), "Profiles 3 and 4 are missing part of their setup. " +
    'Press "Set up the gamepad profiles" to fix it. Profile 1 stays as it is.');
  assert.equal(statusLine(setupCut), 'A change to the keyboard was interrupted. Press "Set up the gamepad profiles" to finish it.');
  assert.equal(statusLine(resetCut), RESET_CUT_LINE);
  assert.equal(showReset(resetCut, null), true);
  assert.equal(statusLine(refused), refused.setup!.line);                      // names Change
  assert.equal(statusLine(replug), "Profile 2 could not be read. Unplug and replug the keyboard.");   // no press
  for (const s of [fresh, setUp, modeOff, value1, repair, setupCut, resetCut, refused, replug]) {
    assert.doesNotMatch(statusLine(s), /the button/i, s.setup!.action);
  }
  // the label the main button carries now, also when no profile is free
  assert.equal(statusLine({ ...setupCut, proposal: noneFree.proposal }),
    'A change to the keyboard was interrupted. Press "Choose where the layouts go" to finish it.');
  // results of a run: the backend's "press the button again"
  assert.equal(nameButton("The setup stopped half-way; press the button again to finish it."),
    'The setup stopped half-way; press "Set up the gamepad profiles" again to finish it.');
  assert.equal(nameButton("Press the button again to finish the setup."),
    'Press "Set up the gamepad profiles" again to finish the setup.');
  assert.equal(asResult({ ok: false, message: "x; press the button again." }, "setup").message,
    'x; press "Set up the gamepad profiles" again.');
});

test("status line during a run: says the run is going and not to unplug, whatever the status was", () => {
  const keep = "The keyboard may reconnect; do not unplug it.";
  for (const s of [undefined, fresh, setUp, absent]) {                          // it reconnects during the run
    assert.equal(statusLine(s, "setup"), `Setting up. ${keep}`);
    assert.equal(statusLine(s, "reset"), `Putting the keyboard back. ${keep}`);
    assert.equal(statusLine(s, "webhub"), `Switching gamepad mode off. ${keep}`);
  }
  const busy = { ...fresh, busy: true, progress: { job: "reset" as const, step: 1, total: 3, text: "x" } };
  assert.equal(statusLine(busy), `Putting the keyboard back. ${keep}`);         // reopened during it
  assert.equal(statusLine({ ...fresh, busy: true }), `${WORKING} ${keep}`);
  assert.equal(messageLine(fresh, "setup", null), null);                        // said once, on top
  // during a reset nothing "goes on" a profile; during a setup the sentence stays
  assert.equal(destinationLine(resetCut, null, "reset"), "");
  assert.equal(destinationLine(busy, null), "");
  assert.equal(destinationLine(resetCut, null), "");
  assert.notEqual(destinationLine(resetCut, { standard: 5, racing: 3 }), "");
  assert.equal(destinationLine(fresh, null, "setup"), prop34.line);
});

test("after Use Corsair Web Hub the next step is on top, said once; gone when the mode is on again", () => {
  assert.equal(statusLine(modeOff, null, null, hubOk), `Gamepad mode is off. ${HUB_NEXT}`);
  assert.equal(webHubNext(modeOff, hubOk), HUB_NEXT);
  assert.equal(webHubNext(modeOff, null), null);
  assert.equal(webHubNext(modeOff, { ...hubOk, job: "setup" }), null);
  assert.equal(messageLine(modeOff, null, hubOk), null);
  assert.equal(statusLine(other, null, null, hubOk), other.message);            // Web Hub holds the keyboard: both
  assert.deepEqual(messageLine(other, null, hubOk), { text: HUB_NEXT, warn: false });
  assert.equal(statusLine(setUp, null, null, hubOk), setUp.setup!.line);        // switched on elsewhere: outdated
  assert.equal(messageLine(setUp, null, hubOk), null);
  assert.deepEqual(messageLine(setUp, null, { ok: false, job: "webhub", message: "It did not switch." }),
    { text: "It did not switch.", warn: true });
  assert.equal(statusLine(resetCut, null, null, hubOk), RESET_CUT_LINE);        // something else to press first
});

test("the main button is quiet only when everything is set up and no pick waits", () => {
  assert.equal(mainQuiet(setUp, null, null), true);
  assert.equal(mainQuiet(setUp, null, "webhub"), true);                         // does not change its look mid-run
  assert.equal(mainQuiet(setUp, null, "setup"), false);
  assert.equal(mainQuiet(setUp, { standard: 5, racing: 3 }, null), false);
  for (const s of [undefined, absent, fresh, modeOff, value1, repair, resetCut]) assert.equal(mainQuiet(s, null, null), false);
  assert.equal(canPress(setUp, null), true);
});

test("a status read is a full one until the keyboard was read well: after a replug the old finding must go", () => {
  assert.equal(needsFull(undefined), true);
  assert.equal(needsFull(absent), true);
  assert.equal(needsFull(other), true);                                         // Web Hub may have changed profiles
  assert.equal(needsFull(replug), true);
  assert.equal(needsFull(setUp), false);
  assert.equal(needsFull(modeOff), false);
});

test("where the layouts go: the proposal, else the pick not yet sent, in the backend's words", () => {
  assert.equal(destinationLine(fresh, null), prop34.line);
  assert.equal(destinationLine(fresh, { standard: 5, racing: 3 }),
    "Standard goes on profile 5 (Fn+T), Racing on 3 (Fn+E), as you chose.");
  assert.equal(destinationLine(fresh, { standard: 2, racing: null }), "Standard goes on profile 2 (Fn+W); no Racing, as you chose.");
  assert.equal(destinationLine(undefined, null), "");
  // set up: the status line has said where they are, so nothing more; a pick not yet sent says where they go
  assert.equal(destinationLine(setUp, null), "");
  assert.equal(destinationLine({ ...setUp, proposal: { ...prop34, standard: 5, racing: null, source: "choice" },
    setup: { ...setUp.setup!, layouts: { "5": "standard" } } }, null), "");
  assert.equal(destinationLine(setUp, { standard: 5, racing: 3 }),
    "Standard goes on profile 5 (Fn+T), Racing on 3 (Fn+E), as you chose.");
  // set up but Racing still without a free profile: only that (the status line has said where Standard is)
  const oneFreeSet = { ...oneFree, setup: { ...setUp.setup!, layouts: { "3": "standard" } } };
  assert.equal(destinationLine(oneFreeSet, null), "Racing has no free profile: press Change to pick one.");
  // the button is needed again and the layouts are where it puts them: they "are" there; else the proposal
  assert.equal(destinationLine(modeOff, null), "Standard is on profile 3, Racing on 4.");
  assert.equal(destinationLine(value1, null), "Standard is on profile 3, Racing on 4.");
  assert.equal(destinationLine({ ...modeOff, proposal: { ...prop34, racing: null, source: "choice" },
    setup: { ...modeOff.setup!, layouts: { "3": "standard" } } }, null), "Standard is on profile 3; no Racing.");
  assert.equal(destinationLine({ ...modeOff, setup: { ...modeOff.setup!, layouts: { "3": "standard" } } }, null), prop34.line);
  assert.equal(destinationLine({ ...modeOff, setup: { ...modeOff.setup!, layouts: { "5": "standard", "4": "racing" } } }, null),
    prop34.line);
  assert.equal(destinationLine({ ...modeOff, interrupted: [{}] }, null), prop34.line);    // half-written: not "is on"
  // shown in every state the keyboard can be set up from, also once set up (the owner's "option to manually change")
  assert.equal(showDestination(fresh, null), true);
  assert.equal(showDestination(setUp, null), true);
  assert.equal(showDestination(oneFreeSet, null), true);
  assert.equal(showDestination({ ...setUp, proposal: { ...prop34, racing: null, source: "choice" } }, null), true);
  assert.equal(showDestination(modeOff, null), true);
  assert.equal(showDestination(fresh, "setup"), true);      // stays (Change disabled): the picture does not jump
  assert.equal(showDestination({ ...fresh, busy: true }, null), true);
  assert.equal(showDestination({ ...fresh, proposal: null }, null), false);
  assert.equal(showDestination(absent, null), false);
});

test("the one button: set up with the proposal (no argument), or the pick; with no free profile it asks first", () => {
  assert.equal(buttonLabel(fresh, null, null), SETUP_LABEL);
  assert.equal(buttonLabel(setUp, null, null), SETUP_LABEL);
  assert.equal(buttonLabel(oneFree, null, null), SETUP_LABEL);
  assert.equal(buttonLabel(noneFree, null, null), CHOOSE_LABEL);
  assert.equal(needsChoice(noneFree, null), true);
  assert.equal(needsChoice(noneFree, { standard: 3, racing: 4 }), false);
  assert.equal(buttonLabel(noneFree, { standard: 3, racing: 4 }, null), SETUP_LABEL);
  assert.equal(buttonLabel(fresh, null, "setup"), SETTING_UP);
  assert.equal(buttonLabel(fresh, null, "reset"), SETUP_LABEL);
  assert.deepEqual(setupArgs(null), []);
  assert.deepEqual(setupArgs({ standard: 5, racing: null }), [{ standard: 5, racing: null }]);
  assert.equal(resetLabel(null), RESET_LABEL);
  assert.equal(resetLabel("reset"), WORKING);
});

test("a press runs only when the keyboard is ready and no job runs", () => {
  assert.equal(canPress(fresh, null), true);
  assert.equal(canPress(setUp, null), true);
  assert.equal(canPress(fresh, "setup"), false);           // pressed twice: the second press does nothing
  assert.equal(canPress(fresh, "reset"), false);
  assert.equal(canPress({ ...fresh, busy: true }, null), false);   // reopened while the plugin runs a job
  assert.equal(canPress(undefined, null), false);
  assert.equal(canPress(absent, null), false);
  assert.equal(canPress(other, null), false);
  assert.equal(showControls(absent, "setup"), true);       // the keyboard reconnects during the setup
  assert.equal(showControls(other, null), false);
  assert.equal(showReset(fresh, null), false);
  assert.equal(showReset(setUp, null), true);
  assert.equal(showReset(absent, "reset"), true);
});

test("Use Corsair Web Hub: only when set up with gamepad mode on; the main button is the way back", () => {
  assert.equal(showWebHub(setUp, null), true);
  assert.equal(showWebHub({ ...setUp, mode: "normal" }, null), false);
  for (const s of [undefined, fresh, modeOff, value1, absent, other, { ...setUp, setup: null }]) {
    assert.equal(showWebHub(s, null), false, s?.setup?.line);
  }
  assert.equal(showWebHub(setUp, "setup"), true);          // stays in place (disabled) while a job runs
  assert.equal(canPress(setUp, "webhub"), false);
  assert.equal(showWebHub(absent, "webhub"), true);        // the keyboard reconnects while the mode goes off
  assert.equal(webHubLabel(null), WEB_HUB_LABEL);
  assert.equal(webHubLabel("webhub"), SWITCHING_OFF);
  assert.equal(webHubLabel("setup"), WEB_HUB_LABEL);
  assert.equal(buttonLabel(modeOff, null, null), SETUP_LABEL);
  assert.equal(canPress(modeOff, null), true);
  assert.equal(showProgress(setUp, "webhub"), false);      // one step: no "Step k of n", only the note
});

test("a pick not yet sent survives everything but a setup or reset that ended well", () => {
  const pick = { standard: 5, racing: 3 };
  assert.equal(choiceAfter("webhub", true, pick), pick);
  assert.equal(choiceAfter("setup", false, pick), pick);
  assert.equal(choiceAfter("setup", true, pick), null);
  assert.equal(choiceAfter("reset", true, pick), null);
});

test("progress: Step k of n with the backend's step text; the bar fills by steps done", () => {
  assert.deepEqual(progressView(null), { head: STARTING, text: "", done: 0 });
  assert.deepEqual(progressView({ job: "setup", step: 1, total: 2, text: "Reading the keyboard" }),
    { head: "Step 1 of 2", text: "Reading the keyboard", done: 0 });
  assert.deepEqual(progressView({ job: "setup", step: 5, total: 8, text: "Profile 3: writing Standard" }),
    { head: "Step 5 of 8", text: "Profile 3: writing Standard", done: 0.5 });
  assert.equal(progressView({ job: "setup", step: 9, total: 8, text: "x" }).head, "Step 8 of 8");
  assert.equal(progressView({ job: "setup", step: 1, total: 0, text: "x" }).head, STARTING);
  assert.equal(showProgress(fresh, "setup"), true);
  assert.equal(showProgress({ ...fresh, busy: true }, null), true);
  assert.equal(showProgress(fresh, null), false);
  assert.deepEqual(messageLine(fresh, null, { ok: false, message: "The setup stopped half-way." }),
    { text: "The setup stopped half-way.", warn: true });
  assert.equal(messageLine(fresh, null, null), null);
  // busy decides; the step text is only shown (L4 of agent/review/backend-layouts-2.md)
  assert.equal(jobEnded({ busy: false }, null), true);
  assert.equal(jobEnded({ busy: true }, null), false);
  assert.equal(jobEnded({ busy: false }, "setup"), false);    // this panel's own call ends with its reply
  assert.equal(jobEnded(null, null), false);
});

test("the Change dialog: each profile free or the user's own; Racing may be none; one profile cannot take both", () => {
  assert.deepEqual(profileOptions(prop34, false).map((o) => o.label),
    ["1 - free", "2 - your own key settings, kept in a backup", "3 - free", "4 - free", "5 - free"]);
  // profiles the setup leaves as they are (backend dd7938d): said so, not "kept in a backup"
  assert.deepEqual(profileOptions({ ...prop34, custom: { "1": "changed outside this tool since this tool changed it",
    "3": "changed by this tool earlier, no copy from before", "4": "could not be read" } }, false).map((o) => o.label),
    ["1 - left as it is: changed outside this tool since", "2 - free", "3 - left as it is: no copy from before",
     "4 - could not be read", "5 - free"]);
  const rac = profileOptions(prop34, true);
  assert.deepEqual(rac[rac.length - 1], { data: NONE, label: DIALOG.none });
  assert.deepEqual(dialogStart(prop34, null), { standard: 3, racing: 4 });
  assert.deepEqual(dialogStart(oneFree.proposal, null), { standard: 3, racing: NONE });
  assert.deepEqual(dialogStart(noneFree.proposal, null), { standard: 3, racing: 4 });
  assert.deepEqual(dialogStart(prop34, { standard: 5, racing: null }), { standard: 5, racing: NONE });
  assert.equal(choiceProblem(4, 4), DIALOG.same);
  assert.equal(choiceProblem(3, NONE), null);
  assert.deepEqual(toChoice(5, NONE), { standard: 5, racing: null });
  assert.deepEqual(toChoice(5, 3), { standard: 5, racing: 3 });
});

test("picker bug: a dropdown reports the option object (as Steam's does), never a DOM event", () => {
  // Steam's Dropdown: OnValueSelected(e, option) { ...; this.props.onChange(option, this, e) } (steamui, 2026-12-13)
  assert.equal(pickedData({ data: 5, label: "5 - free" }), 5);
  assert.equal(pickedData({ data: NONE, label: "none" }), NONE);
  assert.equal(pickedData({ target: { value: "2" } }), null);      // a DOM change event: not what Steam sends
  assert.equal(pickedData(undefined), null);
});

const layouts: Layout[] = ["standard", "racing"].map((name) => {
  const keys = JSON.parse(readFileSync(new URL(`../../layouts/${name}.json`, import.meta.url), "utf-8"));
  return { name, title: name[0].toUpperCase() + name.slice(1), keys, analog: ["w", "a", "s", "d", "i", "j", "k", "l", "capslock", "semicolon"] };
});

test("keyboard picture: every bound key has a place and a label; one layout only", () => {
  assert.deepEqual(unplaced(layouts), []);
  assert.deepEqual(unplaced(layouts, "iso"), []);
  for (const board of ["ansi", "iso"] as const) {
    const caps = keyCaps(layouts[0], board);
    for (const row of [0, 1, 2, 3, 4]) {                     // each row is 15 units wide
      const r = caps.filter((c) => c.y === row);
      assert.equal(r.reduce((n, c) => n + c.w, 0), 15, `${board} row ${row}`);
    }
    const bound = caps.filter((c) => c.top);
    assert.deepEqual([...new Set(bound.map((c) => c.name))].sort(), Object.keys(layouts[0].keys).sort());
    for (const c of bound) assert.ok(c.top!.label.length <= 2 || c.top!.role === "system", c.name);
  }
  const by = Object.fromEntries(keyCaps(layouts[0]).map((c) => [c.name, c]));
  assert.deepEqual(by.w.top, { label: "↑", role: "lstick" });     // Standard's, not Racing's
  assert.deepEqual([by.esc, by.tab, by.lwin, by.lalt].map((c) => faceText(c.top!)), ["Start", "Select", "Steam", "Quick"]);
  assert.deepEqual([by.lalt.top!.role, by.lalt.analog], ["system", false]);      // written out, small, a button
  assert.equal(Object.values(by).filter((c) => c.top).length, 28);
  assert.ok(!LEGEND.some((l) => /BK|ST|GD/.test(l)));
  assert.ok(LEGEND.includes("Quick = Steam's Quick Access menu (the ... button)"));
  assert.equal(LEGEND.at(-1), "Other keys do nothing on these two profiles");
  assert.equal(by.menu.top!.role, "dpad");
  assert.equal(by.w.analog && by.capslock.analog && !by.lshift.analog && !by.space.analog, true);
  assert.equal(by.fn.top, null);                           // never bound (firmware)
  assert.equal(cornerText(by.fn), "Fn");                   // the texts say Fn+E: its name, dim as other unbound names
  assert.equal(by.t.top, null);                            // unbound keys carry no label
  assert.deepEqual(controlFace("key:a"), { label: "?", role: "system" });
  assert.deepEqual(controlFace("keys:lctrl+3"), { label: "?", role: "system" });   // only Ctrl+2 is Quick Access
  // ISO: the extra key left of Z, a short left Shift, # beside Enter, and one Enter over two rows
  const iso = Object.fromEntries(keyCaps(layouts[0], "iso").map((c) => [`${c.name}${c.y}`, c]));
  assert.equal(iso.lshift3.w, 1.25);
  assert.equal(iso.iso_backslash3.x, 1.25);
  assert.equal(iso.iso_hash2.top, null);
  assert.deepEqual([iso.enter1.part, iso.enter1.x, iso.enter2.part, iso.enter2.x], ["upper", 13.5, "lower", 13.75]);
  assert.equal(by.lshift.w, 2.25);                         // ANSI
  assert.equal(by.enter.part, undefined);
});

const lay = (title: string, keys: Record<string, string>, analog: string[] = []): Layout =>
  ({ name: title.toLowerCase(), title, keys, analog });

const sentence = (ls: Layout[]) => differenceLine(ls).replaceAll("\u00a0", " ");

test("keyboard picture: a key only the second layout binds is not shown as the first one's", () => {
  const [std, rac] = [lay("Standard", { w: "ls_up" }, ["w"]), lay("Racing", { w: "rt", t: "lt" }, ["w", "t"])];
  const t = keyCaps(std).find((c) => c.name === "t")!;
  assert.deepEqual([t.top, t.analog], [null, false]);
  assert.equal(sentence([std, rac]), "As Standard, but W = RT, T = LT.");
});

test("keyboard halves: no sliver of a key, none lost, a key across the cut is centred in its visible part", () => {
  for (const board of ["ansi", "iso"] as const) {
    const caps = keyCaps(layouts[0], board);
    const left = halfCaps(caps, "left"), right = halfCaps(caps, "right");
    for (const c of [...left, ...right]) {
      assert.ok(c.w >= 0.75 && c.x >= 0 && c.x + c.w <= 8, `${board} ${c.name} ${c.x} ${c.w}`);
    }
    for (const c of caps) {                                  // whole in a half, or (Space) wider than a half's share
      const seen = [...left, ...right].filter((k) => k.name === c.name && k.y === c.y);
      assert.ok(seen.some((k) => k.w === c.w) || (c.name === "space" && seen.length === 2), `${board} ${c.name}`);
    }
    const at = (half: typeof left, n: string) => half.filter((c) => c.name === n).map((c) => [c.x, c.w]);
    assert.deepEqual([at(left, "space"), at(right, "space")], [[[3.75, 4.25]], [[0, 3]]]);
    assert.deepEqual([at(left, "j"), at(right, "j")], [[], [[0.75, 1]]]);   // was a blue sliver in the left half
    assert.deepEqual([at(left, "u"), at(right, "y")], [[], []]);            // half a unit inside: left out
  }
});

test("key names: a bound key says its own name; an unbound letter, digit or Fn too, any other unbound key nothing", () => {
  const names = ["w", "7", "tab", "lshift", "rctrl", "lwin", "space", "enter", "backspace", "semicolon", "ralt", "menu"];
  assert.deepEqual(names.map(keyName),
    ["W", "7", "Tab", "Shift", "Ctrl", "Win", "Space", "Enter", "Bksp", ";", "Alt", "Menu"]);
  const by = Object.fromEntries(keyCaps(lay("Standard", { tab: "back" }), "iso").map((c) => [c.name, cornerText(c)]));
  assert.deepEqual([by.tab, by.t, by["1"], by.minus, by.lalt, by.iso_hash, by.fn], ["Tab", "T", "1", "", "", "", "Fn"]);
  for (const board of ["ansi", "iso"] as const) {            // no key may show the layout file's own word for it
    for (const c of keyCaps(undefined, board)) assert.ok(keyName(c.name).length <= 5 && !/_/.test(keyName(c.name)), c.name);
  }
});

test("the second layout's sentence comes from the layouts; keys that exist twice say which one", () => {
  const std = lay("Standard", { w: "ls_up", lshift: "lt", a: "a" });
  assert.equal(sentence(layouts), "As Standard, but W = RT, S = LT.");
  assert.equal(sentence([std, lay("Racing", { w: "rt", lshift: "rs_up" })]),
    "As Standard, but W = RT, left Shift = R↑, A = nothing.");
  assert.equal(sentence([std, lay("Racing", { ...std.keys, w: "rt" })]), "As Standard, but W = RT.");
  assert.equal(sentence([std, { ...std, title: "Racing" }]), "The same as Standard.");
  assert.equal(sentence([std]), "");
  assert.match(differenceLine(layouts), / W\u00a0=\u00a0RT, S\u00a0=\u00a0LT\.$/);   // a line never breaks inside "S = LT"
});

test("a control's text leaves a margin on both sides of its key, also on the narrowest part drawn", () => {
  for (const control of ["ls_left", "dpad_right", "rb", "a"]) {
    const f = controlFace(control)!;
    for (const units of [0.75, 1, 1.25, 3]) {
      const width = units * 18 - 1, size = faceSize(f, width);
      assert.ok(size <= 9 && size >= 5.9 && size * 0.78 * faceText(f).length <= width - 3 + 1e-9, `${control} ${units}`);
    }
  }
  // Start, Select, Steam, Quick are words: smaller than the other controls, not smaller than the keys' own names (5.5), and with a
  // margin on the key Standard puts them on (em widths of a bold sans; the drawn width is measured by preview/shots.sh)
  const em: Record<string, number> = { start: 2.28, back: 3.0, guide: 3.0, "keys:lctrl+2": 2.85 };
  for (const c of keyCaps(layouts[0]).filter((k) => k.top?.role === "system")) {
    const size = faceSize(c.top!, c.w * 18 - 1);
    assert.ok(size === 6 && size * em[layouts[0].keys[c.name]] <= c.w * 18 - 1 - 3, c.name);
  }
});

test("key colours: white text at least 4.5:1, the key at least 3:1 on the panel", () => {
  const lum = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((n, v, i) => n + v * [0.2126, 0.7152, 0.0722][i], 0);
  const ratio = (light: string, dark: string) => (lum(light) + 0.05) / (lum(dark) + 0.05);
  for (const analog of [true, false]) {
    const fill = keyFill({ name: "w", x: 0, y: 0, w: 1, top: null, analog });
    assert.ok(ratio("#ffffff", fill) >= 4.5, `white on ${fill}`);
    assert.ok(ratio(fill, "#0e141b") >= 3, `${fill} on the panel (the preview's colour)`);
  }
});

test("the board drawn: the keyboard's own (property 0x0041), the last known while unknown, else ANSI", () => {
  assert.equal(boardOf("iso", null), "iso");
  assert.equal(boardOf("ansi", "iso"), "ansi");
  assert.equal(boardOf("unknown", "iso"), "iso");
  assert.equal(boardOf(undefined, "iso"), "iso");
  assert.equal(boardOf(null, null), "ansi");
});

test("a missing or malformed reply becomes one plain sentence", () => {
  assert.deepEqual(asResult({ ok: true, message: "x" }, "reset"), { ok: true, message: "x", job: "reset" });
  for (const r of [null, undefined, "oops", { ok: true }]) {
    for (const [job, label] of [["setup", SETUP_LABEL], ["reset", RESET_LABEL], ["webhub", WEB_HUB_LABEL]] as const) {
      const a = asResult(r, job);
      assert.equal(a.ok, false);
      assert.equal(a.message, `No reply from the plugin. Close and reopen this menu, then press "${label}" again.`);
    }
  }
});
