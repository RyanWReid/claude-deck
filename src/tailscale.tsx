import { addEventListener, callable, removeEventListener } from "@decky/api";
import { DialogButton, Focusable } from "@decky/ui";
import { useEffect, useState } from "react";
import { ghostBtn, primaryBtn } from "./asks";
import { qrDataUrl } from "./signin";
import { v } from "./theme";

/** v2 (job 968): Tailscale status row in the panel + a "Tailscale" entry in the Steam Library that toggles it.
 *  Ryan 2026-12-03 11:57 PM: "put tailscale as an app in apps on library". */

export interface TsState {
  state: string; // Running | Stopped | NeedsLogin | NeedsMachineAuth | Starting | NoState | Gone | Missing
  label: string;
  ips: string[];
  auth_url: string;
  userspace: boolean;
  host: string;
  box_ok?: boolean | null;
  toggle?: string;
  shortcut?: number;
  error?: string;
}

const tailscaleStatus = callable<[], TsState>("tailscale_status");
const tailscaleSet = callable<[up: boolean], TsState>("tailscale_set");

let ts: TsState | null = null;
const subs = new Set<() => void>();
const changed = () => subs.forEach((f) => f());

export function setTailscale(s: TsState | null | undefined) {
  if (s && s.state) {
    ts = s;
    changed();
  }
}

function useTs() {
  const [, tick] = useState(0);
  useEffect(() => {
    const f = () => tick((n) => n + 1);
    subs.add(f);
    return () => void subs.delete(f);
  }, []);
  return ts;
}

const SHORTCUT_KEY = "claude-deck:tailscale-appid";
const rememberShortcut = callable<[appid: number], boolean>("tailscale_shortcut");
let adding = false;

/** Add the Library entry once. The backend's state file remembers it (localStorage is a second guard), so
 *  Ryan deleting it later is respected: it's never added again. */
async function ensureShortcut(s: TsState) {
  const exe = s.toggle;
  if (!exe || s.shortcut || adding || localStorage.getItem(SHORTCUT_KEY)) return;
  adding = true;
  const quoted = `"${exe}"`;
  const dir = `"${exe.slice(0, exe.lastIndexOf("/"))}"`;
  try {
    const appId: number = await SteamClient.Apps.AddShortcut("Tailscale", quoted, dir, "");
    if (!appId) return;
    // AddShortcut's argument order has changed across Steam clients: set every field explicitly.
    SteamClient.Apps.SetShortcutName(appId, "Tailscale");
    SteamClient.Apps.SetShortcutExe(appId, quoted);
    SteamClient.Apps.SetShortcutStartDir(appId, dir);
    SteamClient.Apps.SetShortcutLaunchOptions(appId, "");
    localStorage.setItem(SHORTCUT_KEY, String(appId));
    await rememberShortcut(appId);
  } catch (e) {
    console.warn("Claude: couldn't add the Tailscale shortcut", e);
  }
}

/** Listen for status changes and add the Library entry (once the backend tells us where the toggle lives). */
export function installTailscale(): () => void {
  const l = addEventListener<[TsState]>("claude_tailscale", (s) => setTailscale(s));
  let alive = true;
  const first = (tries: number) =>
    tailscaleStatus()
      .then((s) => {
        setTailscale(s);
        if (alive && s.state !== "Missing") ensureShortcut(s);
      })
      .catch(() => tries > 0 && setTimeout(() => first(tries - 1), 2000));
  first(5);
  return () => {
    alive = false;
    removeEventListener("claude_tailscale", l);
  };
}

/** One full-width row: status dot + "Tailscale · Connected" + one button; the sign-in QR when it needs one. */
/** where="top" shows only while the box can't be reached (sign-in, off, stuck); "bottom" only once connected. */
export function TailscaleRow({ where }: { where: "top" | "bottom" }) {
  const s = useTs();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!s || s.state === "Missing") return null;
  const on = s.state === "Running";
  if ((where === "bottom") !== on) return null;
  const login = s.state === "NeedsLogin";
  const dot = on ? (s.box_ok === false ? v("warn") : v("ok")) : login ? v("accent") : v("faint");
  const sub = on
    ? s.box_ok === false
      ? "Box not answering"
      : s.box_ok
        ? "Box reachable"
        : (s.ips[0] ?? "")
    : login
      ? "Scan the code with your phone and sign in"
      : s.state === "Gone"
        ? "Tailscale isn't running"
        : s.state === "Hung"
          ? "It stopped answering. Restarting it usually fixes this."
          : "";
  const qr = login && s.auth_url ? qrDataUrl(s.auth_url) : null;
  const act = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await tailscaleSet(!on);
      setTailscale(r);
      setErr(r.error ?? null);
    } catch (e) {
      setErr(String(e));
    }
    setBusy(false);
  };
  const btn = on ? "Disconnect" : login ? (s.auth_url ? "New sign-in code" : "Get sign-in code") : s.state === "Hung" ? "Restart Tailscale" : "Connect";
  return (
    <Focusable style={{ display: "flex", flexDirection: "column", gap: "8px", width: "100%", boxSizing: "border-box", padding: "10px 12px", borderRadius: v("r"), background: v("surface") }}>
      <div style={{ display: "flex", alignItems: "center", gap: "10px", minHeight: "24px" }}>
        <span style={{ width: "8px", height: "8px", borderRadius: "4px", background: dot, flexShrink: 0 }} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 600, fontSize: "14px" }}>Tailscale · {s.label}</div>
          {sub && <div style={{ fontSize: "11.5px", color: v("dim"), whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{sub}</div>}
        </div>
      </div>
      {qr && (
        <img src={qr} style={{ width: "150px", height: "150px", alignSelf: "center", background: "#fff", borderRadius: "8px", padding: "4px", imageRendering: "pixelated" }} />
      )}
      <DialogButton className="cd-btn" style={{ ...(login ? primaryBtn : ghostBtn), width: "100%", height: "44px", justifyContent: "center" }} disabled={busy} onClick={act}>
        {busy ? (on ? "Disconnecting…" : "Connecting…") : btn}
      </DialogButton>
      {err && <div style={{ fontSize: "12px", color: v("warn") }}>{err}</div>}
    </Focusable>
  );
}

/** True once Tailscale is connected (the box rows need it). */
export function useTailscaleOn(): boolean {
  return useTs()?.state === "Running";
}
