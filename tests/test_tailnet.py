"""Tailscale on the Deck (job 968): status parsing, proxy rules, the Library toggle script (with a fake tailscale
binary), the plugin's watcher/restart, and one live check that box calls really go through the proxy.
Run: python3 tests/test_tailnet.py"""
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
FIX = os.path.join(os.path.dirname(__file__), "fixtures", "ts_needslogin.json")
TMP = tempfile.mkdtemp()
EMITS = []
stub = types.ModuleType("decky")
stub.DECKY_PLUGIN_DIR = ROOT
stub.DECKY_PLUGIN_SETTINGS_DIR = TMP
stub.DECKY_USER_HOME = TMP
stub.logger = logging.getLogger("decky-stub")


async def _emit(name, *args):
    EMITS.append((name, args[0] if args else None))
stub.emit = _emit
sys.modules["decky"] = stub

import tailnet  # noqa: E402

NEEDS = open(FIX).read()


def running_json(tun=False):
    d = json.loads(NEEDS)
    d.update(BackendState="Running", AuthURL="", TUN=tun, TailscaleIPs=["100.101.102.103", "fd7a::1"])
    d["Self"].update(DNSName="steamdeck.tail9d1de9.ts.net.", TailscaleIPs=["100.101.102.103"])
    return json.dumps(d)


def test_parse_needs_login_real_deck_output():
    st = tailnet.parse_status(NEEDS)
    assert st["state"] == "NeedsLogin" and st["label"] == "Needs sign-in", st
    assert st["auth_url"].startswith("https://login.tailscale.com/a/"), st
    assert st["userspace"] is True and st["ips"] == [] and st["host"] == "steamdeck", st
    assert tailnet.proxy_env(st) == {}, "no proxy while signed out"


def test_parse_running_and_proxy():
    st = tailnet.parse_status(running_json())
    assert st["state"] == "Running" and st["label"] == "Connected", st
    assert st["ips"][0] == "100.101.102.103" and st["host"] == "steamdeck.tail9d1de9.ts.net", st
    env = tailnet.proxy_env(st)
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:1055" and ".anthropic.com" in env["NO_PROXY"], env
    assert tailnet.proxy_env(tailnet.parse_status(running_json(tun=True))) == {}, "kernel TUN needs no proxy"


def test_parse_daemon_gone_and_missing():
    st = tailnet.parse_status("failed to connect to local tailscaled; it doesn't appear to be running", 1)
    assert st["state"] == "Gone" and st["label"] == "Not running", st
    assert tailnet.parse_status("", 127)["state"] == "Missing"


def test_captions():
    run = tailnet.parse_status(running_json())
    assert tailnet.caption(run, True) == "Tailscale: connected · box reachable"
    assert tailnet.caption(run, False) == "Tailscale: connected · box not answering"
    assert "QR" in tailnet.caption(tailnet.parse_status(NEEDS))
    assert tailnet.caption({"state": "Stopped", "label": "Off"}) == "Tailscale: off"


FAKE_TS = """#!/bin/sh
# fake userspace tailscale: answers status from $FAKE_STATE, logs up/down
echo "$*" >> "$HOME/ts-calls.log"
case "$*" in
  *"status --json"*) [ -f "$HOME/hang" ] && exec sleep 10; cat "$HOME/state.json" ;;
  *" up "*|*" up") echo up >> "$HOME/ts-did.log" ;;
  *" down"*) echo down >> "$HOME/ts-did.log" ;;
esac
"""


def _fake_home(state_json):
    home = tempfile.mkdtemp()
    os.makedirs(os.path.join(home, ".local/bin"))
    ts = os.path.join(home, ".local/bin/tailscale")
    with open(ts, "w") as f:
        f.write(FAKE_TS)
    os.chmod(ts, 0o755)
    with open(os.path.join(home, "state.json"), "w") as f:
        f.write(state_json)
    binp = os.path.join(home, "fakebin")
    os.makedirs(binp)
    sc = os.path.join(binp, "systemctl")
    with open(sc, "w") as f:
        f.write("#!/bin/sh\necho \"$*\" >> \"$HOME/systemctl.log\"\ncase \"$*\" in *restart*) rm -f \"$HOME/hang\" ;; esac\n")
    os.chmod(sc, 0o755)
    return home, binp


