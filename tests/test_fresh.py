"""Start fresh (job 973, Ryan 2026-12-04 1:06 AM): the words, the offer on error/refusal/loop/hang, A = yes, a clean
chat with the old one kept, and the box-link re-check. Stub `decky`, no Claude process."""
import asyncio
import logging
import os
import sys
import tempfile
import time
import types

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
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
import main  # noqa: E402

main.FRESH_OFFER_S = 0.3
PASS = []


def ok(name, cond):
    PASS.append(bool(cond))
    print(("ok  " if cond else "FAIL") + " " + name)


class Chords:
    def __init__(self):
        self.bindings = {"ask": "l4r4"}


def plugin(box_ok=True):
    p = main.Plugin.__new__(main.Plugin)
    p.chords, p.offered_turn, p.recent_steps, p.turn_question = Chords(), None, [], ["q"]
    p.history, p.chats, p.chat_meta, p.session_id = [{"kind": "user", "text": "old question", "ts": 1}], {}, {}, "s-old"
    p.turn_active, p.last_ev_t = False, time.monotonic()
    p.killed = 0

    async def kill():
        p.killed += 1

    async def ts(check_box=True):
        return {"state": "Running", "box_ok": box_ok}
    p._kill, p._ts_status = kill, ts
    p._save = lambda: None
    return p


async def drain():
    for _ in range(3):
        await asyncio.sleep(0)


async def run():
    for words in ("new chat", "Start fresh.", "start over", "reset", "reset the chat", "start a fresh chat"):
        ok(f"'{words}' is a fresh-start ask", main.FRESH_RE.match(words))
    for words in ("start fresh run in Hades", "reset my graphics settings", "new chat app"):
        ok(f"'{words}' is NOT", not main.FRESH_RE.match(words))

    p = plugin()
    EMITS.clear()
    p.asks = {"r1": {"kind": "question"}}
    r = await p.send("Start fresh.", {}, "/tmp/ptt-shot.png", True)
    ok("spoken 'Start fresh.' with the hold-to-talk screenshot: returns True, Claude killed, new session, old cards gone",
       r and p.killed == 1 and p.session_id is None and p.asks == {})
    ok("old chat kept in Chats", os.path.isfile(os.path.join(main.CHATS_DIR, "s-old.json")) and "s-old" in p.chats)
    ok("clean chat holds only the notice", [e["kind"] for e in p.history] == ["info"])
    ok("box link re-checked and said", "Box link ok" in p.history[0]["text"]
       and any(n == "claude_ptt" and a.get("phase") == "fresh" for n, a in EMITS))
    p2 = plugin(box_ok=False)
    await p2.start_fresh()
    ok("box down: says local mode", "local mode" in p2.history[-1]["text"])

    for kind, text, why in (("error", "Couldn't reach Claude", "That failed."),
                            ("assistant", "I can't help with that.", "Claude said no.")):
        p = plugin()
        EMITS.clear()
        await p._push(kind, text)
        await drain()
        offer = [a for n, a in EMITS if n == "claude_ptt" and a.get("phase") == "offer_fresh"]
        ok(f"{kind}: caption offers '{why} Start fresh? Press A', A bound", offer and offer[0]["text"].startswith(why)
           and p.chords.bindings.get("fresh") == main.FRESH_BUTTON)
        await asyncio.sleep(0.4)
        ok(f"{kind}: A listened for only while the offer is up", "fresh" not in p.chords.bindings
           and p.chords.bindings.get("ask") == "l4r4")

    p = plugin()
    EMITS.clear()
    await p._push("user", "q")
    for _ in range(3):
        await p._push("tool", "Ran: ls /home")
    await drain()
    ok("same step 3x in a row: loop offer", any(a.get("text", "").startswith("Looks stuck") for n, a in EMITS if n == "claude_ptt"))
    p = plugin()
    EMITS.clear()
    for t in ("Ran: a", "Ran: b", "Ran: a"):
        await p._push("tool", t)
    await drain()
    ok("different steps: no offer", not any(a.get("phase") == "offer_fresh" for n, a in EMITS if n == "claude_ptt"))
    p = plugin()
    EMITS.clear()
    await p._push("error", "x")
    await p._push("error", "y")
    await drain()
    ok("one offer per turn", sum(1 for n, a in EMITS if n == "claude_ptt" and a.get("phase") == "offer_fresh") == 1)

    p = plugin()
    EMITS.clear()
    main.HANG_S = 0.2
    p.turn_active, p.last_ev_t = True, time.monotonic() - 1
    real_sleep = asyncio.sleep
    t = asyncio.create_task(p._hang_watch())
    main.asyncio.sleep = lambda s: real_sleep(0.05 if s == 10 else s)
    await real_sleep(0.2)
    main.asyncio.sleep = real_sleep
    t.cancel()
    ok("hang (no event past the limit while a turn runs): offer", any(a.get("text", "").startswith("No answer") for n, a in EMITS if n == "claude_ptt"))

    p = plugin()
    await p._push("error", "x")
    await drain()
    await p._ptt_down("fresh")
    ok("A pressed during the offer: fresh chat started, A unbound", p.session_id is None and "fresh" not in p.chords.bindings)
    print(f"{sum(PASS)}/{len(PASS)} passed")
    return all(PASS)


sys.exit(0 if asyncio.run(run()) else 1)
