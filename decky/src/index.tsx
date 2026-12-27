import {
  ButtonItem,
  ConfirmModal,
  DialogButton,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  showModal,
  staticClasses,
} from "@decky/ui";
import { callable, definePlugin, toaster, useQuickAccessVisible } from "@decky/api";
import { CSSProperties, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { FaExclamationTriangle, FaGamepad } from "react-icons/fa";
import {
  BOARD_UNITS,
  CHANGE_LABEL,
  COPY,
  Choice,
  DIALOG,
  Job,
  HALF_CAPTION,
  HALF_UNITS,
  KeyCap,
  LEGEND,
  Layout,
  Layouts,
  NO_PICTURE,
  NO_REPLY,
  POLL_MS,
  PROGRESS_MS,
  Progress,
  RESET_CONFIRM,
  RESET_LABEL,
  SETUP_LABEL,
  WEB_HUB_LABEL,
  differenceLine,
  cornerText,
  faceSize,
  faceText,
  halfCaps,
  keyFill,
  ROWS,
  ROW_H,
  Result,
  Status,
  UNIT,
  WHOLE_FROM,
  accessLabel,
  asResult,
  askedButton,
  boardOf,
  buttonLabel,
  canPress,
  choiceAfter,
  choiceProblem,
  destinationLine,
  dialogStart,
  hasRacing,
  jobEnded,
  keyCaps,
  movesAtOnce,
  names,
  needsChoice,
  needsFull,
  newsLine,
  pickAfter,
  pickNote,
  pickedData,
  profileOptions,
  progressView,
  resetLabel,
  setupArgs,
  settle,
  showAccess,
  showDestination,
  showMain,
  showProgress,
  showReset,
  showWebHub,
  splitCommand,
  toChoice,
  topLine,
  webHubLabel,
  webHubNext,
} from "./model";

const getStatus = callable<[full: boolean], Status>("status");
const setupCall = callable<[] | [choice: Choice], Result>("setup");
const resetCall = callable<[], Result>("reset");
const webHubCall = callable<[], Result>("web_hub");
const accessCall = callable<[], Result>("allow_access");      // the desktop window's; asked for only on Status.access
const getProgress = callable<[], { busy: boolean; progress: Progress | null }>("progress");
const getLayouts = callable<[], Layouts>("layouts");

// What the user did and what runs now lives outside the component: Decky unmounts the panel's content whenever
// the Quick Access menu closes, so a pick kept in component state would be lost (and a running job forgotten).
interface Shared { choice: Choice | null; job: Job | null; last: Result | null; line: string | null;
                   prog: Progress | null;
                   layouts: Layouts | null; board: "ansi" | "iso" | null; racing: boolean }
const shared: Shared = { choice: null, job: null, last: null, line: null, prog: null, layouts: null, board: null, racing: true };
const listeners = new Set<() => void>();
function update(p: Partial<Shared>) {
  Object.assign(shared, p);
  listeners.forEach((f) => f());
}
function useShared(): Shared {
  const [, tick] = useState(0);
  useEffect(() => {
    const f = () => tick((n) => n + 1);
    listeners.add(f);
    return () => { listeners.delete(f); };
  }, []);
  return shared;
}

const DIM = "#8b929a";
const HEADING: CSSProperties = { fontSize: 14, fontWeight: 700, marginBottom: 4, color: "#ffffff" };
const TOP_TEXT: CSSProperties = { fontSize: 13, lineHeight: "17px" };
const ARROW_TURN: Record<string, number> = { "→": 0, "↓": 90, "←": 180, "↑": 270 };

/** What a key does, centred on (cx, cy). A direction is its owner's letter beside a drawn arrow: the font's own arrow
 *  is thin and its width differs between Steam's font and others. */
function Face({ face, cx, cy, width }: { face: NonNullable<KeyCap["top"]>; cx: number; cy: number; width: number }) {
  const size = faceSize(face, width), text = faceText(face), turn = ARROW_TURN[face.label];
  const font = { fontSize: size, fontWeight: 700, fill: "#ffffff" }, base = cy + 0.36 * size;
  if (turn === undefined) return <text x={cx} y={base} textAnchor="middle" {...font}>{text}</text>;
  return (
    <g data-face={text}>
      <text x={cx} y={base} textAnchor="end" {...font}>{text.slice(0, -1)}</text>
      <path d="M-3,0 H2 M-0.4,-2.6 L2.2,0 L-0.4,2.6" fill="none" stroke="#ffffff" strokeWidth={1.6} strokeLinejoin="round"
        transform={`translate(${cx + 0.41 * size},${cy}) scale(${size / 9}) rotate(${turn})`} />
    </g>
  );
}

/** One key: its own name small in the corner, what it does below; an unbound key is an outline. */
function Key({ cap: c, top }: { cap: KeyCap; top: number }) {
  if (c.part === "lower") return null;                // ISO Enter: drawn whole with its upper part
  const x = c.x * UNIT + 0.5, y = top + c.y * ROW_H + 0.5, w = c.w * UNIT - 1, h = ROW_H - 1;
  const e = c.top ? 0 : 0.5;                          // an outline is drawn inside the key's edge
  const paint = c.top ? { fill: keyFill(c) } : { fill: "none", stroke: "#ffffff2e", strokeWidth: 1 };
  const enter = c.part === "upper";                   // ISO Enter: an L over two rows, narrower below
  const lx = enter ? x + 0.25 * UNIT : x;
  const corner = cornerText(c);
  return (
    <g data-key={c.top ? c.name : undefined}>
      {enter
        ? <path data-shape="iso-enter" {...paint}
            d={`M${x + e},${y + e} H${x + w - e} V${y + ROW_H + h - e} H${lx + e} V${y + h - e} H${x + e} Z`} />
        : <rect x={x + e} y={y + e} width={w - 2 * e} height={h - 2 * e} rx={2} {...paint} />}
      {corner && <text data-name={corner} x={x + 1.8} y={y + 5.8} fontSize={5.5} fill={c.top ? "#ffffff" : DIM}>
        {corner}</text>}
      {c.top && <Face face={c.top} cx={(lx + x + w) / 2} cy={y + 11.4 + (enter ? ROW_H / 2 : 0)} width={x + w - lx} />}
    </g>
  );
}

/** One layout on the keyboard: one control per key, two colours (analog or not). In a narrow place, as Steam's menu,
 *  drawn as two halves, the left one above the right one, so a key is about twice as wide as on one whole keyboard
 *  across the panel: the whole one was unreadable on the Deck (2026-12-21). Given the width, the whole keyboard. */
function Keyboard({ layout, board }: { layout: Layout; board: "ansi" | "iso" }) {
  const ref = useRef<HTMLDivElement>(null);
  const [whole, setWhole] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current!, measure = () => setWhole(el.clientWidth >= WHOLE_FROM);
    measure();
    // of the window the panel is drawn in: Steam runs the plugin's code in another one
    const watch = new (el.ownerDocument.defaultView as typeof globalThis).ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const caps = keyCaps(layout, board);
  const W = (whole ? BOARD_UNITS : HALF_UNITS) * UNIT, CAPTION = 8, GAP = 5, H = CAPTION + ROWS * ROW_H;
  return (
    <div ref={ref}><svg viewBox={`0 0 ${W} ${whole ? ROWS * ROW_H : 2 * H + GAP}`} role="img" data-role="keyboard"
      aria-label={`${layout.title} layout`} style={{ display: "block", width: "100%", height: "auto" }}>
      {whole ? caps.map((c) => <Key key={`${c.name}${c.y}`} cap={c} top={0} />)
        : (["left", "right"] as const).map((half, i) => {
        const top = i * (H + GAP);
        return (
          <g key={half} data-half={half}>
            <text x={0.5} y={top + 5.5} fontSize={6} fill="#dcdedf">{HALF_CAPTION[half]}</text>
            {halfCaps(caps, half).map((c) => <Key key={`${c.name}${c.y}`} cap={c} top={top + CAPTION} />)}
          </g>
        );
      })}
    </svg></div>
  );
}

/** A terminal command and its Copy button. */
function Command({ text }: { text: string }) {
  const ref = useRef<HTMLElement>(null);
  const [label, setLabel] = useState(COPY.label);
  const copy = async () => {
    const page = ref.current!.ownerDocument.defaultView!;    // Steam runs the plugin's code in another window
    try {
      await page.navigator.clipboard.writeText(text);
      setLabel(COPY.done);
    } catch {
      page.getSelection()?.selectAllChildren(ref.current!);
      setLabel(COPY.failed);
    }
  };
  return (
    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8, marginTop: 6 }}>
      <code ref={ref} data-role="command" style={{ flex: "1 1 260px", padding: "6px 8px", userSelect: "all",
                                                   background: "#ffffff14", borderRadius: 3 }}>{text}</code>
      <DialogButton onClick={copy} style={{ minWidth: 0, width: "auto", padding: "0 12px", height: 32 }}>{label}</DialogButton>
    </div>
  );
}

