// Own QAM tab idempotence (job 970). Run: python3 tests/test_owntab.py (copies src/owntab.tsx to .ts, node strips types).
import { TAB_ID, installOwnTab, ownTabSupported, setOwnTabWanted } from "./owntab.ts";

const store: Record<string, string> = {};
(globalThis as any).window = {}; // no Decky: the hook is missing
(globalThis as any).localStorage = { getItem: (k: string) => store[k] ?? null, setItem: (k: string, v: string) => (store[k] = v) };

function fakeHook() {
  const tabs: { id: number }[] = [{ id: 1 }, { id: 2 }];
  return { tabs, add: (t: { id: number }) => tabs.push({ id: t.id }), removeById: (id: number) => {
    const i = tabs.findIndex((t) => t.id === id);
    if (i >= 0) tabs.splice(i, 1);
  } };
}
let pass = 0, total = 0;
const check = (name: string, ok: boolean) => { total++; if (ok) pass++; console.log((ok ? "ok   " : "FAIL ") + name); };
const ours = (h: ReturnType<typeof fakeHook>) => h.tabs.filter((t) => t.id === TAB_ID).length;

let h = fakeHook();
const rm = installOwnTab("c", "i", h);
check("adds one tab", ours(h) === 1);
for (let i = 0; i < 20; i++) installOwnTab("c", "i", h); // 20 reloads
check("20 reloads still one tab", ours(h) === 1);
h.tabs.push({ id: TAB_ID }, { id: TAB_ID }); // leftovers / duplicates from a bad reload
installOwnTab("c", "i", h);
check("leftover duplicates cleared to one", ours(h) === 1);
rm();
check("unload removes it", ours(h) === 0);
check("other tabs untouched", h.tabs.length === 2);
setOwnTabWanted(false);
h = fakeHook();
installOwnTab("c", "i", h);
check("toggle off -> no tab", ours(h) === 0);
setOwnTabWanted(true);
check("no hook -> unsupported, no throw", !ownTabSupported(undefined) && typeof installOwnTab("c", "i", undefined) === "function");
check("hook without removeById -> unsupported", !ownTabSupported({ add: () => {} } as any));
// Decky 3.3.0's real TabsHook.render logic (read on Ryan's Deck): the #1014 growth, with and without our patch.
function deckyHook() {
  return {
    tabs: [{ id: 999 }] as { id: number }[],
    add(t: { id: number }) { this.tabs.push(t); },
    removeById(id: number) { this.tabs = this.tabs.filter((t) => t.id !== id); },
    render(existing: any[], _visible: boolean) {
      const n = existing.reduce((p, c) => (c.decky ? p + 1 : p), 0);
      if (n == this.tabs.length) return;
      for (const t of this.tabs) existing.push({ key: t.id, decky: true });
    },
  };
}
const strip = () => [{ key: "notifications" }, { key: "settings" }];
const icons = (s: any[]) => s.filter((t) => t.decky).length;
{
  const d = deckyHook();
  const s = strip();
  d.render(s, true); // QAM rendered once with Decky's tab
  d.add({ id: TAB_ID }); // a plugin adds its tab after that (what we did)
  for (let i = 0; i < 20; i++) d.render(s, true);
  check("unpatched Decky render grows the strip (#1014 reproduced)", icons(s) > 2);
}
{
  const d = deckyHook();
  const s = strip();
  d.render(s, true);
  const rm = installOwnTab("c", "i", d as any);
  for (let i = 0; i < 20; i++) d.render(s, true);
  check("patched: 20 renders -> exactly Decky + Claude", icons(s) === 2 && s.length === 4);
  rm();
  d.render(s, true);
  check("after unload: only Decky's tab", icons(s) === 1 && s.length === 3);
}
console.log(`${pass}/${total}`);
process.exit(pass === total ? 0 : 1);
