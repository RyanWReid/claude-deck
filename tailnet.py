"""Tailscale on the Deck (v2): status, connect/disconnect, the Library toggle, and the proxy the box needs.

The Deck runs Tailscale in userspace (no root, no TUN): tailscaled is a user unit started with
--tun=userspace-networking --socks5-server=localhost:1055 --outbound-http-proxy-listen=localhost:1055.
So nothing on the Deck can reach a tailnet name directly: the system resolver doesn't know MagicDNS and
there is no tailscale0 interface. Traffic to the box has to go through tailscaled's local proxy.
Claude Code's HTTP MCP client honours HTTPS_PROXY / NO_PROXY (checked 2026-12-04 with a logging CONNECT
proxy: the box MCP went through it, Anthropic traffic in NO_PROXY did not).

No decky import here so the tests run on the box.
"""
import json
import os
import ssl
import urllib.error
import urllib.request

PROXY = "http://127.0.0.1:1055"
# Claude's own traffic never depends on tailscaled; everything else (the box, web fetches) may use it.
NO_PROXY = ".anthropic.com,.claude.ai,.claude.com,anthropic.com,claude.ai,localhost,127.0.0.1,::1"

# States that mean something; Hung / Gone / Starting / NoState never flip the proxy on their own.
SETTLED = ("Running", "Stopped", "NeedsLogin", "NeedsMachineAuth")

LABELS = {
    "Running": "Connected",
    "Stopped": "Off",
    "NeedsLogin": "Needs sign-in",
    "NeedsMachineAuth": "Waiting for approval",
    "Starting": "Connecting",
    "NoState": "Starting",
    "Gone": "Not running",
    "Missing": "Not installed",
    "Hung": "Not answering",
}


def paths(home):
    base = os.path.join(home, ".local")
    return {
        "bin": os.path.join(base, "bin/tailscale"),
        "sock": os.path.join(base, "share/tailscale/tailscaled.sock"),
        "toggle": os.path.join(base, "share/claude-deck/tailscale-toggle.sh"),
        "event": os.path.join(home, ".cache/claude-deck/tailscale-event.json"),
    }


def cmd(home, *args):
    p = paths(home)
    return [p["bin"], "--socket=" + p["sock"], *args]


def _empty(state, health=()):
    return {"state": state, "label": LABELS[state], "ips": [], "auth_url": "", "userspace": True,
            "health": list(health), "host": ""}


def parse_status(text, rc=0):
    """`tailscale status --json` output -> the few things the panel and caption show."""
    if rc == 127:
        return _empty("Missing")
    if rc == 124:  # `status` hung: tailscaled is stuck (Ryan's Deck, Nov 30 to Dec 4); a restart fixes it
        return _empty("Hung")
    try:
        d = json.loads(text or "")
    except ValueError:
        # tailscaled not running: the CLI prints "failed to connect to local tailscaled" and exits 1
        return _empty("Gone", [(text or "").strip()[:200]] if (text or "").strip() else [])
    state = d.get("BackendState") or "NoState"
    self_ = d.get("Self") or {}
    ips = d.get("TailscaleIPs") or self_.get("TailscaleIPs") or []
    return {
        "state": state,
        "label": LABELS.get(state, state),
        "ips": list(ips),
        "auth_url": d.get("AuthURL") or "",
        "userspace": d.get("TUN") is False,
        "health": list(d.get("Health") or [])[:3],
        "host": (self_.get("DNSName") or "").rstrip(".") or self_.get("HostName", ""),
    }


def caption(st, box=None, restarted=False):
    """One line for the over-game caption after the Library toggle runs."""
    s = st.get("state")
    if s == "Running":
        tail = {True: " · box reachable", False: " · box not answering"}.get(box, "")
        return ("Tailscale was stuck, restarted it. Connected" if restarted else "Tailscale: connected") + tail
    if s == "Hung":
        return "Tailscale isn't answering. Run the Tailscale entry again to restart it."
    if s == "NeedsLogin":
        return "Tailscale: needs sign-in. Open Claude in the side menu for the QR code."
    return "Tailscale: " + st.get("label", str(s)).lower()


def proxy_env(st):
    """Env for the Claude process: route through tailscaled only when it is up and in userspace mode."""
    if st.get("state") == "Running" and st.get("userspace"):
        return {"HTTPS_PROXY": PROXY, "https_proxy": PROXY, "NO_PROXY": NO_PROXY, "no_proxy": NO_PROXY}
    return {}


def opener(st, ctx=None):
    """urllib opener for calls to the box (proxy when userspace and connected, else no proxy at all)."""
    proxies = {"https": PROXY, "http": PROXY} if proxy_env(st) else {}
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx or ssl.create_default_context()),
                                       urllib.request.ProxyHandler(proxies))


