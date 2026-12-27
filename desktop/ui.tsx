// The @decky/ui components the panel uses, for mouse and keyboard, in the look of Steam's Quick Access menu: the desktop
// window (page.tsx) and the panel's preview (decky/preview/) show these; in Steam the plugin uses Steam's own.
import { CSSProperties, ReactElement, ReactNode, cloneElement, isValidElement, useEffect, useLayoutEffect, useRef,
         useState } from "react";

const sep = "1px solid #ffffff1a";
export const staticClasses = { Title: "title" };

export function PanelSection(p: { title?: string; children?: ReactNode }) {
  return (
    <div style={{ padding: "0 16px 8px" }}>
      {p.title && <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 1, color: "#b8bcbf",
                                textTransform: "uppercase", padding: "12px 0 4px" }}>{p.title}</div>}
      {p.children}
    </div>
  );
}
export function PanelSectionRow(p: { children?: ReactNode }) {
  return <div data-role="row">{p.children}</div>;
}

interface ItemProps { label?: ReactNode; description?: ReactNode; children?: ReactNode; icon?: ReactNode;
  bottomSeparator?: "standard" | "thick" | "none"; disabled?: boolean; layout?: string; indentLevel?: number;
  focusable?: boolean; highlightOnFocus?: boolean; onActivate?(e: unknown): void; onClick?(e: unknown): void;
  childrenLayout?: "below" | "inline"; childrenContainerWidth?: string; inlineWrap?: string; padding?: string }
const indent = (p: ItemProps) => ({ paddingLeft: (p.indentLevel ?? 0) * 16 });

export function Field(p: ItemProps) {
  return (
    <div data-role={p.onClick ? "row" : undefined} onClick={p.onClick}
      style={{ padding: p.padding === "compact" ? "4px 0" : "8px 0", ...indent(p),
               cursor: p.onClick ? "pointer" : undefined,
               borderBottom: p.bottomSeparator === "none" ? undefined : sep }}>
      <div style={p.childrenLayout === "inline" ? { display: "flex", alignItems: "center", gap: 8 } : undefined}>
        {p.label && <div style={{ color: "#dcdedf", fontSize: 15, display: "flex", gap: 6, alignItems: "center",
                                  flex: 1 }}>
          {p.icon && <span style={{ fontSize: 11, color: "#8b929a" }}>{p.icon}</span>}{p.label}</div>}
        {p.children && <div className="field-children">{p.children}</div>}
      </div>
      {p.description && <div style={{ color: "#8b929a", fontSize: 12, marginTop: 2 }}>{p.description}</div>}
    </div>
  );
}

export function ButtonItem(p: ItemProps & { onClick?(e: unknown): void }) {
  return (
    <div data-role="item-button" style={{ padding: "6px 0", ...indent(p) }}>
      <button disabled={p.disabled} onClick={(e) => p.onClick?.(e)}
        style={{ width: "100%", minHeight: 36, border: 0, borderRadius: 2, fontSize: 14,
                 background: p.disabled ? "#2a2f36" : "#3d4450", color: p.disabled ? "#6b717a" : "#fff" }}>
        {p.children}
      </button>
      {p.description && <div style={{ color: "#8b929a", fontSize: 12, marginTop: 2 }}>{p.description}</div>}
    </div>
  );
}