/** The Change dialog: where Standard and Racing go. Its own state lives in the modal (not the panel), and the
 *  pick is kept in `shared` until a press sends it: this dialog's own once set up (move), else the main button's. */
function ChangeDialog({ status, move, closeModal }: { status: Status | undefined; move: () => void; closeModal?: () => void }) {
  const proposal = status?.proposal, on = status?.setup?.layouts;
  const start = dialogStart(proposal, shared.choice);
  const [std, setStd] = useState(start.standard);
  const [rac, setRac] = useState(start.racing);
  const problem = choiceProblem(std, rac), warn = problem ?? pickNote(proposal, on ?? {}, [std, rac]);
  return (
    <ConfirmModal
      strTitle={DIALOG.title}
      strDescription={
        <div>
          <DropdownItem label={DIALOG.standard} rgOptions={profileOptions(proposal, false, on)} selectedOption={std}
            onChange={(o) => { const d = pickedData(o); if (d !== null) setStd(d); }} />
          <DropdownItem label={DIALOG.racing} rgOptions={profileOptions(proposal, true, on)} selectedOption={rac}
            onChange={(o) => { const d = pickedData(o); if (d !== null) setRac(d); }} />
          <div data-role="dialog-note" style={{ marginTop: 8, color: warn ? "#ffc83d" : undefined }}>
            {warn ?? DIALOG.kept}</div>
        </div>
      }
      strOKButtonText={movesAtOnce(status) ? DIALOG.move : DIALOG.ok}
      bOKDisabled={problem !== null}
      onOK={() => {
        if (choiceProblem(std, rac)) return;
        const choice = pickAfter(status, toChoice(std, rac));
        update({ choice, last: null, line: null });
        if (choice && movesAtOnce(status)) move();
      }}
      closeModal={closeModal}
    />
  );
}

