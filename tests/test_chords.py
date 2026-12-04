"""ChordWatcher v2 tests (job 967): reports are fed through a pipe in the Deck's hidraw format, so no Deck
is needed. Run: python3 -m pytest tests -q   (or python3 tests/test_chords.py)"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import deck_tools  # noqa: E402

L4R4_HIGH = 0x600


def report(lo=0, hi=0, kind=0x09):
    """One 64-byte Steam Deck controller input report (byte 0 = 0x01, byte 2 = type, words at 8 and 12)."""
    d = bytearray(64)
    d[0], d[2] = 0x01, kind
    d[8:12] = lo.to_bytes(4, "little")
    d[12:16] = hi.to_bytes(4, "little")
    return bytes(d)


class Rig:
    """A watcher reading from a pipe we write to; each reopen gets a fresh pipe."""

    def __init__(self, on_down=None, on_up=None, silence=0.4):
        self.log, self.events, self.pipes = [], [], []
        self.w = None

        async def down(role):
            self.events.append(("down", role, time.monotonic()))
            if on_down:
                await on_down(role)

        async def up(role):
            self.events.append(("up", role, time.monotonic()))
            if on_up:
                await on_up(role)

        self.cw = deck_tools.ChordWatcher(down, up, log=self.log.append, finder=lambda: "/dev/fake", opener=self._open)
        self.cw.SILENCE_S = silence
        self.cw.bindings = {"ask": "l4r4"}

    def _open(self, _path):
        r, w = os.pipe()
        os.set_blocking(r, False)
        self.pipes.append((r, w))
        self.w = w
        return r

    def send(self, data):
        os.write(self.w, data)

    async def feed(self, seconds, lo=0, hi=0, kind=0x09, every=0.01):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.send(report(lo, hi, kind))
            await asyncio.sleep(every)

    async def start(self):
        self.cw.start()
        for _ in range(50):
            if self.w is not None:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("watcher never opened the device")

    async def stop(self):
        await self.cw.stop()


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def test_press_and_release_fire_once_each():
    async def go():
        rig = Rig()
        await rig.start()
        await rig.feed(0.1)
        await rig.feed(0.4, hi=L4R4_HIGH)
        await rig.feed(0.1)
        await rig.stop()
        return [(k, r) for k, r, _ in rig.events]
    assert run(go()) == [("down", "ask"), ("up", "ask")]


def test_extra_buttons_do_not_break_the_chord():
    async def go():
        rig = Rig()
        await rig.start()
        await rig.feed(0.3, lo=0x80, hi=L4R4_HIGH)  # A held too
        await rig.feed(0.1)
        await rig.stop()
        return [(k, r) for k, r, _ in rig.events]
    assert run(go()) == [("down", "ask"), ("up", "ask")]


def test_stuck_press_handler_does_not_freeze_the_reader():
    """Before v2 the reader awaited on_down; a handler that never returned froze every later chord."""
    async def stuck(_role):
        await asyncio.sleep(3600)

    async def go():
        rig = Rig(on_down=stuck)
        await rig.start()
        await rig.feed(0.2, hi=L4R4_HIGH)
        await rig.feed(0.2)
        await rig.feed(0.2, hi=L4R4_HIGH)
        await rig.feed(0.2)
        await rig.stop()
        return [(k, r) for k, r, _ in rig.events]
    assert run(go()) == [("down", "ask"), ("up", "ask"), ("down", "ask"), ("up", "ask")]


def test_release_is_seen_during_the_tap_window():
    """A 100 ms tap: the release must reach on_up while on_down is still waiting out its 0.3 s window."""
    async def slow_down(_role):
        await asyncio.sleep(0.3)

    async def go():
        rig = Rig(on_down=slow_down)
        await rig.start()
        await rig.feed(0.1, hi=L4R4_HIGH)
        await rig.feed(0.5)
        await rig.stop()
        t = {k: ts for k, _, ts in rig.events}
        return t["up"] - t["down"]
    gap = run(go())
    assert gap < 0.25, f"release seen {gap:.2f}s after press; a tap must be seen as a tap"


def test_silent_handle_is_reopened_and_held_chord_released():
    """Suspend/resume leaves the handle open but silent: reopen, and don't leave 'ask' held."""
    async def go():
        rig = Rig(silence=0.3)
        await rig.start()
        await rig.feed(0.2, hi=L4R4_HIGH)       # held...
        await asyncio.sleep(0.6)                 # ...then silence (Deck asleep)
        for _ in range(100):
            if len(rig.pipes) >= 2:
                break
            await asyncio.sleep(0.02)
        await rig.feed(0.3, hi=L4R4_HIGH)        # works again on the new handle
        await rig.feed(0.1)
        await rig.stop()
        return len(rig.pipes), [(k, r) for k, r, _ in rig.events], rig.log
    pipes, events, log = run(go())
    assert pipes >= 2, "watcher never reopened the silent handle"
    assert events == [("down", "ask"), ("up", "ask"), ("down", "ask"), ("up", "ask")], events
    assert any("no controller reports" in line for line in log), log


def test_other_report_types_are_counted_not_fired():
    async def go():
        rig = Rig()
        await rig.start()
        await rig.feed(0.2, hi=L4R4_HIGH, kind=0x0b)
        await rig.stop()
        return rig.events, rig.cw.dropped
    events, dropped = run(go())
    assert events == [] and dropped > 5


def test_reap_kills_a_process_that_ignores_sigterm():
    async def go():
        p = await asyncio.create_subprocess_exec("sh", "-c", "trap '' TERM; sleep 30")
        await asyncio.sleep(0.2)
        p.terminate()
        t0 = time.monotonic()
        await deck_tools.reap(p, timeout=0.5)
        return time.monotonic() - t0, p.returncode
    took, code = run(go())
    assert took < 2.0 and code is not None


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
