// The parts of @decky/api the panel uses, in the desktop window: a call goes through preload.js to bridge.py, which runs
// the plugin's own backend. The panel's preview (decky/preview/) answers window.clipper.call itself.
import { useSyncExternalStore } from "react";

declare global { interface Window { clipper: { call(method: string, args: unknown[]): Promise<unknown> } } }

export const callable = <A extends unknown[], R>(method: string) =>
  (...args: A) => window.clipper.call(method, args) as Promise<R>;
export const definePlugin = <T,>(fn: T) => fn;
/** False while the window is hidden or minimized: the panel then leaves the keyboard alone, as in Steam's closed menu. */
export const useQuickAccessVisible = () => useSyncExternalStore(onVisibility, () => !document.hidden);
const onVisibility = (changed: () => void) => {
  document.addEventListener("visibilitychange", changed);
  return () => document.removeEventListener("visibilitychange", changed);
};
export const toaster = { toast: (_t: unknown) => {} };      // the panel's own message line says the same
