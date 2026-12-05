"""Job 979 (Ryan 2026-12-04 3:50 PM: "it keeps repeating over and over and over"): his RTL-SDR question reached Studio
7 times and "Set this up for me." twice. Cause: deck_tools.transcribe gave whisper an audio window of clip + 128
frames (floor 256); at that size whisper loops the sentence. Run: python3 tests/test_dictation979.py
With WHISPER_BIN/WHISPER_MODEL/CLIP set (the Deck's own whisper-cli, ggml-base.en.bin and the real 1.67 s clip) it
also decodes the real clip at the old and the new window and checks that the old one repeats and the new one doesn't."""
import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import deck_tools  # noqa: E402

RTL7 = " ".join(["So I have my RTLSDR, can you see that?"] * 7)


def test_window_has_room_past_the_speech():
    for secs in (0.5, 1.67, 3, 6, 12, 23):   # past ~24.8 s whisper's own 30 s window (1500) is the cap
        ac = deck_tools.audio_ctx(secs)
        assert ac >= secs * 50 + 256 and ac >= 384 and ac % 64 == 0, (secs, ac)
    assert deck_tools.audio_ctx(60) == 1500
    assert deck_tools.audio_ctx(1.67) == 384  # the real clip: was 256


def test_collapse_repeats():
    c = deck_tools.collapse_repeats
    assert c(RTL7) == "So I have my RTLSDR, can you see that?"
    assert c("Set this up for me. Set this up for me.") == "Set this up for me."
    assert c("Turn the brightness down a little. Turn the brightness down a little.") == "Turn the brightness down a little."
    assert c("set this up for me set this up for me") == "set this up for me"
    # real speech is left alone
    for keep in ("Open Spotify.", "Yes. Yes.", "No, no, no.", "Is the Kali container running? Is it up?",
                 "Can you check the Wi-Fi adapter and tell me if monitor mode works?"):
        assert c(keep) == keep, keep


def test_real_clip_on_the_decks_whisper():
    b, m, clip = (os.environ.get(k) for k in ("WHISPER_BIN", "WHISPER_MODEL", "CLIP"))
    if not (b and m and clip and os.path.exists(clip)):
        print("     (skipped: set WHISPER_BIN, WHISPER_MODEL, CLIP)")
        return

    def raw(ac):
        out = subprocess.run([b, "-m", m, "-f", clip, "-l", "en", "-nt", "-np", "-t", "4", "-ac", str(ac)],
                             capture_output=True, text=True).stdout
        return " ".join(line.strip() for line in out.splitlines() if line.strip())
    old = raw(256)
    print("     old window 256:", repr(old))
    assert old.lower().count("set this up for me") == 2, old  # the bug, reproduced
    deck_tools.WHISPER_BIN, deck_tools.WHISPER_MODEL = b, m
    new = asyncio.run(deck_tools.transcribe(clip))
    print("     transcribe() now:", repr(new))
    assert new.lower().count("set this up for me") == 1, new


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
