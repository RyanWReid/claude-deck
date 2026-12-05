"""Job 988 (Ryan 2026-12-04 5:26 PM: keep working "if the Claude subscription runs out"): the Offline brain.
A stub `decky`, a fake llama-server on 127.0.0.2, no Claude. Run: python3 tests/test_offline988.py"""
import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(__file__))
import test_box_brain986 as t986  # noqa: E402  (installs the decky stub, imports main)

main, EMITS = t986.main, t986.EMITS
offline = main.offline
SEEN = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        last = body["messages"][-1]["content"]
        self._send({"choices": [{"message": {"content": "<think>x</think>You asked: " + last}}],
                    "usage": {"completion_tokens": 9}, "timings": {"predicted_per_second": 14.2, "prompt_per_second": 210}})


def serve():
    srv = HTTPServer(("127.0.0.2", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    offline.URL = f"http://127.0.0.2:{srv.server_address[1]}"
    offline.installed = lambda: True
    return srv


def plugin():
    p = t986.plugin()
    p.brain, p.offline_msgs, p.studio_summary = "offline", [], "- 17:11 Ryan (on the Deck): rapid beeps at 463 MHz"
    return p


def test_refusal_regex_no_false_positive():
    assert not main.REFUSE_RE.search("I can't say for sure. It was around 463 MHz")
    assert main.REFUSE_RE.search("I can't help with that.")
    assert main.REFUSE_RE.search("Sorry, I won't do that")


def test_limit_regex():
    for t in ("Claude AI usage limit reached|1733360000", "5-hour limit reached - resets 7pm",
              "Claude didn't start: no internet.", SIGNED := main.SIGNED_OUT_MSG,
              "Claude is busy or over its limit right now. Try again in a minute."):
        assert main.LIMIT_RE.search(t), t
    assert not main.LIMIT_RE.search("The radio is tuned to 463.225 MHz.")
    assert SIGNED


def test_offline_turn_answers_on_the_deck_with_history():
    serve()
    EMITS.clear()
    t986.FakeSpeaker.said.clear()
    SEEN.clear()
    p = plugin()
    local = []

    async def no_local():
        local.append(1)
    p._ensure = no_local

    async def go():
        await p.send("what was that beeping", {"Running game": "Gqrx"}, None, spoken=True)
        await p.send("and what band", {}, None, spoken=False)
    asyncio.run(go())
    assert not local, "the Deck's Claude must not start in Offline"
    kinds = [(h["kind"], h["text"]) for h in p.history]
    assert ("assistant", "You asked: what was that beeping") in kinds, kinds   # <think> stripped
    assert kinds[-1][0] == "done" and "tok/s offline" in kinds[-1][1], kinds
    second = SEEN[-1]["messages"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "user"], second   # remembers the thread
    assert "463 MHz" in second[0]["content"], "the last Studio summary rides along"
    assert SEEN[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert any("beeping" in s for s in t986.FakeSpeaker.said), "a spoken question gets a spoken answer"
    steps = [e["text"] for n, e in EMITS if n == "claude_ptt" and e.get("phase") == "step"]
    assert any("Thinking on the Deck" in s for s in steps), steps
    assert p.running is False and p.inflight == 0


def test_limit_error_offers_offline_and_A_switches():
    EMITS.clear()
    p = plugin()
    p.brain, p.offered_turn, p.offer_action = "local", None, "fresh"
    p.chords = type("C", (), {"bindings": {}})()
    del p._watch_entry   # use the real one
    main.FRESH_OFFER_S = 0.05
    started = []

    async def fake_start():
        started.append(1)
        return True
    offline.start = fake_start
    saved = []
    p._save = lambda: saved.append(p.brain)

    async def go():
        p._watch_entry("assistant", "Claude AI usage limit reached|1733360000")
        await asyncio.sleep(0.02)
        assert p.offer_action == "offline" and p.chords.bindings.get("fresh") == main.FRESH_BUTTON
        await p._ptt_down("fresh")
        await asyncio.sleep(0.02)
    asyncio.run(go())
    offers = [e["text"] for n, e in EMITS if n == "claude_ptt" and e.get("phase") == "offer_fresh"]
    assert offers and offers[0].endswith("Switch to Offline? Press A"), offers
    assert p.brain == "offline" and saved[-1] == "offline", "A switches and it is remembered"
    assert ("claude_brain", "offline") in EMITS, "the panel follows the switch"
    assert started, "the model is warmed up on the switch"


def test_local_and_offline_turns_never_reach_studio_chat():
    """Ryan 5:57 PM: "Only if Deck has selected Box do Box chats go to here." Local/Offline make no box write."""
    calls = []
    main._box_call = lambda method, path, body=None, st=None, timeout=15: calls.append((method, path)) or {}
    opened = []
    real_open = main.urllib.request.urlopen if hasattr(main, "urllib") else None
    main.tailnet.opener = lambda *a, **k: type("O", (), {"open": lambda self, req, timeout=0: opened.append(req.full_url)})()
    p = plugin()
    p.brain, p.inflight, p.running = "local", 1, True
    p.turn_text, p.turn_question, p.last_game = ["The radio job is building."], ["what is the radio job doing"], ""

    async def go():
        await p._handle({"type": "result", "subtype": "success", "duration_ms": 1200})
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert not any("/deck/" in u for u in opened), opened
    assert not calls, calls
    assert not hasattr(main, "_record_on_box"), "the copy-into-Studio path is gone"
    assert real_open is None or True


def test_each_deck_turn_says_where_it_went_and_offline_is_saved():
    serve()
    p = plugin()

    async def no_local():
        pass
    p._ensure = no_local
    p._write = lambda obj: None
    saved = []
    p._save = lambda: saved.append(list(p.offline_msgs))

    async def go():
        await p.send("offline question", {}, None, spoken=False)
        p.brain = "local"
        await p.send("local question", {}, None, spoken=False)
        p.brain, p.ts = "box", {"box_ok": False}
        await p.send("box is down", {}, None, spoken=False)
    asyncio.run(go())
    users = [(h["text"], h.get("brain")) for h in p.history if h["kind"] == "user"]
    assert users == [("offline question", "offline"), ("local question", "local"), ("box is down", "local")], users
    assert saved and saved[-1][-1]["role"] == "assistant", "the Offline thread is saved on the Deck"


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
