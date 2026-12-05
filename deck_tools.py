"""Screen capture, voice transcription and Deck status, shared by main.py and steam_mcp.py.

Plain stdlib (no decky import) so the MCP server can use it too.
"""
import asyncio
import glob
import os
import shutil
import time

HOME = os.path.expanduser("~deck")
CACHE = os.path.join(HOME, ".cache/claude-deck")
SHOTS = os.path.join(CACHE, "shots")
WHISPER_DIR = os.path.join(HOME, ".local/share/claude-deck/whisper")
WHISPER_BIN = os.path.join(WHISPER_DIR, "whisper-cli")
WHISPER_MODEL = os.path.join(WHISPER_DIR, "ggml-base.en.bin")
PIPER_DIR = os.path.join(HOME, ".local/share/claude-deck/piper")
PIPER_BIN = os.path.join(PIPER_DIR, "piper")
PIPER_VOICE = os.path.join(PIPER_DIR, "en_US-lessac-medium.onnx")
KEEP_SHOTS = 10


def clean_env():
    uid = os.getuid()
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH")}
    env.update({
        "HOME": HOME,
        "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus",
    })
    return env


async def _run(*args, env=None, timeout=30):
    p = await asyncio.create_subprocess_exec(
        *args, env=env or clean_env(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise RuntimeError(f"{os.path.basename(args[0])} timed out")
    return p.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def game_mode():
    """True when gamescope (Game Mode) is the compositor."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if open(f"/proc/{pid}/comm").read().startswith("gamescope"):
                return True
        except OSError:
            pass
    return False


# --- screenshots -------------------------------------------------------------------

async def screenshot():
    """Capture the screen to a PNG and return its path."""
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, time.strftime("shot-%Y%m%d-%H%M%S.png"))
    if game_mode():
        # gamescope writes /tmp/gamescope.png (older builds: /tmp/gamescope_<time>.png) when
        # this root-window atom is set.
        t0 = time.time()
        env = clean_env() | {"DISPLAY": ":0"}
        await _run("xprop", "-root", "-f", "GAMESCOPECTRL_REQUEST_SCREENSHOT", "32c",
                   "-set", "GAMESCOPECTRL_REQUEST_SCREENSHOT", "1", env=env)
        for _ in range(40):
            await asyncio.sleep(0.15)
            new = [f for f in glob.glob("/tmp/gamescope*.png") if os.path.getmtime(f) >= t0 - 0.05]
            if new:
                src = max(new, key=os.path.getmtime)
                size = -1
                while size != os.path.getsize(src):  # wait until gamescope finishes writing
                    size = os.path.getsize(src)
                    await asyncio.sleep(0.25)
                shutil.move(src, path)
                break
        else:
            raise RuntimeError("gamescope did not produce a screenshot")
    else:
        env = clean_env() | {"WAYLAND_DISPLAY": "wayland-0", "QT_QPA_PLATFORM": "wayland"}
        code, _, err = await _run("spectacle", "-b", "-n", "-f", "-o", path, env=env)
        if not os.path.exists(path):
            raise RuntimeError(f"spectacle failed ({code}): {err.strip()[-300:]}")
    for old in sorted(glob.glob(os.path.join(SHOTS, "shot-*.png")))[:-KEEP_SHOTS]:
        os.remove(old)
    return path


# --- voice input ---------------------------------------------------------------------

class Recorder:
    def __init__(self):
        self.proc = None
        self.path = os.path.join(CACHE, "voice.wav")

    @property
    def active(self):
        return self.proc is not None and self.proc.returncode is None

    async def start(self):
        if self.active:
            return
        os.makedirs(CACHE, exist_ok=True)
        self.proc = await asyncio.create_subprocess_exec(
            "pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", self.path,
            env=clean_env(), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)

    async def stop(self):
        """Stop recording and return the transcript."""
        if not await self.cancel():
            raise RuntimeError("Not recording")
        return await transcribe(self.path)

    async def cancel(self):
        """Stop recording; returns whether it was recording."""
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return False
        proc.terminate()
        await reap(proc)
        return True


async def reap(proc, timeout=2.0, group=False):
    """Wait for a process we asked to stop, but never forever: a stuck child must not freeze the
    event loop that also reads the controller (v2: the Oct 18 'chords stop working' suspect)."""
    import signal
    try:
        await asyncio.wait_for(proc.wait(), timeout)
    except asyncio.TimeoutError:
        try:
            if group:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError):
            pass
        try:
            await asyncio.wait_for(proc.wait(), 1.0)
        except asyncio.TimeoutError:
            pass


async def transcribe(wav):
    if not (os.path.exists(WHISPER_BIN) and os.path.exists(WHISPER_MODEL)):
        raise RuntimeError("Voice input isn't installed (whisper-cli or model missing)")
    # Size the audio context to the clip: a 5 s question decodes ~2.5x faster than with the
    # default 30 s window. 4 threads beats 8 on the Deck (SMT siblings, and a game is running).
    try:
        import wave
        with wave.open(wav) as w:
            secs = w.getnframes() / w.getframerate()
        ctx = audio_ctx(secs)
    except Exception:
        ctx = 1500
    code, out, err = await _run(WHISPER_BIN, "-m", WHISPER_MODEL, "-f", wav, "-l", "en",
                                "-nt", "-np", "-t", "4", "-ac", str(ctx), timeout=120)
    if code != 0:
        raise RuntimeError(f"whisper failed: {err.strip()[-300:]}")
    text = " ".join(line.strip() for line in out.splitlines() if line.strip())
    # whisper marks silence/noise as [BLANK_AUDIO], (wind), etc.
    if text.strip("[]() .").upper() in ("", "BLANK_AUDIO", "SILENCE", "MUSIC"):
        return ""
    # Whisper's classic hallucinations on near-silence.
    if text.strip(" .!?").lower() in ("you", "thank you", "thanks for watching", "bye"):
        return ""
    # Game audio comes through as sound captions like "(footsteps)" or "[music]"; drop those.
    import re
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]|\*[^*]*\*|♪+", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if not re.search(r"[A-Za-z]{2}", text):
        return ""
    return collapse_repeats(text)


def audio_ctx(secs):
    """Whisper audio-context frames (50 per second) for a clip of `secs`.
    Job 979 (Ryan 2026-12-04 3:50 PM: "it keeps repeating over and over"): the old window (clip + 128 frames, floor
    256) left whisper too little room past the speech, and it looped the sentence: "Set this up for me. Set this up
    for me.", the RTL-SDR question 7 times. Clip + 256 frames, floor 384: 0/25 repeats vs 2/25, and faster."""
    return min(1500, max(384, -(-int(secs * 50 + 256) // 64) * 64))


def collapse_repeats(text):
    """Safety net for whisper's loop: the same sentence (or a 3+ word run) said back to back is kept once."""
    import re
    parts = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]
    key = lambda s: re.sub(r"[^a-z0-9' ]", "", s.lower()).strip()  # noqa: E731
    out = []
    for p in parts:
        if out and len(key(p).split()) >= 3 and key(p) == key(out[-1]):   # "Yes. Yes." is real speech
            continue
        out.append(p)
    text = " ".join(out)
    words = text.split()
    i = 0
    while i < len(words):
        for n in range(min(12, (len(words) - i) // 2), 2, -1):
            if [w.lower().strip(".,!?") for w in words[i:i + n]] == [w.lower().strip(".,!?") for w in words[i + n:i + 2 * n]]:
                del words[i + n:i + 2 * n]
                break
        else:
            i += 1
    return " ".join(words)


# --- spoken replies -------------------------------------------------------------------------

def speech_text(md):
    """Markdown reply -> something pleasant to hear: no code, symbols or link targets."""
    import re
    t = re.sub(r"```.*?```", " ", md, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"[*_>|#]|~~", "", t)
    t = re.sub(r"\s*\n+\s*", ". ", t)
    t = re.sub(r"\.\s*\.", ".", t)
    return re.sub(r"\s{2,}", " ", t).strip()


class Speaker:
    """Streams Piper speech to the speakers sentence by sentence (espeak-ng as a fallback).

    Either say(text) for a whole reply, or begin() / feed(sentence)... / end() to start talking
    while the reply is still being written."""

    def __init__(self):
        self.proc = None

    @staticmethod
    def available():
        return (os.path.exists(PIPER_BIN) and os.path.exists(PIPER_VOICE)) or shutil.which("espeak-ng") is not None

    @property
    def active(self):
        return self.proc is not None and self.proc.returncode is None

    async def begin(self):
        await self.stop()
        if os.path.exists(PIPER_BIN) and os.path.exists(PIPER_VOICE):
            # Piper speaks each stdin line as soon as it arrives.
            cmd = (f"'{PIPER_BIN}' --model '{PIPER_VOICE}' --output-raw --sentence_silence 0.15 2>/dev/null | "
                   "pw-play --rate 22050 --channels 1 --format s16 -")
        else:
            cmd = "espeak-ng -v en-us -s 165 --stdout | pw-play -"
        self.proc = await asyncio.create_subprocess_shell(
            cmd, env=clean_env(), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)

    def feed(self, text):
        text = speech_text(text)
        if text and self.active and not self.proc.stdin.is_closing():
            self.proc.stdin.write((text + "\n").encode())

    async def end(self):
        """No more text: let it finish speaking."""
        proc = self.proc
        if proc is None:
            return
        if not proc.stdin.is_closing():
            proc.stdin.close()
        await proc.wait()

    async def say(self, text):
        await self.begin()
        self.feed(text)
        await self.end()

    async def stop(self):
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return False
        import signal
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        await reap(proc, group=True)
        return True


# --- push-to-talk chord -------------------------------------------------------------------

# Steam Deck controller input report (hidraw, vendor interface): byte 2 == 0x09, then two
# little-endian button words at offsets 8 ("low") and 12 ("high"). Bits as in SDL's driver.
LOW_BITS = {
    0x1: "R2", 0x2: "L2", 0x4: "R1", 0x8: "L1", 0x10: "Y", 0x20: "B", 0x40: "X", 0x80: "A",
    0x100: "Up", 0x200: "Right", 0x400: "Left", 0x800: "Down", 0x1000: "View", 0x2000: "Steam",
    0x4000: "Menu", 0x8000: "L5", 0x10000: "R5", 0x20000: "Left pad", 0x40000: "Right pad",
    0x400000: "L3", 0x4000000: "R3",
}
HIGH_BITS = {0x200: "L4", 0x400: "R4", 0x40000: "QAM"}
NOISY_HIGH = 0x4000 | 0x8000  # stick touch sensors
NOISY_LOW = 0x80000 | 0x100000  # trackpad touch (not click)
BACK_BUTTONS = (0x8000 | 0x10000, 0x200 | 0x400)  # chords made only of these never reach games
PRESETS = {
    "l4r4": (0, 0x600), "l5r5": (0x18000, 0), "l4l5": (0x8000, 0x200), "r4r5": (0x10000, 0x400),
    "l4": (0, 0x200), "r4": (0, 0x400), "l5": (0x8000, 0), "r5": (0x10000, 0),
    "viewmenu": (0x1000 | 0x4000, 0), "l3r3": (0x400000 | 0x4000000, 0), "pads": (0x20000 | 0x40000, 0),
}


def chord_masks(spec):
    """'l4r4' or 'm:<low hex>:<high hex>' -> (low mask, high mask); (0, 0) means off."""
    if spec in PRESETS:
        return PRESETS[spec]
    if isinstance(spec, str) and spec.startswith("m:"):
        try:
            lo, hi = (int(x, 16) for x in spec[2:].split(":"))
            return lo, hi
        except ValueError:
            pass
    return 0, 0


def valid_chord(spec):
    return spec == "off" or chord_masks(spec) != (0, 0)


def chord_label(spec):
    lo, hi = chord_masks(spec)
    if not (lo or hi):
        return "Off"
    names = [n for b, n in HIGH_BITS.items() if hi & b] + [n for b, n in LOW_BITS.items() if lo & b]
    unknown = bin(lo & ~sum(LOW_BITS)).count("1") + bin(hi & ~sum(HIGH_BITS)).count("1")
    names += ["button"] * unknown
    return " + ".join(names)


def find_controller():
    """The hidraw node of the built-in controller's input interface, or None."""
    for dev in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            ev = open(os.path.join(dev, "device/uevent")).read()
        except OSError:
            continue
        if "28DE:00001205" in ev.upper() and "input2" in ev:
            return "/dev/" + os.path.basename(dev)
    return None


class ChordWatcher:
    """Reads the controller directly (alongside Steam, not instead of it) and reports when a
    button chord is pressed and released, even while a game has focus.

    `bindings` maps a role ("ask", "dictate") to a chord name; callbacks get the role."""

    # v2 watchdogs (job 967). The controller streams reports many times a second while awake, so a
    # silent file handle means it went stale (suspend/resume, Steam restart): reopen it. A jump between
    # wall time and monotonic time means the Deck slept: reopen and release anything "held".
    SILENCE_S = 2.0
    SLEEP_JUMP_S = 5.0
    CALLBACK_CAP_S = 90.0   # longest a down/up handler may run (transcription included)

    def __init__(self, on_down, on_up, log=None, finder=None, opener=None):
        self.on_down, self.on_up, self.log = on_down, on_up, log
        self.finder = finder or find_controller
        self.opener = opener or (lambda p: os.open(p, os.O_RDONLY | os.O_NONBLOCK))
        self.bindings = {}
        self.held = set()
        self.task = None
        self.dispatcher = None
        self.events = None
        self.words = (0, 0)  # latest (low, high) button words
        self.capturing = False
        self.dropped = 0          # reports that were not button reports (wrong mode/format)
        self.reopens = 0
        self._drop_logged = time.monotonic()

    def start(self):
        if not self.task:
            self.events = asyncio.Queue()
            self.dispatcher = asyncio.create_task(self._dispatch())
            self.task = asyncio.create_task(self._run())

    async def stop(self):
        for t in (self.task, self.dispatcher):
            if t:
                t.cancel()
        self.task = self.dispatcher = None

    async def _guarded(self, kind, role):
        fn = self.on_down if kind == "down" else self.on_up
        try:
            await asyncio.wait_for(fn(role), self.CALLBACK_CAP_S)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            if self.log:
                self.log(f"chord {role} {kind}: handler took over {self.CALLBACK_CAP_S:.0f}s, dropped")
        except Exception as e:
            if self.log:
                self.log(f"chord {role} {kind}: handler failed: {e!r}")

    async def _dispatch(self):
        """Start each handler as its own task, in press order, OFF the reader. A slow or stuck handler
        (speech that won't stop, a long transcription) can no longer stop the controller from being
        read, and a release is seen while the press handler is still waiting out the tap window
        (before v2 the reader awaited the press handler, so a quick tap was never seen as a tap)."""
        while True:
            kind, role = await self.events.get()
            asyncio.create_task(self._guarded(kind, role))
            await asyncio.sleep(0)  # let it reach its first await before the next event starts

    def _emit(self, kind, role):
        if self.events is not None:
            self.events.put_nowait((kind, role))

    def _release_all(self):
        for role in list(self.held):
            self.held.discard(role)
            self._emit("up", role)

    async def _run(self):
        loop = asyncio.get_running_loop()
        while True:
            path = self.finder()
            fd = None
            pause = 3
            try:
                if not path:
                    raise OSError("controller not found")
                fd = self.opener(path)
                q = asyncio.Queue(maxsize=8)
                skew = time.time() - time.monotonic()

                def readable():
                    try:
                        data = os.read(fd, 64)
                    except BlockingIOError:
                        return
                    except OSError as e:
                        q.put_nowait(e)
                        return
                    if q.full():
                        q.get_nowait()  # only the latest state matters
                    q.put_nowait(data)

                loop.add_reader(fd, readable)
                try:
                    while True:
                        try:
                            data = await asyncio.wait_for(q.get(), self.SILENCE_S)
                        except asyncio.TimeoutError:
                            pause = 0.5
                            raise OSError(f"no controller reports for {self.SILENCE_S:.0f}s")
                        now_skew = time.time() - time.monotonic()
                        if abs(now_skew - skew) > self.SLEEP_JUMP_S:
                            pause = 0.5
                            raise OSError("resumed from sleep")
                        if isinstance(data, Exception):
                            raise data
                        await self._report(data)
                finally:
                    loop.remove_reader(fd)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # unplugged, suspended, stale handle, permissions: try again shortly
                self.reopens += 1
                if self.log and (pause >= 3 or self.reopens <= 3 or self.reopens % 100 == 0):
                    self.log(f"chord watcher: {e} (reopen #{self.reopens})")
                self._release_all()
                await asyncio.sleep(pause)
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

    async def capture(self, timeout=10.0, hold=1.0):
        """Wait for the user to hold a new button combination; returns its 'm:lo:hi' spec or None."""
        self.capturing = True
        for role in list(self.held):  # release anything bound so it doesn't fire meanwhile
            self.held.discard(role)
            self._emit("up", role)
        try:
            base_lo, base_hi = self.words
            deadline = time.monotonic() + timeout
            cand, since = None, 0.0
            while time.monotonic() < deadline:
                lo, hi = self.words
                cur = (lo & ~base_lo & ~NOISY_LOW, hi & ~base_hi & ~NOISY_HIGH)
                if cur != (0, 0) and cur == cand:
                    if time.monotonic() - since >= hold:
                        # wait for release so the combo doesn't trigger right after binding
                        while any(self.words[i] & cand[i] for i in range(2)) and time.monotonic() < deadline + 5:
                            await asyncio.sleep(0.05)
                        return f"m:{cand[0]:x}:{cand[1]:x}"
                elif cur != cand:
                    cand, since = cur, time.monotonic()
                await asyncio.sleep(0.03)
            return None
        finally:
            self.capturing = False

    async def _report(self, d):
        if len(d) < 16 or d[0] != 0x01 or d[2] != 0x09:
            self.dropped += 1
            if self.log and time.monotonic() - self._drop_logged > 60:
                self._drop_logged = time.monotonic()
                self.log(f"chord watcher: {self.dropped} non-button reports so far (type 0x{d[2] if len(d) > 2 else 0:02x})")
            return
        lo, hi = int.from_bytes(d[8:12], "little"), int.from_bytes(d[12:16], "little")
        self.words = (lo, hi)
        if self.capturing:
            return
        for role, chord in self.bindings.items():
            mlo, mhi = chord_masks(chord)
            down = bool(mlo or mhi) and (lo & mlo) == mlo and (hi & mhi) == mhi
            if down != (role in self.held):
                if self.log:
                    self.log(f"chord {role} {'down' if down else 'up'}")
                if down:
                    self.held.add(role)
                else:
                    self.held.discard(role)
                self._emit("down" if down else "up", role)


# --- status ---------------------------------------------------------------------------

def battery():
    for bat in glob.glob("/sys/class/power_supply/BAT*"):
        try:
            cap = open(f"{bat}/capacity").read().strip()
            status = open(f"{bat}/status").read().strip().lower()
            return f"{cap}% ({status})"
        except OSError:
            continue
    return None
