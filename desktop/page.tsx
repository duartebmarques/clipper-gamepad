// The desktop window's page: the Decky plugin's own panel (decky/src/index.tsx), unchanged. The window's title bar names
// the program, so the panel's title is not shown again.
import { createRoot } from "react-dom/client";
import type { ReactElement } from "react";
import plugin from "../decky/src/index";
import { ModalHost } from "./ui";

// A job's progress and its failure are kept in view on top (index.html, data-hold); when that ends, the page goes back to
// the top, where the result stands: in a low window it would be out of view.
const root = document.getElementById("root")!;
let held = false;
new MutationObserver(() => {
  const holds = root.querySelector("[data-hold=true]") !== null;
  if (held && !holds) scrollTo(0, 0);
  held = holds;
}).observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-hold"] });

const panel = (plugin as unknown as () => { content: ReactElement })();
createRoot(root).render(<>{panel.content}<ModalHost /></>);
