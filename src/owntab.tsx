// Claude's own Quick Access tab (job 970). Ryan 2026-12-04 12:51 AM: "can I have its own Claude icon on the quick
// access menu?" 1:44 AM: "it duplicated the Decky and Claude icon a bunch" -> fix the cause, not a restart.
//
// Cause (Decky 3.3.0 TabsHook.render, read on Ryan's Deck): Decky appends ALL of its tabs to Steam's strip again
// whenever the strip's count of `decky` entries != its own list length. Adding a tab through TabsHook.add after the
// QAM has rendered makes those counts differ, so every render re-appends Decky's tab and ours (decky-loader #1014).
// So we never touch Decky's list. One guarded wrapper around render puts OUR entry into the strip array only when no
// entry with our key is there (check by key, never re-added), with no `decky` flag, so Decky's count check always
// matches and its own fast path runs. Same idea as decky-claude PR #11 (wrap render, avoid add/removeById).
import type { ReactNode } from "react";

export const TAB_ID = 0x434c41; // "CLA"
const KEY = "claude-deck.ownTab";

export type TabsHook = {
  tabs?: { id: number | string }[];
  render?: (existing: any[], visible: boolean) => unknown;
  removeById?: (id: number) => void;
  [k: string]: any;
};

type State = { content: ReactNode; icon: ReactNode; on: boolean; last: any[] | null };

const hook = (): TabsHook | undefined => (window as any).__TABS_HOOK_INSTANCE;

export function ownTabSupported(h: TabsHook | undefined = hook()): boolean {
  return !!h && typeof h.render === "function";
}

export function ownTabWanted(): boolean {
  try {
    return localStorage.getItem(KEY) !== "off"; // default ON (Ryan's ask)
  } catch {
    return true;
  }
}

export function setOwnTabWanted(on: boolean) {
  try {
    localStorage.setItem(KEY, on ? "on" : "off");
  } catch {
    /* storage off: the choice lasts until reload */
  }
}

function dropOurs(arr: any[] | null) {
  if (!Array.isArray(arr)) return;
  for (let i = arr.length - 1; i >= 0; i--) if (arr[i]?.key === TAB_ID) arr.splice(i, 1);
}

/** Wrap TabsHook.render once (a reload reuses the wrapper and only swaps the state). */
function ensureWrapped(h: TabsHook): State {
  if (!h.__claudeTab) {
    const orig = h.render!;
    const st: State = { content: null, icon: null, on: false, last: null };
    h.__claudeTab = st;
    h.render = function (existing: any[], visible: boolean) {
      const r = orig.call(this, existing, visible);
      if (!Array.isArray(existing)) return r;
      const s: State = h.__claudeTab;
      s.last = existing;
      const at = existing.findIndex((t) => t?.key === TAB_ID);
      if (!s.on) {
        if (at >= 0) dropOurs(existing);
      } else if (at < 0) {
        existing.push({ key: TAB_ID, title: null, tab: s.icon, panel: s.content, initialVisibility: visible });
      } else if (existing.findIndex((t, i) => i > at && t?.key === TAB_ID) >= 0) {
        dropOurs(existing); // more than one (should not happen): back to exactly one
        existing.push({ key: TAB_ID, title: null, tab: s.icon, panel: s.content, initialVisibility: visible });
      }
      return r;
    };
  }
  return h.__claudeTab;
}

/** Show our tab (if wanted) in Steam's strip without registering it with Decky. Returns the remover. */
export function installOwnTab(content: ReactNode, icon: ReactNode, h: TabsHook | undefined = hook()): () => void {
  if (!ownTabSupported(h)) return () => {};
  // beta.1/beta.2 registered through Decky's list: take that out so Decky's counts are its own again
  if (typeof h!.removeById === "function") h!.removeById(TAB_ID);
  const st = ensureWrapped(h!);
  st.content = content;
  st.icon = icon;
  st.on = ownTabWanted();
  return () => {
    st.on = false;
    dropOurs(st.last);
  };
}