def _run_toggle(state_json, hang=False):
    home, binp = _fake_home(state_json)
    if hang:
        open(os.path.join(home, "hang"), "w").close()
    script = tailnet.write_toggle(home)
    assert os.access(script, os.X_OK), script
    r = subprocess.run(["/bin/sh", script], env={"HOME": home, "PATH": binp + ":/usr/bin:/bin"},
                       capture_output=True, text=True, timeout=30)
    did = open(os.path.join(home, "ts-did.log")).read().split() if os.path.exists(os.path.join(home, "ts-did.log")) else []
    ev = json.load(open(tailnet.paths(home)["event"]))
    started = "start tailscaled.service" in open(os.path.join(home, "systemctl.log")).read()
    return r, did, ev, started


def test_toggle_signs_in_when_logged_out():
    r, did, ev, started = _run_toggle(NEEDS)
    assert r.returncode == 0, r.stderr
    assert did == ["up"] and ev["did"] == "up" and started, (did, ev, started)


def test_toggle_disconnects_when_running():
    r, did, ev, started = _run_toggle(running_json())
    assert r.returncode == 0, r.stderr
    assert did == ["down"] and ev["did"] == "down" and ev["t"] > 0, (did, ev)


def test_toggle_restarts_a_hung_tailscaled_and_leaves_it_on():
    """Ryan 2026-12-04 12:15 AM: Tailscale had hung since Nov 30 and a restart fixed it -> the tile restarts it."""
    t0 = time.time()
    r, did, ev, started = _run_toggle(running_json(), hang=True)
    took = time.time() - t0
    assert r.returncode == 0, r.stderr
    assert ev["did"] == "restart" and ev["restarted"] == 1 and did == [], (ev, did)
    assert took < 12, f"status timeout should cut the hang at 5 s, took {took:.1f}s"


def test_toggle_up_is_bare():
    """`up` with any flag fails on the Deck ('mention all non-default flags': Hostname is set)."""
    assert "$TS up >" in tailnet.TOGGLE and "up --" not in tailnet.TOGGLE
    assert "unset LD_LIBRARY_PATH LD_PRELOAD" in tailnet.TOGGLE


def test_hung_status_is_its_own_state():
    st = tailnet.parse_status("timed out", 124)
    assert st["state"] == "Hung" and st["label"] == "Not answering" and "Hung" not in tailnet.SETTLED
    assert tailnet.caption(st).startswith("Tailscale isn't answering")


def test_write_toggle_is_idempotent():
    home = tempfile.mkdtemp()
    p = tailnet.write_toggle(home)
    m = os.path.getmtime(p)
    time.sleep(0.02)
    assert tailnet.write_toggle(home) == p and os.path.getmtime(p) == m


def test_plugin_watch_emits_caption_and_restarts_claude_for_proxy():
    """Library toggle -> event file -> caption on screen; Tailscale coming up restarts an idle Claude."""
    home, _ = _fake_home(NEEDS)
    stub.DECKY_USER_HOME = home
    import importlib
    import main
    importlib.reload(main)
    main.BOX = "https://127.0.0.1:9"  # nothing listens: box check is False, quickly

    class P(main.Plugin):
        pass

    async def run():
        p = P()
        p.ts, p.proc_proxy, p.proxy_stale, p.running, p.proc, p.ts_shortcut = {}, False, False, False, None, 0
        p.ensure_lock, p.turn_active, p.inflight, p.remote_url, p.asks = asyncio.Lock(), False, 0, None, {}
        p.ready = asyncio.get_running_loop().create_future()
        p.ready.set_result(True)
        killed, spawned = [], []

        async def fake_kill():
            killed.append(1)

        async def fake_spawn():
            spawned.append(1)
        p._kill = fake_kill
        p._ensure_locked = fake_spawn
        p._alive = lambda: True
        task = asyncio.create_task(p._ts_watch())
        await asyncio.sleep(0.2)
        # a hung status must not mark the proxy stale
        await p._ts_changed(tailnet.parse_status("", 124))
        hung_stale = p.proxy_stale
        with open(os.path.join(home, "state.json"), "w") as f:
            f.write(running_json())
        os.makedirs(os.path.dirname(tailnet.paths(home)["event"]), exist_ok=True)
        with open(tailnet.paths(home)["event"], "w") as f:
            f.write('{"did":"restart","restarted":1,"t":1}')
        for _ in range(40):
            await asyncio.sleep(0.1)
            if any(n == "claude_ptt" for n, _ in EMITS):
                break
        task.cancel()
        stale = p.proxy_stale
        p.turn_active = True          # mid-turn: never restarted
        await p._ensure()
        busy_kills = len(killed)
        p.proxy_stale, p.turn_active = True, False
        await p._ensure()             # idle, before the next message: restarted once
        return p, killed, busy_kills, stale, hung_stale, spawned
    p, killed, busy_kills, stale, hung_stale, spawned = asyncio.run(run())
    hints = [a for n, a in EMITS if n == "claude_ptt"]
    assert hints and hints[-1]["text"] == "Tailscale was stuck, restarted it. Connected · box not answering", hints
    assert any(n == "claude_tailscale" and a["state"] == "Running" for n, a in EMITS), EMITS
    assert hung_stale is False, "a hung status never flips the proxy"
    assert stale is True, "Tailscale coming up marks the Claude started without the proxy"
    assert busy_kills == 0, "a turn in progress is never killed"
    assert killed == [1] and len(spawned) == 2 and p.proxy_stale is False, (killed, spawned)
    assert p.ts["state"] == "Running"