interface Opt { data: unknown; label: ReactNode }
// Like Steam's own Dropdown (steamui, read 2026-12-13): it keeps the shown option in its own state, sets it on a
// pick and then calls onChange(option, dropdown, event) with the option object of rgOptions (never a DOM event);
// it takes selectedOption again only when that prop changes. A handler that ignores the pick therefore leaves the
// list showing it while the panel acts on something else, as in Steam.
export function DropdownItem(p: ItemProps & { rgOptions: Opt[]; selectedOption: unknown;
  strDefaultLabel?: string; onChange?(o: Opt, dropdown: unknown, e: unknown): void }) {
  const find = (d: unknown) => p.rgOptions.find((o) => o.data === d);
  const [value, setValue] = useState<Opt | undefined>(find(p.selectedOption));
  const [prevSel, setPrevSel] = useState(p.selectedOption);
  if (prevSel !== p.selectedOption) { setPrevSel(p.selectedOption); setValue(find(p.selectedOption)); }
  const shown = value ? p.rgOptions.findIndex((o) => o.data === value.data) : -1;
  return (
    <div style={{ padding: "8px 0", ...indent(p), borderBottom: sep }}>
      <label style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <span style={{ color: "#dcdedf", fontSize: 15, flex: "none", minWidth: 72 }}>{p.label}</span>
        <select disabled={p.disabled} value={shown} data-label={String(p.label ?? "")}
          onChange={(e) => { const o = p.rgOptions[Number(e.target.value)]; setValue(o); p.onChange?.(o, null, e); }}
          style={{ minWidth: 0, flex: "0 1 auto", height: 32, background: "#3d4450", color: "#fff", border: 0, fontSize: 14,
                   padding: "0 4px" }}>
          {shown < 0 && <option value={-1}>{p.strDefaultLabel ?? ""}</option>}
          {p.rgOptions.map((o, i) => <option key={i} value={i}>{o.label as string}</option>)}
        </select>
      </label>
      {p.description && <div style={{ color: "#8b929a", fontSize: 12, marginTop: 2 }}>{p.description}</div>}
    </div>
  );
}

export function DialogButton(p: { children?: ReactNode; onClick?(e: unknown): void; disabled?: boolean;
  style?: CSSProperties }) {
  return <button disabled={p.disabled} onClick={(e) => p.onClick?.(e)}
    style={{ minHeight: 32, border: 0, borderRadius: 2, fontSize: 14, background: p.disabled ? "#2a2f36" : "#3d4450",
             color: p.disabled ? "#6b717a" : "#fff", ...p.style }}>{p.children}</button>;
}

let setModalNode: ((n: ReactNode) => void) | null = null;
/** The open dialog: the browser's own modal <dialog> (keeps the focus inside, gives it back, Escape closes). */
function Modal({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return <dialog ref={ref} data-role="modal" aria-labelledby="modal-title" onCancel={() => setModalNode?.(null)}
    style={{ border: 0, padding: 0, background: "none", boxSizing: "border-box", width: 440,
             maxWidth: "calc(100% - 32px)" }}>{children}</dialog>;
}
export function ModalHost() {
  const [node, setNode] = useState<ReactNode>(null);
  useEffect(() => { setModalNode = setNode; return () => { setModalNode = null; }; }, []);
  return node ? <Modal>{node}</Modal> : null;
}
export function showModal(n: ReactNode) {
  const close = () => setModalNode?.(null);
  setModalNode?.(isValidElement(n) ? cloneElement(n as ReactElement<{ closeModal?: () => void }>, { closeModal: close }) : n);
  return { Close: () => setModalNode?.(null), Update: (m: ReactNode) => setModalNode?.(m),
           ClosedPromise: Promise.resolve() };
}
export function ConfirmModal(p: { strTitle?: ReactNode; strDescription?: ReactNode; strOKButtonText?: ReactNode;
  onOK?(): void; onCancel?(): void; closeModal?(): void; bOKDisabled?: boolean }) {
  const close = () => (p.closeModal ?? (() => setModalNode?.(null)))();
  const btn = { flex: 1, height: 40, padding: 0, border: 0, borderRadius: 2, fontSize: 15, color: "#fff" };
  const ok = p.bOKDisabled ? { background: "#2a2f36", color: "#6b717a" } : { background: "#1a73cf" };
  return (
    <div style={{ background: "#23262e", padding: 24, borderRadius: 4 }}>
      <div id="modal-title" style={{ fontSize: 22, color: "#fff", marginBottom: 12 }}>{p.strTitle}</div>
      <div style={{ fontSize: 15, color: "#b8bcbf", marginBottom: 24 }}>{p.strDescription}</div>
      <div style={{ display: "flex", gap: 12 }}>
        <button data-role="ok" disabled={p.bOKDisabled} style={{ ...btn, ...ok }}
          onClick={() => { close(); p.onOK?.(); }}>
          {p.strOKButtonText ?? "Confirm"}</button>
        <button style={{ ...btn, background: "#3d4450" }} onClick={() => { close(); p.onCancel?.(); }}>Cancel</button>
      </div>
    </div>
  );
}
