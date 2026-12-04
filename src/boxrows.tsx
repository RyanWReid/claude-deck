import { addEventListener, callable, removeEventListener } from "@decky/api";
import { DialogButton, Focusable } from "@decky/ui";
import { useEffect, useState } from "react";
import { v } from "./theme";

/** v2 (job 968): the box's Needs you and running jobs as full-width panel rows (spec section 7 order:
 *  last answer, Needs you, jobs, chats, Tailscale, settings). Polled by the backend every 60 s on the tailnet. */

export interface Glance {
  needs?: { count: number; items: { key: string; kind: string; title: string }[] };
  jobs?: { count: number; titles: string[] } | null;
}

const boxGlance = callable<[], Glance>("box_glance");
let glance: Glance = {};
const subs = new Set<() => void>();

export function setGlance(g: Glance | null | undefined) {
  glance = g ?? {};
  subs.forEach((f) => f());
}

function useGlance() {
  const [, tick] = useState(0);
  useEffect(() => {
    const f = () => tick((n) => n + 1);
    subs.add(f);
    return () => void subs.delete(f);
  }, []);
  return glance;
}

export function installGlance(): () => void {
  const l = addEventListener<[Glance]>("claude_glance", (g) => setGlance(g));
  return () => removeEventListener("claude_glance", l);
}

export const refreshGlance = () => boxGlance().then((g) => g && Object.keys(g).length && setGlance(g)).catch(() => {});

const row = {
  width: "100%",
  boxSizing: "border-box" as const,
  minHeight: "44px",
  display: "flex",
  alignItems: "center",
  gap: "10px",
  padding: "8px 12px",
  borderRadius: v("r"),
  background: v("surface"),
  textAlign: "left" as const,
};

/** Needs you · N, then the top three; A on one asks Claude about it (box writes still go through consent). */
export function NeedsRow({ ask, offline }: { ask: (text: string) => void; offline: boolean }) {
  const g = useGlance();
  if (offline)
    return (
      <div style={{ ...row, color: v("dim"), border: `1px dashed ${v("faint")}`, background: "transparent" }}>
        <b>Needs you</b>
        <span style={{ fontSize: "12px" }}>· box offline, Tailscale is above</span>
      </div>
    );
  const n = g.needs;
  if (!n) return null;
  return (
    <Focusable style={{ display: "flex", flexDirection: "column", gap: "6px", width: "100%" }}>
      <div style={{ fontWeight: 600, fontSize: "14px", padding: "2px 2px" }}>Needs you · {n.count}</div>
      {n.items.map((it) => (
        <DialogButton
          key={it.key}
          className="cd-btn"
          style={{ ...row, fontSize: "13px" }}
          onClick={() => ask(`Needs you item ${it.key} ("${it.title}"): in two sentences, what does it need from me and what would you pick?`)}
        >
          <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.title}</span>
          <span style={{ fontSize: "11px", color: v("dim") }}>{it.kind}</span>
        </DialogButton>
      ))}
    </Focusable>
  );
}

/** One line under Needs you: what the box is running right now. */
export function BoxJobsRow() {
  const g = useGlance();
  const j = g.jobs;
  if (!j) return null;
  return (
    <div style={{ ...row, flexDirection: "column", alignItems: "stretch", gap: "2px" }}>
      <div style={{ fontWeight: 600, fontSize: "14px" }}>Box jobs · {j.count ? `${j.count} running` : "none running"}</div>
      {j.titles.slice(0, 2).map((t, i) => (
        <div key={i} style={{ fontSize: "11.5px", color: v("dim"), overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {t}
        </div>
      ))}
    </div>
  );
}

/** Chats: opens the same chat history as the full-screen chat page. */
export function ChatsRow({ open, onNew }: { open: () => void; onNew?: () => void }) {
  return (
    <Focusable style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
      {onNew && (
        <DialogButton className="cd-btn" style={{ ...row, justifyContent: "space-between", fontWeight: 600 }} onClick={onNew}>
          <span>New chat</span>
          <span style={{ color: v("dim") }}>+</span>
        </DialogButton>
      )}
      <DialogButton className="cd-btn" style={{ ...row, justifyContent: "space-between", fontWeight: 600 }} onClick={open}>
        <span>Chats</span>
        <span style={{ color: v("dim") }}>›</span>
      </DialogButton>
    </Focusable>
  );
}