function Content() {
  const visible = useQuickAccessVisible();
  const sh = useShared();
  const [status, setStatus] = useState<Status | undefined>();
  const reading = useRef<Promise<Status | undefined> | null>(null);
  const latest = useRef<Status | undefined>(undefined);

  /** One read at a time. A poll that meets one is dropped; after a press (afterIt) a new one follows it, as the one under
   *  way may tell how things were before. -> what was read, undefined when nothing was. */
  const refresh = useCallback(async (full: boolean, afterIt = false): Promise<Status | undefined> => {
    if (reading.current && !afterIt) return undefined;
    while (reading.current) await reading.current;
    reading.current = (async () => {
      try {
        const s = await getStatus(full || needsFull(latest.current));
        latest.current = s;
        if (s?.physical === "ansi" || s?.physical === "iso") update({ board: s.physical });   // kept while unplugged
        update({ ...settle(shared, s), racing: hasRacing(s, null) ?? shared.racing });
        setStatus(s);
        return s;
      } catch {
        setStatus({ ok: false, mode: "unknown", active_profile: null, message: NO_REPLY });
        return undefined;
      } finally {
        reading.current = null;
      }
    })();
    return reading.current;
  }, []);

  useEffect(() => {
    if (!visible) return;
    refresh(true);
    const t = setInterval(() => refresh(false), POLL_MS);
    return () => clearInterval(t);
  }, [visible, refresh]);

  useEffect(() => {                      // the picture: once per plugin load (the files do not change)
    if (shared.layouts) return;
    getLayouts().then((l) => update({ layouts: l }),
      () => update({ layouts: { ok: false, message: NO_PICTURE } }));
  }, []);

  const running = showProgress(status, sh.job);
  useEffect(() => {                      // the job's step, about every 0.5 s while one runs
    if (!visible || !running) return;
    // busy decides whether a job runs; the step text is only shown. A job this panel did not start (reopened
    // during it) or whose call was lost has ended when busy turns false: read the status again at once.
    const poll = () => getProgress().then((r) => {
      // this panel's own job: its last step stays until the status that follows it is there
      update({ prog: r?.busy ? r.progress ?? null : shared.job ? shared.prog : null });
      if (jobEnded(r, shared.job)) refresh(true);
    }, () => {});
    poll();
    const t = setInterval(poll, PROGRESS_MS);
    return () => clearInterval(t);
  }, [visible, running, refresh]);

  const run = async (j: Job) => {
    if (shared.job) return;              // a second press while one runs does nothing
    update({ job: j, last: null, line: null, prog: null });
    let r: Result;
    try {
      r = asResult(await (j === "setup" ? setupCall(...setupArgs(shared.choice))
        : j === "reset" ? resetCall() : j === "webhub" ? webHubCall() : accessCall()), j);
    } catch {
      r = asResult(null, j);
    }
    toaster.toast({ title: "Clipper Gamepad", body: r.message });
    const now = await refresh(true, true);      // first the status after it: the result is shown beside that, not the old one
    update({ job: null, prog: null, ...settle({ last: r, line: null, choice: choiceAfter(j, r.ok, shared.choice) }, now) });
  };

  const openChange = () => showModal(<ChangeDialog status={status} move={() => run("setup")} />);
  const job = sh.job;
  const ready = canPress(status, job);
  const lays = sh.layouts;
  const [first, second] = lays?.layouts ?? [];
  const change = showDestination(status, job);
  const top = topLine(status, job, sh.choice, sh.last), asked = askedButton(status, job, sh.choice, top);
  const hold = job !== null || !!status?.busy || sh.last?.ok === false;    // the window keeps this text in view (its page's CSS)
  const racing = hasRacing(undefined, sh.choice) ?? sh.racing;
  const news = newsLine(status, job, sh.last);
  const goes = change ? destinationLine(status, sh.choice, job, top.warn) : "";
  const [says, command] = splitCommand(top.text);
  const pv = progressView(sh.prog ?? status?.progress);
  const line = (
    <>
      <div data-role="status" data-hold={hold} style={top.warn ? { color: "#ffc83d" } : undefined}>
        {top.warn && <><FaExclamationTriangle /> </>}{says}</div>
      {command && <Command key={command} text={command} />}
      {news && <div data-role="news" style={{ marginTop: 4 }}>{news}</div>}
      {running && (
        <div data-role="progress" style={{ marginTop: 4 }}>
          <span style={{ fontWeight: 700 }}>{pv.head}</span>{pv.text && <span style={{ marginLeft: 8 }}>{pv.text}</span>}
          <div data-role="bar" style={{ height: 6, marginTop: 6, background: "#ffffff1a", borderRadius: 3, overflow: "hidden" }}>
            <div style={{ width: `${Math.round(pv.done * 100)}%`, height: "100%", background: "#1a9fff",
                          transition: "width 0.3s" }} />
          </div>
        </div>
      )}
    </>
  );
  // a long text gets the full width, above Change
  const wide = goes !== "" && (top.warn || (job === null && webHubNext(status, sh.last) !== null));

  return (
    <PanelSection>
      {wide && (
        <PanelSectionRow>
          <Field label={<div style={TOP_TEXT}>{line}</div>} bottomSeparator="none" padding="compact" focusable />
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <Field
          label={
            <div style={{ ...TOP_TEXT, width: "100%" }}>
              {!wide && line}
              {goes && <div data-role="destination" style={{ marginTop: wide ? 0 : 4 }}>{goes}</div>}
            </div>
          }
          childrenLayout="inline" childrenContainerWidth="min" inlineWrap="keep-inline" bottomSeparator="none"
          focusable={!change || !ready}
        >
          {change && (
            <div data-asked={asked === "change"}>
              <DialogButton disabled={!ready} onClick={openChange}
                style={{ minWidth: 0, width: "auto", padding: "0 12px", height: 32 }}>
                {CHANGE_LABEL}</DialogButton>
            </div>
          )}
        </Field>
      </PanelSectionRow>
      {showAccess(status, job) && (
        <PanelSectionRow>
          <div data-role="access-button" data-asked={asked === "access"}>
            <ButtonItem layout="below" disabled={job !== null} onClick={() => run("access")}>{accessLabel(top)}</ButtonItem>
          </div>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        {/* not a Field: Steam draws a bare svg inside one as an icon, 1em high (its CSS; seen in 0.3.1) */}
        <div style={{ padding: "4px 0" }}>
          {lays?.ok && first ? (
            <>
              <div data-role="layout-title" style={HEADING}>{first.title} layout</div>
              <Keyboard layout={first} board={boardOf(status?.physical, sh.board)} />
              <div data-role="legend" style={{ fontSize: 12, color: DIM, marginTop: 4, lineHeight: "15px",
                display: "flex", flexWrap: "wrap", columnGap: 24 }}>
                {LEGEND.map((l, i) => <div key={i}>{l}</div>)}
              </div>
              {second && racing && (
                <div data-role="second-layout" style={{ marginTop: 14 }}>
                  <div style={HEADING}>{second.title} layout</div>
                  <div data-role="difference" style={{ fontSize: 13, color: "#ffffff", lineHeight: "17px" }}>
                    {differenceLine([first, second])}</div>
                </div>
              )}
            </>
          ) : <div style={{ fontSize: 12, color: DIM }}>{lays ? lays.message || NO_PICTURE : ""}</div>}
        </div>
      </PanelSectionRow>
      {(showMain(status, sh.choice, job) || names(top, SETUP_LABEL)) && (
        <PanelSectionRow>
          <div data-role="main-button" data-asked={asked === "main"}>
            <ButtonItem
              layout="below"
              disabled={!ready}
              onClick={() => { needsChoice(status, shared.choice) ? openChange() : run("setup"); }}
            >
              {buttonLabel(status, sh.choice, job)}
            </ButtonItem>
          </div>
        </PanelSectionRow>
      )}
      {(showWebHub(status, job) || names(top, WEB_HUB_LABEL)) && (
        <PanelSectionRow>
          <div data-asked={asked === "webhub"}>
            <ButtonItem layout="below" disabled={!ready} onClick={() => run("webhub")}>{webHubLabel(job)}</ButtonItem>
          </div>
        </PanelSectionRow>
      )}
      {(showReset(status, job) || names(top, RESET_LABEL)) && (
        <PanelSectionRow>
          <div data-asked={asked === "reset"}>
            <ButtonItem
              layout="below"
              disabled={!ready}
              onClick={() => showModal(
                <ConfirmModal strTitle={RESET_CONFIRM.title} strDescription={RESET_CONFIRM.body}
                  strOKButtonText={RESET_CONFIRM.ok} onOK={() => run("reset")} />,
              )}
            >
              {resetLabel(job)}
            </ButtonItem>
          </div>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

export default definePlugin(() => ({
  name: "Clipper Gamepad",
  titleView: <div className={staticClasses.Title}>Clipper Gamepad</div>,
  content: <Content />,
  icon: <FaGamepad />,
}));