def box_reachable(box_url, st, ctx=None, timeout=5):
    """True if the box answers and knows us (GET /deck/turn -> 405), False otherwise, None when not connected."""
    if st.get("state") != "Running":
        return None
    try:
        opener(st, ctx).open(box_url + "/deck/turn", timeout=timeout)
        return True
    except urllib.error.HTTPError as e:
        return e.code == 405
    except Exception:  # noqa: BLE001
        return False


TOGGLE = """#!/bin/sh
# Claude Deck: Tailscale on/off from the Steam Library (written by the Claude plugin; safe to delete).
unset LD_LIBRARY_PATH LD_PRELOAD  # Steam's runtime libraries can break plain binaries
TS="$HOME/.local/bin/tailscale --socket=$HOME/.local/share/tailscale/tailscaled.sock"
EVENT="$HOME/.cache/claude-deck/tailscale-event.json"
mkdir -p "$(dirname "$EVENT")"
st() { timeout 5 $TS status --json 2>/dev/null; }
restart() { systemctl --user restart tailscaled.service 2>/dev/null; restarted=1; }
wait_up() { out=""; i=0; while [ $i -lt 20 ]; do out=$(st) && [ -n "$out" ] && return 0; sleep 0.5; i=$((i+1)); done; return 1; }
restarted=0
systemctl --user start tailscaled.service 2>/dev/null
out=$(st)
# A status that hangs means tailscaled is stuck (Ryan's Deck, Nov 30 to Dec 4): restart it.
if [ $? -eq 124 ]; then restart; fi
[ -n "$out" ] || wait_up
state=$(printf '%s' "$out" | sed -n 's/.*"BackendState": *"\\([A-Za-z]*\\)".*/\\1/p' | head -n1)
if [ "$restarted" = 1 ] && [ "$state" = "Running" ]; then
  did=restart  # the restart was the fix; don't turn it off again
elif [ "$state" = "Running" ]; then
  timeout 10 $TS down >/dev/null 2>&1; [ $? -eq 124 ] && restart; did=down
else
  timeout 15 $TS up >/dev/null 2>&1
  if [ $? -eq 124 ] && [ "$restarted" = 0 ] && [ "$state" != "NeedsLogin" ]; then restart; wait_up; timeout 15 $TS up >/dev/null 2>&1; fi
  did=up
fi
printf '{"did":"%s","restarted":%s,"t":%s}\\n' "$did" "$restarted" "$(date +%s)" > "$EVENT.tmp" && mv "$EVENT.tmp" "$EVENT"
"""


def write_toggle(home):
    p = paths(home)["toggle"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        with open(p) as f:
            if f.read() == TOGGLE:
                return p
    except OSError:
        pass
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        f.write(TOGGLE)
    os.chmod(tmp, 0o755)
    os.replace(tmp, p)
    return p


# --- the box's tools, straight from the panel (no Claude turn) -------------------------------
def call_tool(box_url, name, args, st, ctx=None, timeout=8):
    """One stateless MCP tools/call to the box (deckmcp runs stateless + JSON responses). Returns the text."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": args or {}}}).encode()
    req = urllib.request.Request(box_url + "/mcp", data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with opener(st, ctx).open(req, timeout=timeout) as r:
        d = json.loads(r.read().decode())
    if "error" in d:
        raise RuntimeError(str(d["error"].get("message", d["error"]))[:200])
    return "\n".join(c.get("text", "") for c in d.get("result", {}).get("content", []) if c.get("type", "text") == "text")


def parse_needs(text, limit=3):
    """needs_list text -> {count, items: [{key, kind, title}]} (first `limit` items, in the box's order)."""
    import re
    m = re.search(r"(\d+) for Ryan", text or "")
    items = []
    for line in (text or "").splitlines():
        mm = re.match(r"key=(\S+) \[([a-z-]+)\] (.+)", line.strip())
        if mm:
            items.append({"key": mm.group(1), "kind": mm.group(2), "title": mm.group(3)[:90]})
    count = int(m.group(1)) if m else len(items)
    return {"count": count, "items": items[:limit]}


def parse_box_jobs(text):
    """box_status JSON ({"running_count": 1, "running": [...]}) -> {count, titles}, or None."""
    try:
        d = json.loads(text or "")
    except ValueError:
        return None
    if not isinstance(d, dict) or "running_count" not in d:
        return None
    titles = [str(r.get("title", ""))[:60] for r in (d.get("running") or [])[:3]]
    return {"count": int(d.get("running_count") or 0), "titles": titles}
