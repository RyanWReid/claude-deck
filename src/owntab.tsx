// Claude's own Quick Access tab (job 970). Ryan 2026-12-04 12:51 AM: "I usually always go to Claude... can I have
// its own Claude icon on the quick access menu?" Pattern: Decky's internal TabsHook (window.__TABS_HOOK_INSTANCE),
// as in mazillka/deckyhub-plugin PR #141: removeById before add, removeById on unload. The hook is undocumented,
// so every call is feature-detected; without it nothing changes and Claude stays under the Decky tab.
// decky-loader #1014 (tab icons duplicate per QAM open/close) is checked on the real Deck: tests/owntab.test.ts
// covers idempotence here, scripts/qamcount.py counts tabs on the Deck after 20 open/close cycles.
import type { ReactNode } from "react";

export const TAB_ID = 0x434c41; // "CLA"
const KEY = "claude-deck.ownTab";

export type TabsHook = {
  add?: (tab: { id: number; title: ReactNode; content: ReactNode; icon: ReactNode }) => void;
  removeById?: (id: number) => void;
  tabs?: { id: number | string }[];
};

const hook = (): TabsHook | undefined => (window as any).__TABS_HOOK_INSTANCE;

export function ownTabSupported(h: TabsHook | undefined = hook()): boolean {
  return !!h && typeof h.add === "function" && typeof h.removeById === "function";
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
    /* private storage off: the choice lasts until reload */
  }
}

/** Remove every copy of our tab (leftovers from a reload or a duplicate), then add one. Returns the remover. */
export function installOwnTab(content: ReactNode, icon: ReactNode, h: TabsHook | undefined = hook()): () => void {
  if (!ownTabSupported(h)) return () => {};
  const clear = () => {
    for (let i = 0; i < 5; i++) {
      h!.removeById!(TAB_ID);
      if (!h!.tabs || !h!.tabs.some((t) => t.id === TAB_ID)) break;
    }
  };
  clear();
  if (ownTabWanted()) h!.add!({ id: TAB_ID, title: null, content, icon });
  return clear;
}
