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
import { CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import { FaExclamationTriangle, FaGamepad } from "react-icons/fa";
import {
  CHANGE_LABEL,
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
  POLL_MS,
  PROGRESS_MS,
  Progress,
  Proposal,
  RESET_CONFIRM,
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
  asResult,
  boardOf,
  buttonLabel,
  canPress,
  choiceAfter,
  choiceProblem,
  destinationLine,
  dialogStart,
  jobEnded,
  keyCaps,
  mainQuiet,
  messageLine,
  needsChoice,
  needsFull,
  pickedData,
  profileOptions,
  progressView,
  resetLabel,
  setupArgs,
  showControls,
  showDestination,
  showProgress,
  showReset,
  showWebHub,
  statusLine,
  toChoice,
  webHubLabel,
  webHubNext,
} from "./model";

const getStatus = callable<[full: boolean], Status>("status");
const setupCall = callable<[] | [choice: Choice], Result>("setup");
const resetCall = callable<[], Result>("reset");
const webHubCall = callable<[], Result>("web_hub");
const getProgress = callable<[], { busy: boolean; progress: Progress | null }>("progress");
const getLayouts = callable<[], Layouts>("layouts");

// What the user did and what runs now lives outside the component: Decky unmounts the panel's content whenever
// the Quick Access menu closes, so a pick kept in component state would be lost (and a running job forgotten).
interface Shared { choice: Choice | null; job: Job | null; last: Result | null; prog: Progress | null;
                   layouts: Layouts | null; board: "ansi" | "iso" | null }
const shared: Shared = { choice: null, job: null, last: null, prog: null, layouts: null, board: null };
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

/** One layout on the keyboard: one control per key, two colours (analog or not). Drawn as two halves, the left one
 *  above the right one, so a key is about twice as wide as on one whole keyboard across the panel: the whole one was
 *  unreadable on the Deck (2026-12-21). */
function Keyboard({ layout, board }: { layout: Layout; board: "ansi" | "iso" }) {
  const caps = keyCaps(layout, board);
  const W = HALF_UNITS * UNIT, CAPTION = 8, GAP = 5, H = CAPTION + ROWS * ROW_H;
  return (
    <svg viewBox={`0 0 ${W} ${2 * H + GAP}`} role="img" data-role="keyboard"
      aria-label={`${layout.title} layout`} style={{ display: "block", width: "100%", height: "auto" }}>
      {(["left", "right"] as const).map((half, i) => {
        const top = i * (H + GAP);
        return (
          <g key={half} data-half={half}>
            <text x={0.5} y={top + 5.5} fontSize={6} fill="#dcdedf">{HALF_CAPTION[half]}</text>
            {halfCaps(caps, half).map((c) => <Key key={`${c.name}${c.y}`} cap={c} top={top + CAPTION} />)}
          </g>
        );
      })}
    </svg>
  );
}

/** The Change dialog: where Standard and Racing go. Its own state lives in the modal (not the panel), and the
 *  pick is kept in `shared` until the press sends it. */
function ChangeDialog({ proposal, closeModal }: { proposal: Proposal | null | undefined; closeModal?: () => void }) {
  const start = dialogStart(proposal, shared.choice);
  const [std, setStd] = useState(start.standard);
  const [rac, setRac] = useState(start.racing);
  const problem = choiceProblem(std, rac);
  return (
    <ConfirmModal
      strTitle={DIALOG.title}
      strDescription={
        <div>
          <DropdownItem label={DIALOG.standard} rgOptions={profileOptions(proposal, false)} selectedOption={std}
            onChange={(o) => { const d = pickedData(o); if (d !== null) setStd(d); }} />
          <DropdownItem label={DIALOG.racing} rgOptions={profileOptions(proposal, true)} selectedOption={rac}
            onChange={(o) => { const d = pickedData(o); if (d !== null) setRac(d); }} />
          <div data-role="dialog-note" style={{ marginTop: 8, color: problem ? "#ffc83d" : undefined }}>
            {problem ?? DIALOG.kept}</div>
        </div>
      }
      strOKButtonText={DIALOG.ok}
      bOKDisabled={problem !== null}
      onOK={() => { if (!choiceProblem(std, rac)) update({ choice: toChoice(std, rac) }); }}
      closeModal={closeModal}
    />
  );
}

function Content() {
  const visible = useQuickAccessVisible();
  const sh = useShared();
  const [status, setStatus] = useState<Status | undefined>();
  const polling = useRef(false);
  const latest = useRef<Status | undefined>(undefined);

  const refresh = useCallback(async (full: boolean) => {
    if (polling.current) return;
    polling.current = true;
    try {
      const s = await getStatus(full || needsFull(latest.current));
      latest.current = s;
      if (s?.physical === "ansi" || s?.physical === "iso") update({ board: s.physical });   // kept while unplugged
      setStatus(s);
    } catch {
      setStatus({ ok: false, mode: "unknown", active_profile: null,
                  message: "No reply from the plugin. Close and reopen this menu." });
    } finally {
      polling.current = false;
    }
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
      update({ prog: r?.busy ? r.progress ?? null : null });
      if (jobEnded(r, shared.job)) refresh(true);
    }, () => {});
    poll();
    const t = setInterval(poll, PROGRESS_MS);
    return () => clearInterval(t);
  }, [visible, running, refresh]);

  const run = async (j: Job) => {
    if (shared.job) return;              // a second press while one runs does nothing
    update({ job: j, last: null, prog: null });
    let r: Result;
    try {
      r = asResult(await (j === "setup" ? setupCall(...setupArgs(shared.choice))
        : j === "reset" ? resetCall() : webHubCall()), j);
    } catch {
      r = asResult(null, j);
    }
    update({ job: null, prog: null, last: r, choice: choiceAfter(j, r.ok, shared.choice) });
    toaster.toast({ title: "Clipper Gamepad", body: r.message });
    await refresh(true);
  };

  const openChange = () => showModal(<ChangeDialog proposal={status?.proposal} />);
  const job = sh.job;
  const ready = canPress(status, job);
  const msg = messageLine(status, job, sh.last);
  const lays = sh.layouts;
  const [first, second] = lays?.layouts ?? [];
  const change = showDestination(status, job);
  const goes = change ? destinationLine(status, sh.choice, job) : "";
  const line = <div data-role="status">{statusLine(status, job, sh.choice, sh.last)}</div>;
  const wide = job === null && change && webHubNext(status, sh.last) !== null;
  const quiet = mainQuiet(status, sh.choice, job);
  const pv = progressView(sh.prog ?? status?.progress);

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
            <div style={TOP_TEXT}>
              {!wide && line}
              {goes && <div data-role="destination" style={{ marginTop: wide ? 0 : 4 }}>{goes}</div>}
            </div>
          }
          childrenLayout="inline" childrenContainerWidth="min" inlineWrap="keep-inline" bottomSeparator="none"
          focusable={!change || !ready}
        >
          {change && (
            <DialogButton disabled={!ready} onClick={openChange}
              style={{ minWidth: 0, width: "auto", padding: "0 12px", height: 32 }}>
              {CHANGE_LABEL}</DialogButton>
          )}
        </Field>
      </PanelSectionRow>
      <PanelSectionRow>
        {/* not a Field: Steam draws a bare svg inside one as an icon, 1em high (its CSS; seen in 0.3.1) */}
        <div style={{ padding: "4px 0" }}>
          {lays?.ok && first ? (
            <>
              <div data-role="layout-title" style={HEADING}>{first.title} layout</div>
              <Keyboard layout={first} board={boardOf(status?.physical, sh.board)} />
              <div data-role="legend" style={{ fontSize: 12, color: DIM, marginTop: 4, lineHeight: "15px" }}>
                {LEGEND.map((l, i) => <div key={i}>{l}</div>)}
              </div>
              {second && (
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
      {showControls(status, job) && (
        <PanelSectionRow>
          {/* quiet: faded and smaller, not recoloured, so Steam's own focus highlight still shows on it */}
          <div data-role="main-button" data-quiet={quiet} style={quiet ? { opacity: 0.7 } : undefined}>
            <ButtonItem
              layout="below"
              disabled={!ready}
              onClick={() => { needsChoice(status, shared.choice) ? openChange() : run("setup"); }}
            >
              <span style={quiet ? { fontSize: 12 } : undefined}>{buttonLabel(status, sh.choice, job)}</span>
            </ButtonItem>
          </div>
        </PanelSectionRow>
      )}
      {showWebHub(status, job) && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={!ready} onClick={() => run("webhub")}>{webHubLabel(job)}</ButtonItem>
        </PanelSectionRow>
      )}
      {running && (
        <PanelSectionRow>
          <Field label={pv.head} description={pv.text} bottomSeparator="none" focusable>
          </Field>
          <div data-role="bar" style={{ height: 6, background: "#ffffff1a", borderRadius: 3, overflow: "hidden" }}>
            <div style={{ width: `${Math.round(pv.done * 100)}%`, height: "100%", background: "#1a9fff",
                          transition: "width 0.3s" }} />
          </div>
        </PanelSectionRow>
      )}
      {msg && (
        <PanelSectionRow>
          <Field
            description={msg.warn
              ? <span style={{ color: "#ffc83d" }}><FaExclamationTriangle /> {msg.text}</span>
              : msg.text}
            bottomSeparator="none"
            focusable
          />
        </PanelSectionRow>
      )}
      {showReset(status, job) && (
        <PanelSectionRow>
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
