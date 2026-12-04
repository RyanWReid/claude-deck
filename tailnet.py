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

LABELS = {
    "Running": "Connected",
    "Stopped": "Off",
    "NeedsLogin": "Needs sign-in",
    "NeedsMachineAuth": "Waiting for approval",
    "Starting": "Connecting",
    "NoState": "Starting",
    "Gone": "Not running",
    "Missing": "Not installed",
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


def caption(st, box=None):
    """One line for the over-game caption after the Library toggle runs."""
    s = st.get("state")
    if s == "Running":
        tail = {True: " · box reachable", False: " · box not answering"}.get(box, "")
        return "Tailscale: connected" + tail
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
TS="$HOME/.local/bin/tailscale --socket=$HOME/.local/share/tailscale/tailscaled.sock"
EVENT="$HOME/.cache/claude-deck/tailscale-event.json"
mkdir -p "$(dirname "$EVENT")"
systemctl --user start tailscaled.service 2>/dev/null
i=0; while [ $i -lt 10 ] && ! $TS status --json >/dev/null 2>&1; do sleep 0.5; i=$((i+1)); done
state=$($TS status --json 2>/dev/null | sed -n 's/.*"BackendState": *"\\([A-Za-z]*\\)".*/\\1/p' | head -n1)
if [ "$state" = "Running" ]; then
  $TS down; did=down
else
  $TS up --timeout=15s >/dev/null 2>&1; did=up
fi
printf '{"did":"%s","t":%s}\\n' "$did" "$(date +%s)" > "$EVENT.tmp" && mv "$EVENT.tmp" "$EVENT"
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
