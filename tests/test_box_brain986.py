"""Job 986 (Ryan 2026-12-04 4:41 PM: "there's no context between Deck and the Studio when responding from Deck").
With the box reachable, a Deck turn goes to the Studio chat session (deckmcp /deck/say) and its reply is followed
(/deck/reply) into the same UI entries a local turn makes; with the box down it falls back to the Deck's own Claude.
A stub `decky`, a fake box, no Claude process. Run: python3 tests/test_box_brain986.py"""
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

main.BOX_POLL_S = 0.01


class FakeSpeaker:
    active = False
    said = []

    def available(self):
        return True

    async def begin(self):
        pass


class FakeBox:
    """deckmcp as the Deck sees it: say -> mid 42; reply walks queued -> step running -> text + done."""

    def __init__(self, script, down=False):
        self.script, self.down, self.calls, self.i = script, down, [], 0

    def __call__(self, method, path, body=None, st=None, timeout=15):
        self.calls.append((method, path, body))
        if self.down:
            raise OSError("box unreachable")
        if path == "/deck/say":
            return {"ok": True, "mid": 42}
        r = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return r


SCRIPT = [
    {"state": "queued"},
    {"state": "streaming", "parts": [{"t": "tool", "label": "Ran lsusb on the Deck", "status": "run"}]},
    {"state": "streaming", "parts": [{"t": "tool", "label": "Ran lsusb on the Deck", "status": "ok"},
                                     {"t": "text", "md": "The Mophie, like I said ear"}]},
    {"state": "done", "parts": [{"t": "tool", "label": "Ran lsusb on the Deck", "status": "ok"},
                                {"t": "text", "md": "The Mophie, like I said earlier: it has USB-C PD."}]},
]


def plugin():
    p = main.Plugin.__new__(main.Plugin)
    p.history, p.turn_text, p.turn_question, p.spoken = [], [], [], []
    p.inflight, p.running, p.turn_active, p.turn_spoken = 0, False, False, False
    p.tts_on, p.tts_buf, p.tts_code, p.voice = False, "", False, "voice"
    p.speaker, p.ts, p.chat_meta, p.chats = FakeSpeaker(), {"box_ok": True, "state": "Running"}, {}, {}
    p.session_id, p.last_ev_t, p.last_heard = None, time.monotonic(), ""
    p.spoken_text = []
    p.brain, p.box_context, p.ctx_sid, p.ctx_last = "box", True, None, 0
    p._save = lambda: None
    p._watch_entry = lambda k, t: None
    p._note_chat = lambda s, c: None

    async def nothing(*a, **k):
        return None
    p._game_thread = nothing
    p._tts_stream = lambda text, flush=False: FakeSpeaker.said.append(text)
    p._tts_finish = nothing
    return p


async def drain(p):
    for _ in range(300):
        await asyncio.sleep(0.01)
        if not p.running and p.inflight == 0:
            return


def test_deck_turn_goes_to_the_studio_session():
    EMITS.clear()
    FakeSpeaker.said.clear()
    box = FakeBox(SCRIPT)
    main._box_call = box
    p = plugin()
    local = []

    async def no_local():
        local.append(1)
    p._ensure = no_local

    async def go():
        sent = await p.send("which pack did you say is better", {"Running game": "none"}, None, spoken=True)
        await drain(p)
        return sent
    assert asyncio.run(go()) is True
    say = [c for c in box.calls if c[1] == "/deck/say"][0][2]
    assert say["text"] == "which pack did you say is better" and say["spoken"] is True, say
    assert not local, "the Deck's own Claude must not start when the box answers"
    kinds = [(h["kind"], h["text"]) for h in p.history]
    assert ("tool", "Ran lsusb on the Deck") in kinds, kinds
    assert ("assistant", "The Mophie, like I said earlier: it has USB-C PD.") in kinds, kinds
    assert not any(k == "assistant" and t.endswith("ear") for k, t in kinds), "a half-streamed text was shown"
    assert kinds[-1][0] == "done", kinds
    steps = [e["text"] for n, e in EMITS if n == "claude_ptt" and e.get("phase") == "step"]
    assert steps[:2] == ["Waiting for Studio's last reply to finish", "Ran lsusb on the Deck"], steps
    assert any("Mophie" in s for s in FakeSpeaker.said), FakeSpeaker.said
    assert p.running is False and p.turn_active is False


def test_box_down_falls_back_to_the_decks_claude():
    main._box_call = FakeBox(SCRIPT, down=True)
    p = plugin()
    started = []

    async def ensure():
        started.append(1)
    p._ensure = ensure
    p._write = lambda obj: started.append(obj)

    async def go():
        return await p.send("hi", {}, None, spoken=False)
    assert asyncio.run(go()) is True
    assert len(started) == 2 and started[1]["type"] == "user", started


def test_lost_box_mid_turn_says_so():
    main.BOX_LOST_S = 0.05
    calls = {"n": 0}

    def flaky(method, path, body=None, st=None, timeout=15):
        if path == "/deck/say":
            return {"mid": 7}
        calls["n"] += 1
        raise OSError("gone")
    main._box_call = flaky
    p = plugin()
    orig = asyncio.sleep

    async def fast(s):
        await orig(0.03)
    main.asyncio.sleep = fast
    try:
        async def go():
            await p.send("hi", {}, None)
            await drain(p)
        asyncio.run(go())
    finally:
        main.asyncio.sleep = orig
    assert p.history[-1]["kind"] == "error" and "Studio chat" in p.history[-1]["text"], p.history[-1]


def test_local_mode_pulls_studio_context_then_only_whats_new():
    """Ryan 4:56 PM: own Claude on the Deck, still knowing what he and Studio have been doing."""
    calls = []

    def box(method, path, body=None, st=None, timeout=15):
        calls.append(path)
        if path.startswith("/deck/context?since=0"):
            return {"last": 100, "text": "Running jobs: job 987 Deck scanner\n- 16:47 Ryan: So i want a scanner"}
        if path.startswith("/deck/context"):
            return {"last": 104, "text": "New in Studio chat since your last turn:\n- 16:57 Ryan: Hows the sdr stuff"}
        raise AssertionError("Local mode must not send the turn to the box: " + path)
    main._box_call = box
    p = plugin()
    p.brain = "local"
    written = []

    async def ensure():
        pass
    p._ensure = ensure
    p._write = lambda obj: written.append(obj["message"]["content"][-1]["text"])

    async def go():
        await p.send("is the scanner done", {}, None, spoken=True)
        p.session_id = "s1"        # the CLI reported its session; the summary already went into it
        if p.ctx_sid == "pending":
            p.ctx_sid = "s1"
        await p.send("and gqrx?", {}, None, spoken=True)
    asyncio.run(go())
    assert calls == ["/deck/context?since=0", "/deck/context?since=100"], calls
    assert "job 987 Deck scanner" in written[0] and "read-only" in written[0], written[0][:200]
    assert "Hows the sdr stuff" in written[1] and "Running jobs" not in written[1], written[1][:200]
    p.box_context = False
    calls.clear()
    asyncio.run(p.send("hi", {}, None))
    assert calls == [] and "From the box" not in written[-1], (calls, written[-1][:120])


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
            print("ok  ", name)
    print(f"{n}/{n} passed")
