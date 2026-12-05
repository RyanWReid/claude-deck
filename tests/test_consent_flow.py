"""The consent flow inside main.Plugin (job 967): a stub `decky` module, a fake recorder and no Claude process.
Covers: a spoken install is announced then allowed; a tap during the announce cancels it; a destructive change
waits for a spoken yes; silence is a no; saves-first denies; hard denies still win. Run: python3 tests/test_consent_flow.py"""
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

import consent  # noqa: E402
import main  # noqa: E402

consent.ANNOUNCE_S = 0.4
consent.CONFIRM_S = 0.6
consent.BACKUPS_DIR = os.path.join(TMP, "backups")


class FakeRecorder:
    def __init__(self):
        self.text, self.on = "", False

    @property
    def active(self):
        return self.on

    async def start(self):
        self.on = True

    async def stop(self):
        self.on = False
        return self.text

    async def cancel(self):
        was, self.on = self.on, False
        return was


class FakeSpeaker:
    active = False

    def available(self):
        return False

    async def stop(self):
        return False


def plugin(heard="install proton up for me", spoken=True):
    p = main.Plugin.__new__(main.Plugin)
    p.turn_spoken, p.last_heard, p.turn_t0, p.pending = spoken, heard, time.time(), None
    p.ptt_t0, p.ptt_role, p.ptt_shot, p.caption_up = 0, "ask", None, False
    p.recorder, p.speaker = FakeRecorder(), FakeSpeaker()

    async def voice_ok():
        return True

    async def no_speech():
        return False
    p.voice_available, p.stop_speaking = voice_ok, no_speech
    return p


def decision(out):
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision")


async def hold_and_say(p, text, hold=0.4):
    p.recorder.text = text
    await p._ptt_down("ask")
    await asyncio.sleep(hold)
    await p._ptt_up("ask")


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


INSTALL = {"tool_name": "Bash", "tool_input": {"command": "flatpak install -y flathub net.davidotek.pupgui2"}}
REMOVE = {"tool_name": "Bash", "tool_input": {"command": "rm -rf ~/Games/old-game"}}


def test_spoken_install_is_announced_then_allowed():
    out = run(plugin()._policy(INSTALL))
    assert decision(out) == "allow", out
    assert any(n == "claude_ptt" and e.get("phase") == "consent" for n, e in EMITS)


def test_announce_steady_caption():
    """job 979: each announce says only the step (the caption's quote line shows what he said) and the step stays up
    after the wait; it used to flash 'Heard: "<doubled words>"' then 'Doing it.' for every tool in the turn."""
    EMITS.clear()
    run(plugin("Set this up for me.")._policy(INSTALL))
    caps = [e for n, e in EMITS if n == "claude_ptt"]
    assert [c["phase"] for c in caps] == ["consent", "consent_done"], caps
    assert "Heard" not in caps[0]["text"] and caps[0]["text"].startswith("Doing: ") and "Tap to cancel" in caps[0]["text"], caps
    assert caps[1]["text"] == caps[0]["text"].replace(". Tap to cancel.", ""), caps


def test_tap_during_announce_cancels():
    async def go():
        p = plugin()
        task = asyncio.create_task(p._policy(INSTALL))
        await asyncio.sleep(0.1)
        await p._ptt_down("ask")  # the tap
        await p._ptt_up("ask")
        return await task
    assert decision(run(go())) == "deny"


def test_typed_install_keeps_the_card_path():
    out = run(plugin(spoken=False)._policy(INSTALL))
    assert decision(out) is None  # no opinion: the CLI's own approval card decides


def test_destructive_waits_for_spoken_yes():
    async def go():
        p = plugin("delete my old game folder")
        task = asyncio.create_task(p._policy(REMOVE))
        await asyncio.sleep(0.1)
        await hold_and_say(p, "Yes, do it.")
        return await task
    assert decision(run(go())) == "allow"


def test_destructive_no_or_silence_is_no():
    async def go(answer):
        p = plugin("delete my old game folder")
        task = asyncio.create_task(p._policy(REMOVE))
        await asyncio.sleep(0.1)
        if answer:
            await hold_and_say(p, answer)
        return await task
    assert decision(run(go("No, wait."))) == "deny"
    assert decision(run(go(None))) == "deny"


def test_confirm_answer_is_not_sent_as_a_new_question():
    async def go():
        p = plugin("delete my old game folder")
        EMITS.clear()
        task = asyncio.create_task(p._policy(REMOVE))
        await asyncio.sleep(0.1)
        await hold_and_say(p, "yes")
        await task
        return [e.get("phase") for n, e in EMITS if n == "claude_ptt"]
    phases = run(go())
    assert "heard" not in phases, phases


def test_saves_first_and_hard_denies():
    out = run(plugin()._policy({"tool_name": "mcp__steam__set_compat_tool", "tool_input": {"appid": 1}}))
    assert decision(out) == "deny" and "Saves first" in out["hookSpecificOutput"]["permissionDecisionReason"]
    out = run(plugin()._policy({"tool_name": "Bash", "tool_input": {"command": "sudo steamos-readonly disable"}}))
    assert decision(out) == "deny"


def test_why_exited_sentences():
    assert "disk is full" in main.why_exited("Error: ENOSPC: no space left on device")
    assert "no internet" in main.why_exited("getaddrinfo ENOTFOUND api.anthropic.com")
    assert "exit code 1" in main.why_exited("", 1)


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
