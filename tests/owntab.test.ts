// Own QAM tab (job 970): never registered with Decky, added to Steam's strip by key, exactly once.
// Run: python3 tests/test_owntab.py. The fake hook carries Decky 3.3.0's real TabsHook.render logic (read on Ryan's Deck).
import { TAB_ID, installOwnTab, ownTabSupported, setOwnTabWanted } from "./owntab.ts";

const store: Record<string, string> = {};
(globalThis as any).window = {}; // no Decky: the hook is missing
(globalThis as any).localStorage = { getItem: (k: string) => store[k] ?? null, setItem: (k: string, v: string) => (store[k] = v) };

let pass = 0, total = 0;
const check = (name: string, ok: boolean) => { total++; if (ok) pass++; console.log((ok ? "ok   " : "FAIL ") + name); };

function deckyHook() {
  return {
    tabs: [{ id: 999 }] as { id: number }[],
    add(t: { id: number }) { this.tabs.push(t); },
    removeById(id: number) { this.tabs = this.tabs.filter((t) => t.id !== id); },
    render(existing: any[], _visible: boolean) {
      const n = existing.reduce((p: number, c: any) => (c.decky ? p + 1 : p), 0);
      if (n == this.tabs.length) return;
      for (const t of this.tabs) existing.push({ key: t.id, decky: true });
    },
  } as any;
}
const strip = () => [0, 3, 4, 5, 7, 6].map((k) => ({ key: k }));
const deckyIcons = (s: any[]) => s.filter((t) => t.decky).length;
const claudeIcons = (s: any[]) => s.filter((t) => t.key === TAB_ID).length;

{ // the old way (Decky's add after the QAM rendered) reproduces #1014
  const d = deckyHook(); const s = strip();
  d.render(s, true); d.add({ id: TAB_ID });
  for (let i = 0; i < 20; i++) d.render(s, true);
  check("old way (add after render) duplicates Decky's icon: #1014 reproduced", deckyIcons(s) > 2);
}
{ // the new way, plugin loads after the QAM already rendered (Ryan's case)
  const d = deckyHook(); const s = strip();
  d.render(s, true);
  const rm = installOwnTab("c", "i", d);
  for (let i = 0; i < 20; i++) d.render(s, true);
  check("20 renders -> exactly 1 Decky + 1 Claude", deckyIcons(s) === 1 && claudeIcons(s) === 1);
  check("Decky's list untouched (no add)", d.tabs.length === 1);
  check("Steam's own 6 tabs kept", s.length === 8);
  installOwnTab("c", "i", d); installOwnTab("c", "i", d); // plugin reloads: one wrapper, no second icon
  for (let i = 0; i < 20; i++) d.render(s, true);
  check("after 2 reloads + 20 renders still 1 + 1", deckyIcons(s) === 1 && claudeIcons(s) === 1);
  rm();
  check("unload removes Claude at once", claudeIcons(s) === 0);
  d.render(s, true);
  check("after unload + render: 1 Decky, 0 Claude", deckyIcons(s) === 1 && claudeIcons(s) === 0 && s.length === 7);
}
{ // fresh strip arrays each render (Steam may rebuild it)
  const d = deckyHook();
  installOwnTab("c", "i", d);
  let ok = true;
  for (let i = 0; i < 20; i++) { const s = strip(); d.render(s, true); ok = ok && deckyIcons(s) === 1 && claudeIcons(s) === 1; }
  check("fresh array each render -> 1 + 1 every time", ok);
}
{ // beta.1/beta.2 leftover: our id in Decky's list gets taken out
  const d = deckyHook(); d.tabs.push({ id: TAB_ID });
  installOwnTab("c", "i", d);
  check("leftover registration removed from Decky's list", d.tabs.length === 1);
}
{
  setOwnTabWanted(false);
  const d = deckyHook(); const s = strip();
  installOwnTab("c", "i", d); d.render(s, true);
  check("toggle off -> no Claude icon", claudeIcons(s) === 0 && deckyIcons(s) === 1);
  setOwnTabWanted(true);
}
check("no hook -> unsupported, no throw", !ownTabSupported(undefined) && typeof installOwnTab("c", "i", undefined) === "function");
console.log(`${pass}/${total}`);
process.exit(pass === total ? 0 : 1);