def test_box_call_goes_through_the_proxy_live():
    """Live (needs the box's deckmcp): GET /deck/turn through a logging CONNECT proxy standing in for tailscaled."""
    port = 18056
    log = os.path.join(TMP, "proxy.log")
    proc = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "connect_proxy.py"), str(port), log])
    try:
        time.sleep(0.6)
        tailnet.PROXY = f"http://127.0.0.1:{port}"
        st = tailnet.parse_status(running_json())
        ok = tailnet.box_reachable("https://ai-box.tail9d1de9.ts.net:8473", st)
        lines = open(log).read().splitlines() if os.path.exists(log) else []
    finally:
        proc.terminate()
        tailnet.PROXY = "http://127.0.0.1:1055"
    assert lines and lines[0].startswith("CONNECT ai-box.tail9d1de9.ts.net:8473"), lines
    assert ok is True, ok
    assert tailnet.box_reachable("https://x", tailnet.parse_status(NEEDS)) is None




NEEDS_TEXT = """Needs you screen: 81 for Ryan in 7 rows (A job waits on you 7, Decide 11). Quote these numbers.
key=lab:new [post] 23 new drafts to browse, plus 24 older than a week
key=pins [post] Pin your comment on 18 trial reels
key=job-894 [decide] No-way thumbnail, no border
key=job-915 [decide] Add video map repos to catalog"""


def test_parse_needs_and_box_jobs():
    n = tailnet.parse_needs(NEEDS_TEXT)
    assert n["count"] == 81 and len(n["items"]) == 3, n
    assert n["items"][0] == {"key": "lab:new", "kind": "post", "title": "23 new drafts to browse, plus 24 older than a week"}
    assert tailnet.parse_needs("")["count"] == 0
    j = tailnet.parse_box_jobs(json.dumps({"running_count": 2, "running": [{"title": "a"}, {"title": "b"}]}))
    assert j == {"count": 2, "titles": ["a", "b"]}, j
    assert tailnet.parse_box_jobs("Box: busy") is None


def test_panel_glance_from_the_box_through_the_proxy_live():
    """Live: needs_list + box_status as the panel gets them, via a logging proxy standing in for tailscaled."""
    port = 18057
    log = os.path.join(TMP, "proxy2.log")
    proc = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "connect_proxy.py"), str(port), log])
    try:
        time.sleep(0.6)
        tailnet.PROXY = f"http://127.0.0.1:{port}"
        st = tailnet.parse_status(running_json())
        box = "https://ai-box.tail9d1de9.ts.net:8473"
        needs = tailnet.parse_needs(tailnet.call_tool(box, "needs_list", {}, st))
        jobs = tailnet.parse_box_jobs(tailnet.call_tool(box, "box_status", {}, st))
        lines = open(log).read().splitlines()
    finally:
        proc.terminate()
        tailnet.PROXY = "http://127.0.0.1:1055"
    assert len(lines) == 2 and all(x.startswith("CONNECT ai-box.tail9d1de9.ts.net:8473") for x in lines), lines
    assert needs["count"] >= len(needs["items"]) and all(i["key"] for i in needs["items"]), needs
    assert jobs is not None and jobs["count"] >= 0, jobs


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e)[:400])
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"{sum(1 for n in globals() if n.startswith('test_')) - fails}/{sum(1 for n in globals() if n.startswith('test_'))} ok")
    sys.exit(1 if fails else 0)
