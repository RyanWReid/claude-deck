import asyncio
import base64
import json
import os
import re
import sys
import time
import uuid

import decky

sys.path.insert(0, decky.DECKY_PLUGIN_DIR)
import deck_tools  # noqa: E402
import consent  # noqa: E402  (v2: spoken ask = yes, saves first)
import tailnet  # noqa: E402  (v2: Tailscale status, Library toggle, proxy to the box)
import repair  # noqa: E402  (job 973: Repair button + auto repair after a SteamOS/Decky update)
import offline  # noqa: E402  (job 988: the small model on the Deck, no Claude, no internet)

HOME = decky.DECKY_USER_HOME
OAUTH_TOKEN_FILE = f"{HOME}/.local/state/claude-deck/secrets/oauth_token"
CLAUDE = os.path.join(HOME, ".local/bin/claude")
STATE_FILE = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "state.json")
CHATS_DIR = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "chats")  # history of past chats, one file each
MCP_CONFIG = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "mcp.json")
BOX = os.environ.get("CLAUDE_DECK_BOX", "https://ai-box.tail9d1de9.ts.net:8473")  # v2: Ryan's box (deckmcp.py)
BOX_MCP_URL = BOX + "/mcp"
STEAM_MCP = os.path.join(decky.DECKY_PLUGIN_DIR, "steam_mcp.py")
MAX_HISTORY = 400

# Permission presets shown in the UI, mapped to Claude Code permission modes.
MODES = {"ask": "default", "edits": "acceptEdits", "plan": "plan", "auto": "auto", "trust": "bypassPermissions"}
MODELS = ("default", "opus", "fable", "sonnet", "haiku")
THEMES = ("claude", "midnight", "tokyo", "minecraft", "steamos")
VOICES = ("off", "voice", "always")
# Hold-to-talk and dictation chords: presets like "l4r4", "off", or recorded "m:<low>:<high>" masks.
GAMES_DIR = os.path.join(HOME, ".local/share/claude-deck/games")  # per-game notes Claude keeps
REPO = "RyanWReid/claude-deck"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
VOICE_FILES = {  # what setup_voice downloads into ~/.local/share/claude-deck
    "piper": "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_x86_64.tar.gz",
    "voice": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
    "whisper_model": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin",
}
TAP_SECONDS = 0.3  # a press shorter than this isn't a question  # spoken replies: never, when you talked, every reply
VOICE_HINT = ("voice. Your reply will be read aloud, so answer in one to three short spoken "
              "sentences with no lists, headings or code unless the user asks for detail.")

# Runs without a card. Everything else that changes something asks first (in "ask" mode).
SAFE_TOOLS = [
    "Read", "Glob", "Grep", "WebSearch", "WebFetch", "TodoWrite", "Task", "Agent",
    "mcp__steam__list_games", "mcp__steam__game_info", "mcp__steam__running_games",
    "mcp__steam__get_performance", "mcp__steam__set_performance", "mcp__steam__list_compat_tools",
    "mcp__steam__set_compat_tool", "mcp__steam__set_launch_options", "mcp__steam__launch_game",
    "mcp__steam__screenshot", "mcp__steam__sign_in", "mcp__steam__backup_saves", "mcp__steam__list_backups",
    "Bash(flatpak list*)", "Bash(flatpak info*)", "Bash(flatpak search*)", "Bash(df *)", "Bash(free*)",
    "Bash(ps *)", "Bash(uptime*)", "Bash(ip addr*)", "Bash(nmcli*)", "Bash(cat /sys/*)", "Bash(sensors*)",
    "Edit(~/.local/share/claude-deck/games/**)", "Write(~/.local/share/claude-deck/games/**)",
    "Bash(systemctl --user list-*)", "Bash(systemctl --user status *)", "Bash(journalctl --user *)",
    # v2: the box's read tools (writes go through consent.py: announced when spoken, a card when typed)
    "mcp__box__box_status", "mcp__box__read_result", "mcp__box__search_everything", "mcp__box__job_status",
    "mcp__box__needs_list", "mcp__box__videos_board", "mcp__box__calendar_week", "mcp__box__memory_context",
    "mcp__box__memory_read", "mcp__box__skills_search", "mcp__box__skill_read",
    # job 970: open apps and music (his ask is his yes; nothing here deletes anything)
    "mcp__steam__list_apps", "mcp__steam__open_app", "mcp__steam__music",
    "mcp__steam__save_media",  # job 973: saves into ~/Music or ~/Videos only, never overwrites a system file
]
DENY_TOOLS = ["Read(~/.ssh/**)", "Read(~/.claude/.credentials.json)", "Read(~/.local/state/claude-deck/secrets/**)"]

# Hard policy, enforced by a PreToolUse hook callback so no mode can bypass it.
DENY_BASH = [
    (re.compile(r"(^|[\s;&|(`])(sudo|pkexec|doas|su)\s"), "root access is off-limits from the plugin"),
    (re.compile(r"steamos-readonly\s+disable"), "unlocking the read-only OS partition"),
    (re.compile(r"(^|[\s;&|])passwd\b"), "changing passwords"),
    (re.compile(r"\b(mkfs|wipefs|fdisk|parted)\b|\bdd\b[^\n]*\bof=/dev/"), "disk formatting/partitioning"),
    (re.compile(r"rm\s+(-\w*\s+)*(/|~|\$HOME|/home/deck)/?(\s|$)"), "deleting the home or root directory"),
]
ASK_BASH = re.compile(r"(^|[\s;&|(])(rm|rmdir|shred|systemctl|reboot|poweroff|shutdown|kill|pkill|killall)\b"
                      r"|flatpak\s+(uninstall|remove)|steamos-update|>\s*~?/?\S*\.(vdf|acf)\b")

def _core_card():
    """The short core card (job 970, Ryan 2026-12-04: a short core card + skills loaded only when the ask matches)."""
    with open(os.path.join(decky.DECKY_PLUGIN_DIR, "core.md"), encoding="utf-8") as f:
        return f.read().strip()


SYSTEM_PROMPT = _core_card()
DECK_SKILLS = ("deck-apps-music", "game-help", "optimize", "install", "box-link", "save-media")


def sync_skills(home=None, src=None):
    """Copy the plugin's own skills into ~/.claude/skills (only these five; nothing else there is touched).
    Returns the names written."""
    src = src or os.path.join(decky.DECKY_PLUGIN_DIR, "skills")
    dst = os.path.join(home or HOME, ".claude", "skills")
    done = []
    for name in DECK_SKILLS:
        f = os.path.join(src, name, "SKILL.md")
        if not os.path.isfile(f):
            continue
        os.makedirs(os.path.join(dst, name), exist_ok=True)
        with open(f, encoding="utf-8") as a, open(os.path.join(dst, name, "SKILL.md"), "w", encoding="utf-8") as b:
            b.write(a.read())
        done.append(name)
    return done


# Claude Code's ways of saying the login is gone (expired OAuth, logged out, bad key).
_AUTH_RE = re.compile(r"Failed to authenticate|OAuth (session|token)[^\n]*(expired|revoked|invalid)|"
                      r"authentication_failed|Not logged in|Please run /login|Invalid API key|invalid x-api-key", re.I)
_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]")
# Start fresh (job 973, Ryan 2026-12-04 1:06 AM): said or typed, these start a clean chat; the old one stays in Chats.
# "dart/art/star fresh": what Whisper heard on the real Deck when the first sound was clipped
FRESH_RE = re.compile(r"^\W*(new chat|(start|dart|art|star) (a )?fresh( chat)?|fresh start|start over|reset( the)?( chat)?)\W*$", re.I)
REFUSE_RE = re.compile(r"^(Sorry, )?(I can't|I cannot|I'm not able to|I am not able to|I won't) (help|do|assist|comply|"
                       r"continue|provide|share|give|create|write|make|take part|engage)\b", re.I)
# job 988: when Claude can't answer (limit hit, signed out, no internet) the caption offers Offline instead of failing.
LIMIT_RE = re.compile(r"usage limit|rate.?limit|limit reached|over its limit|out of (extra )?usage|credit balance|"
                      r"signed out|no internet|ENOTFOUND|EAI_AGAIN|getaddrinfo", re.I)
HANG_S = 120      # a turn with no event for this long counts as stuck
LOOP_REPEATS = 3  # the same step this many times in a row counts as a loop
FRESH_BUTTON = "m:80:0"  # the A button, listened for only while "Start fresh?" is on the caption
FRESH_OFFER_S = 10
SIGNED_OUT_MSG = "You're signed out of Claude. Tap Sign in at the top, then send your message again."


def _clip(s, n):
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


_WHY = [  # v2: Claude's exit text -> one plain sentence for the caption (first match wins)
    (_AUTH_RE, SIGNED_OUT_MSG),
    (re.compile(r"ENOSPC|No space left", re.I), "Claude didn't start: the Deck's disk is full."),
    (re.compile(r"ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ECONNRESET|ETIMEDOUT|getaddrinfo|network|offline", re.I),
     "Claude didn't start: no internet."),
    (re.compile(r"No conversation found", re.I), "That chat was gone, so I started a new one. Ask again."),
    (re.compile(r"rate.?limit|usage limit|overloaded|529", re.I), "Claude is busy or over its limit right now. Try again in a minute."),
]


def why_exited(text, code=None):
    """A sentence Ryan can act on, from what the CLI printed before it exited."""
    text = (text or "").strip()
    for rx, msg in _WHY:
        if rx.search(text):
            return msg
    if text:
        return "Claude stopped: " + _clip(text.splitlines()[-1], 200)
    return f"Claude stopped without saying why (exit code {code}). It's in the Decky log."


STEP_LABELS = {
    "mcp__steam__list_games": "Looked through your library", "mcp__steam__game_info": "Checked game details",
    "mcp__steam__running_games": "Checked what's running", "mcp__steam__get_performance": "Read performance settings",
    "mcp__steam__set_performance": "Changed performance settings", "mcp__steam__list_compat_tools": "Listed Proton versions",
    "mcp__steam__set_compat_tool": "Changed the Proton version", "mcp__steam__set_launch_options": "Set launch options",
    "mcp__steam__launch_game": "Launched a game", "mcp__steam__stop_game": "Stopped a game",
    "mcp__steam__screenshot": "Looked at your screen", "mcp__steam__sign_in": "Asked you to sign in",
    "mcp__steam__steam_js": "Worked inside Steam", "WebSearch": "Searched the web", "WebFetch": "Read a web page",
    "Read": "Read a file", "Write": "Wrote a file", "Edit": "Edited a file", "Glob": "Looked for files",
    "Grep": "Searched files", "TodoWrite": "Updated its to-do list", "Task": "Started a helper", "Agent": "Started a helper",
}


def _step_label(name, inp):
    """Plain-English one-liner for a tool step; the raw command goes in the details."""
    inp = inp if isinstance(inp, dict) else {}
    desc = (inp.get("description") or "").strip()
    if desc and name not in ("Task", "Agent"):
        return _clip(desc[0].upper() + desc[1:], 90)
    if name in ("Read", "Write", "Edit") and inp.get("file_path"):
        return f"{STEP_LABELS[name]}: {os.path.basename(inp['file_path'])}"
    if name == "WebSearch" and inp.get("query"):
        return _clip(f"Searched the web for “{inp['query']}”", 90)
    if name == "mcp__steam__launch_game" or name == "mcp__steam__game_info":
        return STEP_LABELS[name]
    return STEP_LABELS.get(name) or ("Ran a command" if name == "Bash" else _pretty_tool(name))


def _tool_summary(name, inp):
    if not isinstance(inp, dict):
        return ""
    for key in ("command", "file_path", "pattern", "url", "query", "description", "code"):
        if key in inp:
            return _clip(inp[key], 160)
    return _clip(json.dumps(inp), 160) if inp else ""


def _pretty_tool(name):
    return name.replace("mcp__steam__", "steam.")


def _env():
    env = dict(os.environ)
    # Decky's bundled Python leaks its own library paths; they break normal binaries.
    for k in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    uid = os.getuid()
    env.update({
        "HOME": HOME,
        "USER": "deck",
        "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus",
        "DISPLAY": env.get("DISPLAY", ":0"),
        "TERM": "dumb",
        # Lets user hooks tell plugin turns apart (e.g. skip desktop notifications; we toast ourselves).
        "CLAUDE_DECK_PLUGIN": "1",
        # sign_in blocks until the user finishes logging in (up to 15 min).
        "MCP_TOOL_TIMEOUT": "1000000",
    })
    # Optional long-lived token from `claude setup-token`; survives the OAuth logouts that /login can't.
    try:
        with open(OAUTH_TOKEN_FILE) as f:
            token = f.read().strip()
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    except OSError:
        pass
    return env


def _transcript_exists(sid):
    """True if Claude Code still has the transcript `--resume sid` would load (cwd is HOME)."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
    slug = re.sub(r"[^A-Za-z0-9]", "-", HOME)
    return os.path.exists(os.path.join(base, "projects", slug, f"{sid}.jsonl"))


def _ssl():
    """Decky's bundled Python has no CA bundle; use the system's."""
    import ssl
    for ca in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ca-certificates/extracted/tls-ca-bundle.pem"):
        if os.path.exists(ca):
            return ssl.create_default_context(cafile=ca)
    return ssl.create_default_context()


def _box_call(method, path, body=None, st=None, timeout=15):
    """job 986: one JSON call to the box's Deck door (deckmcp), through tailscaled's local proxy."""
    import urllib.request
    req = urllib.request.Request(BOX + path, method=method, headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with tailnet.opener(st or {}, _ssl()).open(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


BRAINS = ("local", "box", "offline")
BOX_POLL_S = 0.8
BOX_TURN_MAX_S = 30 * 60
BOX_LOST_S = 45   # no answer from the box this long mid-turn: say so and stop waiting


async def _record_on_box(question, answer, game="", st=None):
    """POST one Deck turn to the box (deckmcp /deck/turn), through tailscaled's local proxy (userspace
    Tailscale has no tunnel). Off the tailnet this just fails quietly."""
    import urllib.request

    def post():
        req = urllib.request.Request(BOX + "/deck/turn", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"question": question[:2000], "answer": answer[:4000], "game": game}).encode())
        with tailnet.opener(st or {}, _ssl()).open(req, timeout=8) as r:
            return r.status
    try:
        await asyncio.get_running_loop().run_in_executor(None, post)
    except Exception as e:  # noqa: BLE001
        decky.logger.info("box record skipped: %s", _clip(e, 160))


def _hook_out(decision, reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": decision, "permissionDecisionReason": reason}}


def deck_policy(inp):
    """PreToolUse hook: hard denies and forced approval cards. {} means no opinion."""
    tool = inp.get("tool_name", "")
    ti = inp.get("tool_input") or {}

    def out(decision, reason):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "permissionDecision": decision, "permissionDecisionReason": reason}}

    if tool == "Bash":
        cmd = ti.get("command", "")
        if "distrobox enter" not in cmd:
            for rx, why in DENY_BASH:
                if rx.search(cmd):
                    return out("deny", f"Blocked by Deck policy: {why}.")
        if ASK_BASH.search(cmd) and inp.get("permission_mode") != "bypassPermissions":
            return out("ask", "Deletes, stops or changes system state.")
    elif tool == "mcp__steam__steam_js" and inp.get("permission_mode") != "bypassPermissions":
        if re.search(r"Uninstall|Delete|Remove|SetSetting|Terminate|Shutdown|Restart|Factory", ti.get("code", "")):
            return out("ask", "Changes Steam settings or removes something.")
    return {}


async def _image_block(path):
    """Screenshot as an inline image block, re-encoded to JPEG to keep it small."""
    data, media = None, "image/png"
    jpg = path.rsplit(".", 1)[0] + ".jpg"
    try:
        p = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-loglevel", "error", "-i", path, "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", jpg,
            env=deck_tools.clean_env(), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        if await asyncio.wait_for(p.wait(), 20) == 0 and os.path.exists(jpg):
            path, media = jpg, "image/jpeg"
    except Exception:
        pass
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


class Plugin:
    async def _main(self):
        try:  # job 970: the plugin's skills live in ~/.claude/skills; Claude loads one only when the ask matches
            decky.logger.info("skills synced: %s", ", ".join(sync_skills()))
        except OSError as e:
            decky.logger.info("skills sync failed: %s", e)
        self.proc = None
        self.reader = None
        self.ready = None  # future resolved once `initialize` answers
        self.ctrl = {}  # control request id -> future
        self.asks = {}  # pending approval cards: request id -> card
        # Busy tracking. The CLI may fold several queued messages into one turn (one result, one
        # echo), so track what it has taken (echoes) and the turn itself, not result counts.
        self.inflight = 0  # user messages written and not yet taken into a turn
        self.turn_active = False
        self.turn_spoken = False
        self.turn_t0 = time.time()   # v2: when the current turn started (saves-first looks for backups since)
        self.last_heard = ""         # v2: the last spoken question (consent needs >= 2 real words)
        self.pending = None          # v2: {"kind": "announce"|"confirm", "fut": Future} while a change waits on Ryan
        self.stopping = False
        self.running = False
        self.session_id = None
        self.history = []
        self.usage = None
        self.info = {}
        self.mode = "ask"
        self.model = "default"
        self.theme = "claude"
        self.voice = "voice"
        self.spoken = []  # per queued user message: was it spoken?
        self.turn_text = []  # Claude's text so far in the current turn
        self.turn_question = []  # v2: what Ryan asked in the current turn (for the Studio record)
        self.last_game = ""
        self.tts_buf = ""  # streamed reply text not yet spoken
        self.tts_on = False  # speaking this turn as it streams
        self.tts_code = False  # inside a code block (not spoken)
        self.speaker = deck_tools.Speaker()
        self.ptt = "l4r4"
        self.dictate = "l5r5"
        self.chats = {}  # session id -> {title, appid, game, updated}
        self.chat_meta = {}  # meta for the current chat until it has a session id
        self.game_threads = True  # questions asked in a game go to that game's own chat
        self.login_proc = None
        self.auth_lost = False  # this turn failed because the login is gone
        self.ptt_role = None
        self.caption_up = False  # the over-game caption is showing (frontend tells us)
        self.ptt_t0 = 0
        self.ptt_shot = None
        self.remote_url = None
        self.recorder = deck_tools.Recorder()
        self.ts = {}               # v2: last Tailscale status (tailnet.parse_status + box_ok)
        self.proc_proxy = False    # v2: the Claude process was started with tailscaled's proxy
        self.proxy_stale = False   # v2: Tailscale changed since; restart Claude before the next message
        self.ensure_lock = asyncio.Lock()
        self.ts_shortcut = 0
        self.glance = {}           # v2: box Needs you + jobs for the panel
        self._load()
        try:
            tailnet.write_toggle(HOME)  # what the "Tailscale" entry in the Library runs
        except OSError as e:
            decky.logger.info("tailscale toggle not written: %s", e)
        self.ts_task = asyncio.create_task(self._ts_watch())
        self.repair_task = asyncio.create_task(self._repair_after_update())
        self.last_ev_t = time.monotonic()
        self.offered_turn = None   # the turn the "Start fresh?" offer was made for (once per turn)
        self.offer_action = "fresh"  # job 988: what A does while an offer is up: "fresh" or "offline"
        self.offline_msgs = []       # job 988: the Offline conversation (kept short)
        self.studio_summary = getattr(self, "studio_summary", "")  # job 988: last Studio summary read online (saved), for Offline
        self.recent_steps = []
        self.hang_task = asyncio.create_task(self._hang_watch())
        self.chords = deck_tools.ChordWatcher(self._ptt_down, self._ptt_up, decky.logger.info)
        self._bind_chords()
        self.chords.start()
        with open(MCP_CONFIG, "w") as f:
            json.dump({"mcpServers": {
                "steam": {"command": "/usr/bin/python3", "args": [STEAM_MCP]},
                # v2: the box's brain over the tailnet (Tailscale identity, no token on the Deck)
                "box": {"type": "http", "url": BOX_MCP_URL}}}, f)
        decky.logger.info("Claude plugin loaded (session %s)", self.session_id)

    async def _unload(self):
        await self.chords.stop()
        self.ts_task.cancel()
        self.repair_task.cancel()
        self.hang_task.cancel()
        await self.recorder.cancel()
        await self.speaker.stop()
        await self._kill()

    # --- persistence ---------------------------------------------------------
    def _load(self):
        # job 986 (Ryan 4:56 PM): "Local" = the Deck's own Claude (default), "box" = the Studio chat session answers.
        self.brain, self.box_context = "local", True
        self.ctx_sid, self.ctx_last = None, 0
        try:
            with open(STATE_FILE) as f:
                data = json.load(f)
            self.session_id = data.get("session_id")
            self.history = data.get("history", [])
            self.usage = data.get("usage")
            self.mode = data.get("mode", "ask") if data.get("mode") in MODES else "ask"
            self.model = data.get("model", "default") if data.get("model") in MODELS else "default"
            self.theme = data.get("theme") if data.get("theme") in THEMES else "claude"
            self.voice = data.get("voice") if data.get("voice") in VOICES else "voice"
            self.ptt = data.get("ptt") if deck_tools.valid_chord(data.get("ptt")) else "l4r4"
            self.dictate = data.get("dictate") if deck_tools.valid_chord(data.get("dictate")) else "l5r5"
            self.chats = data.get("chats", {})
            self.chat_meta = data.get("chat_meta", {})
            self.game_threads = data.get("game_threads", True)
            self.ts_shortcut = int(data.get("ts_shortcut") or 0)  # v2: Library entry added once (appid)
            self.brain = data.get("brain") if data.get("brain") in BRAINS else "local"
            self.box_context = data.get("box_context", True) is not False
            self.studio_summary = str(data.get("studio_summary") or "")[-2500:]  # job 988: Offline keeps it across restarts
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"session_id": self.session_id, "history": self.history, "usage": self.usage,
                       "mode": self.mode, "model": self.model, "theme": self.theme,
                       "voice": self.voice, "ptt": self.ptt,
                       "dictate": self.dictate, "chats": self.chats, "chat_meta": self.chat_meta,
                       "game_threads": self.game_threads, "ts_shortcut": self.ts_shortcut,
                       "brain": self.brain, "box_context": self.box_context,
                       "studio_summary": getattr(self, "studio_summary", "")}, f)
        os.replace(tmp, STATE_FILE)

    async def repair(self, fix=True):
        """Settings > Repair: check everything claude-deck adds to the Deck; with fix, put back what is missing."""
        import steam_mcp  # the CEF bridge (aiohttp), loaded only when needed
        res = await repair.run(bool(fix), steam_mcp.cdp_eval, sync_skills)
        if fix:
            repair.remember(self._versions(), res)
        decky.logger.info("repair fix=%s ok=%s fixed=%s", fix, res["ok"], res["fixed"])
        return res

    def _versions(self):
        return repair.versions(decky_version=str(getattr(decky, "DECKY_VERSION", "")))

    async def _repair_after_update(self):
        """After a SteamOS or Decky update, run Repair once by itself (Steam needs a moment after boot)."""
        try:
            now = self._versions()
            if not repair.changed_since_last(now):
                return
            await asyncio.sleep(30)
            res = await self.repair(True)
            if res["fixed"]:
                await self._push("info", "Repaired after an update: " + ", ".join(res["fixed"]))
        except Exception as e:  # never let a repair problem stop the plugin
            decky.logger.info("auto repair failed: %s", e)

    async def start_fresh(self, why="asked"):
        """New chat with only the core card (the old one stays in Chats), then re-check the box link."""
        self.chords.bindings.pop("fresh", None)
        await self.new_chat()
        self.asks = {}  # cards from the old chat (its question, its OK) go with it
        try:
            st = await self._ts_status(check_box=True)
            link = "box link ok" if (st or {}).get("box_ok") else "box not reachable, local mode"
        except Exception as e:  # the check must not block a fresh start
            link = f"box link not checked ({_clip(e, 80)})"
        decky.logger.info("start fresh (%s): %s", why, link)
        await self._push("info", f"New chat. {link[0].upper() + link[1:]}.")
        await decky.emit("claude_ptt", {"phase": "fresh", "text": f"Fresh chat. {link[0].upper() + link[1:]}."})
        return True

    async def _offer_fresh(self, why, action="fresh"):
        """On an error, refusal, loop or hang: the caption asks "Start fresh?" and A says yes for a few seconds.
        job 988: on a limit / sign-out / no-internet error it offers Offline instead (action "offline")."""
        turn = len(getattr(self, "turn_question", None) or [])
        if self.offered_turn == turn:
            return
        self.offered_turn = turn
        self.offer_action = action
        self.chords.bindings["fresh"] = FRESH_BUTTON
        ask = "Switch to Offline? Press A" if action == "offline" else "Start fresh? Press A"
        await decky.emit("claude_ptt", {"phase": "offer_fresh", "text": f"{why} {ask}"})
        await asyncio.sleep(FRESH_OFFER_S)
        if self.chords.bindings.get("fresh") == FRESH_BUTTON:
            self.chords.bindings.pop("fresh", None)

    def _watch_entry(self, kind, text):
        """What makes us offer a fresh start (called for every entry shown)."""
        why = None
        if kind == "user":
            self.recent_steps = []
        elif kind == "error":
            why = "That failed."
        elif kind == "assistant" and REFUSE_RE.search(text or ""):
            why = "Claude said no."
        elif kind == "tool":
            self.recent_steps = (self.recent_steps + [text])[-LOOP_REPEATS:]
            if len(self.recent_steps) == LOOP_REPEATS and len(set(self.recent_steps)) == 1:
                why = "Looks stuck in a loop."
        lim = kind == "error" or (kind == "assistant" and len(text or "") < 200)   # the CLI prints "...limit reached" as a reply
        if getattr(self, "brain", "local") != "offline" and lim and LIMIT_RE.search(text or "") and offline.installed():
            asyncio.create_task(self._offer_fresh(_clip(text, 90), "offline"))
        elif why:
            asyncio.create_task(self._offer_fresh(why))

    async def _hang_watch(self):
        while True:
            await asyncio.sleep(10)
            try:
                if self.turn_active and time.monotonic() - self.last_ev_t > HANG_S:
                    await self._offer_fresh("No answer for two minutes.")
            except Exception as e:
                decky.logger.info("hang watch: %s", e)

    async def _push(self, kind, text, **extra):
        self._watch_entry(kind, text)
        entry = {"kind": kind, "text": text, "ts": time.time(), **extra}
        self.history.append(entry)
        del self.history[:-MAX_HISTORY]
        self._save()
        await decky.emit("claude_event", entry)

    async def _set_running(self, value):
        if value != self.running:
            self.running = value
            await decky.emit("claude_status", value)

    # --- frontend API ----------------------------------------------------------
    async def get_state(self):
        return {"history": self.history, "running": self.running, "asks": list(self.asks.values()),
                "usage": self.usage, "mode": self.mode, "model": self.model, "theme": self.theme,
                "voice": self.voice, "can_speak": self.speaker.available(), "speaking": self.speaker.active,
                "ptt": self.ptt, "dictate": self.dictate, "game_threads": self.game_threads,
                "chat_title": self.chat_meta.get("title"), "chat_game": self.chat_meta.get("game"),
                "ptt_label": deck_tools.chord_label(self.ptt), "dictate_label": deck_tools.chord_label(self.dictate),
                "remote_url": self.remote_url, "account": self.info.get("account"), "tailscale": self.ts, "glance": self.glance,
                "brain": self.brain, "box_context": self.box_context}

    async def send(self, prompt, context=None, screenshot=None, spoken=False):
        """Post a message. If Claude is busy it is answered next, like a chat.

        `context` is Deck status gathered by the frontend; `screenshot` a path from snap().
        Both reach Claude but only the typed text shows in the chat."""
        prompt = (prompt or "").strip()
        if not prompt and not screenshot:
            return False
        if prompt and FRESH_RE.match(prompt):  # hold-to-talk attaches a screenshot; the words still win
            return await self.start_fresh("spoken" if spoken else "typed")
        await self._game_thread(context)
        shown = prompt or "What's on my screen?"
        self.turn_question = (getattr(self, "turn_question", None) or [])[-3:] + [shown]
        self.last_game = str((context or {}).get("Running game", ""))[:120]
        self._note_chat(shown, context)
        await self._push("user", shown, **({"image": True} if screenshot else {}))
        # job 986 (Ryan 12-04 4:41 PM: "no context between Deck and the Studio"): when the box answers, the Studio chat's own
        # session replies (same brain, same conversation, the Deck's tools over ssh). The Deck's Claude is the offline fallback.
        if self.brain == "box" and self.ts.get("box_ok") and await self._box_send(shown, context, screenshot, spoken):
            return True
        if self.brain == "offline":
            await self._offline_send(shown, context, spoken)
            return True
        studio = await self._studio_context() if self.brain == "local" and self.box_context else ""
        content = []
        if screenshot:
            try:
                content.append(await _image_block(screenshot))
            except OSError as e:
                await self._push("tool_error", f"Couldn't attach the screenshot: {e}")
        if spoken and self.voice != "off":
            context = dict(context or {}, Input=VOICE_HINT)
        content.append({"type": "text", "text": (studio + "\n\n" if studio else "") + self._with_context(shown, context)})
        try:
            await self._ensure()
            self._write({"type": "user", "message": {"role": "user", "content": content},
                         "parent_tool_use_id": None, "session_id": ""})
            self.inflight += 1
            self.spoken.append(bool(spoken))
            if spoken:
                self.last_heard = prompt
            await self._set_running(True)
        except Exception as e:
            decky.logger.exception("send failed")
            await self._push("error", _clip(e, 400) if "Claude" in str(e) else f"Couldn't reach Claude: {_clip(e, 400)}")
        return True

    async def _offline_send(self, shown, context, spoken):
        """job 988: answer with the small model on the Deck (no Claude, no internet). Spoken like any reply."""
        self.inflight += 1
        await self._set_running(True)
        t0 = time.time()
        try:
            if not offline.installed():
                await self._push("error", "Offline isn't set up on this Deck yet.")
                return
            if not await asyncio.to_thread(offline.ready):
                await decky.emit("claude_ptt", {"phase": "step", "text": f"Starting {offline.MODEL_NAME} on the Deck"})
                if not await offline.start():
                    await self._push("error", "The offline model didn't start. It's in the Decky log.")
                    return
            await decky.emit("claude_ptt", {"phase": "step", "text": f"Thinking on the Deck ({offline.MODEL_NAME})"})
            ctx = {k: v for k, v in (context or {}).items() if v not in (None, "") and k != "Input"}
            sys_txt = offline.SYSTEM + ("\n" + VOICE_HINT if spoken and self.voice != "off" else "")
            if ctx:
                sys_txt += "\nDeck right now: " + "; ".join(f"{k}: {v}" for k, v in ctx.items())[:600]
            if self.studio_summary:
                sys_txt += "\n\nThe last Studio summary read while online (may be out of date):\n" + self.studio_summary[:2500]
            self.offline_msgs = (self.offline_msgs + [{"role": "user", "content": shown}])[-offline.HISTORY:]
            text, stats = await asyncio.to_thread(offline.chat, [{"role": "system", "content": sys_txt}] + self.offline_msgs)
            decky.logger.info("offline reply: %s", stats)
            self.offline_msgs.append({"role": "assistant", "content": text})
            tts = self.voice == "always" or (self.voice == "voice" and spoken)
            await self._push("assistant", text or "(no answer)")
            if tts and text:
                self.tts_on, self.tts_buf, self.tts_code = True, "", False
                await self.speaker.begin()
                await decky.emit("claude_speaking", True)
                self._tts_stream(text + "\n", flush=True)
                self._tts_stream("", flush=True)
                self.tts_on = False
                asyncio.create_task(self._tts_finish())
            secs = time.time() - t0
            await self._push("done", f"{secs:.0f}s · {stats.get('tok_s')} tok/s offline")
        except Exception as e:  # noqa: BLE001
            decky.logger.exception("offline turn failed")
            await self._push("error", f"Offline answer failed: {_clip(e, 200)}")
        finally:
            self.inflight = max(0, self.inflight - 1)
            if self.inflight == 0:
                await self._set_running(False)

    async def _box_send(self, shown, context, screenshot, spoken):
        """POST the turn to the box (deckmcp /deck/say -> the Studio chat session) and follow its reply. False = not sent."""
        ctx = {k: v for k, v in (context or {}).items() if v not in (None, "") and k not in ("Input", "Running game")}
        if bat := deck_tools.battery():
            ctx["Battery"] = bat
        body = {"text": shown, "spoken": bool(spoken), "game": self.last_game,
                "context": "; ".join(f"{k}: {v}" for k, v in ctx.items())[:600]}
        if screenshot:
            try:
                body["image"] = (await _image_block(screenshot))["source"]
            except OSError as e:
                await self._push("tool_error", f"Couldn't attach the screenshot: {e}")
        try:
            r = await asyncio.get_running_loop().run_in_executor(None, _box_call, "POST", "/deck/say", body, self.ts, 20)
            mid = int(r.get("mid") or 0)
        except Exception as e:  # noqa: BLE001
            decky.logger.info("box say failed, answering on the Deck: %s", _clip(e, 200))
            return False
        if mid <= 0:
            return False
        decky.logger.info("box turn %s: %s", mid, _clip(shown, 120))
        if spoken:
            self.last_heard = shown
        self.inflight += 1
        await self._set_running(True)
        asyncio.create_task(self._box_follow(mid, bool(spoken)))
        return True

    async def _box_follow(self, mid, spoken):
        """Poll the box for the Studio session's reply to `mid` and show it like a local turn: tool rows + the step on the
        caption while it works, the text as it completes (spoken when voice is on), then done."""
        loop = asyncio.get_running_loop()
        t0 = time.time()
        self.turn_active, self.turn_t0, self.last_ev_t = True, t0, time.monotonic()
        tts = self.voice == "always" or (self.voice == "voice" and spoken)
        if tts and not self.tts_on:
            self.tts_on, self.tts_buf, self.tts_code = True, "", False
            await self.speaker.begin()
            await decky.emit("claude_speaking", True)
        seen, step, last_ok, r = 0, None, time.time(), {}
        while time.time() - t0 < BOX_TURN_MAX_S:
            try:
                r = await loop.run_in_executor(None, _box_call, "GET", f"/deck/reply?mid={mid}", None, self.ts, 10)
                last_ok = time.time()
            except Exception as e:  # noqa: BLE001
                if time.time() - last_ok > BOX_LOST_S:
                    r = {"state": "lost", "err": _clip(e, 160)}
                    break
                await asyncio.sleep(2)
                continue
            st, parts = r.get("state"), r.get("parts") or []
            final = st in ("done", "error", "gone")
            upto = len(parts) if final else max(seen, len(parts) - 1)   # a part is complete once a later one exists
            for p in parts[seen:upto]:
                if p.get("t") == "text" and (p.get("md") or "").strip():
                    md = p["md"].strip()
                    self.turn_text.append(md)
                    await self._push("assistant", md)
                    if self.tts_on:
                        self._tts_stream(md + "\n", flush=True)
                elif p.get("t") == "tool":
                    await self._push("tool", p.get("label") or "Working", name="box")
            seen = max(seen, upto)
            now = next((p.get("label") for p in reversed(parts) if p.get("t") == "tool" and p.get("status") == "run"), None)
            if st in ("queued", "waiting"):
                now = "Waiting for Studio's last reply to finish"
            elif st == "streaming" and not now:
                now = ""
            if now is not None and now != step:   # the caption follows Studio's loader: the step that is running now
                step = now
                await decky.emit("claude_ptt", {"phase": "step", "text": now})
            if parts or st == "streaming":
                self.last_ev_t = time.monotonic()
            if final:
                break
            await asyncio.sleep(BOX_POLL_S)
        self.inflight = max(0, self.inflight - 1)
        self.turn_active, self.turn_spoken, self.turn_question, self.turn_text = False, False, [], []
        if self.tts_on:
            self._tts_stream("", flush=True)
            self.tts_on = False
            asyncio.create_task(self._tts_finish())
        st = r.get("state")
        if st == "done":
            secs = time.time() - t0
            await self._push("done", f"{secs:.0f}s" if secs >= 1 else "")
        elif st == "lost":
            await self._push("error", "Lost the box mid-reply. The answer will be in Studio chat.")
        elif st == "error":
            await self._push("error", "Studio's reply stopped with an error. It's in Studio chat.")
        else:
            await self._push("info", "Still working in Studio. The answer will be in Studio chat.")
        if self.inflight == 0:
            await self._set_running(False)

    def _with_context(self, prompt, context):
        context = dict(context or {})
        m = re.search(r"appid (\d+)", str(context.get("Running game", "")))
        if m:
            notes = os.path.join(GAMES_DIR, f"{m.group(1)}.md")
            os.makedirs(GAMES_DIR, exist_ok=True)
            context["Game notes"] = notes + ("" if os.path.exists(notes) else " (none yet)")
        lines = [f"{k}: {v}" for k, v in context.items() if v not in (None, "")]
        if bat := deck_tools.battery():
            lines.append(f"Battery: {bat}")
        head = "<deck_context>\n" + "\n".join(lines) + "\n</deck_context>\n\n" if lines else ""
        return head + prompt

    async def answer(self, rid, decision, answers=None):
        """Resolve an approval card. decision: allow | always | deny.

        For a plan card, "allow" leaves plan mode for Ask first and "always" for Accept edits."""
        card = self.asks.pop(rid, None)
        if not card:
            return False
        req = card["_req"]
        if decision in ("allow", "always"):
            inp = dict(req.get("input") or {})
            if answers is not None:
                inp["answers"] = answers
            resp = {"behavior": "allow", "updatedInput": inp}
            if decision == "always":
                rules = [s for s in req.get("permission_suggestions") or [] if s.get("type") == "addRules"]
                if rules:
                    resp["updatedPermissions"] = [dict(rules[0], destination="session")]
        else:
            resp = {"behavior": "deny", "message": "The user tapped Deny on the Deck.", "interrupt": False}
        self._respond(rid, resp)
        if card["kind"] == "plan" and decision != "deny":
            self.mode = "edits" if decision == "always" else "ask"
            self._save()
            await decky.emit("claude_mode", self.mode)
            asyncio.create_task(self._apply_mode())
        if card["kind"] == "tool":
            label = {"allow": "Approved", "always": "Approved for this chat", "deny": "Denied"}[decision]
            await self._push("perm", f"{label}: {card['title']}", ok=decision != "deny")
        await decky.emit("claude_ask_done", rid)
        return True

    async def set_mode(self, mode):
        if mode not in MODES:
            return False
        self.mode = mode
        self._save()
        await self._apply_mode()
        return True

    async def _apply_mode(self):
        if self._alive():
            try:
                await self._control({"subtype": "set_permission_mode", "mode": MODES[self.mode]})
            except Exception as e:
                decky.logger.warning("set_permission_mode failed: %s", e)

    async def set_model(self, model):
        if model not in MODELS:
            return False
        if self._alive():  # otherwise it applies when Claude next starts (--model)
            try:
                await self._control({"subtype": "set_model", "model": model})
            except Exception as e:
                decky.logger.warning("set_model failed: %s", e)
                await decky.emit("claude_model", self.model)
                return False
        self.model = model
        self._save()
        return True

    async def set_theme(self, theme):
        if theme not in THEMES:
            return False
        self.theme = theme
        self._save()
        return True

    async def set_voice(self, voice):
        if voice not in VOICES:
            return False
        self.voice = voice
        self._save()
        if voice == "off":
            await self.stop_speaking()
        return True

    def _bind_chords(self):
        b = {"ask": self.ptt}
        if self.dictate != self.ptt:
            b["dictate"] = self.dictate
        self.chords.bindings = {k: c for k, c in b.items() if c != "off"}

    async def set_ptt(self, chord):
        if not deck_tools.valid_chord(chord):
            return False
        self.ptt = chord
        self._bind_chords()
        self._save()
        return True

    async def set_dictate(self, chord):
        if not deck_tools.valid_chord(chord):
            return False
        self.dictate = chord
        self._bind_chords()
        self._save()
        return True

    async def capture_chord(self, role):
        """Wait for the user to hold a new button combo, bind it to `role` ("ask"/"dictate")."""
        if role not in ("ask", "dictate"):
            return {"error": "unknown role"}
        spec = await self.chords.capture()
        if not spec:
            return {"error": "No buttons held. Try again and hold them for a second."}
        other = self.dictate if role == "ask" else self.ptt
        if deck_tools.chord_masks(spec) == deck_tools.chord_masks(other):
            return {"error": "That combo is already used for the other shortcut."}
        if role == "ask":
            self.ptt = spec
        else:
            self.dictate = spec
        self._bind_chords()
        self._save()
        return {"spec": spec, "label": deck_tools.chord_label(spec)}

    async def chord_label(self, spec):
        return deck_tools.chord_label(spec)

    async def caption_state(self, visible):
        self.caption_up = bool(visible)
        return True

    # --- first-run setup and updates -------------------------------------------------
    async def _cmd(self, *args, timeout=60, stdin=None):
        p = await asyncio.create_subprocess_exec(
            *args, env=_env(), stdin=asyncio.subprocess.PIPE if stdin else None,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await asyncio.wait_for(p.communicate(stdin.encode() if stdin else None), timeout)
        return p.returncode, out.decode(errors="replace")

    async def setup_status(self):
        """What's ready: Claude Code, sign-in, voice, controller shortcuts."""
        st = {"claude": os.path.exists(CLAUDE), "version": None, "signed_in": False, "plan": None,
              "voice": await self.voice_available(), "speech": self.speaker.available(),
              "controller": deck_tools.find_controller() is not None,
              "plugin_version": self._plugin_version()}
        if st["claude"]:
            try:
                _, out = await self._cmd(CLAUDE, "--version", timeout=20)
                st["version"] = out.split()[0] if out.strip() else None
                code, out = await self._cmd(CLAUDE, "auth", "status", "--json", timeout=20)
                info = json.loads(out[out.find("{"):]) if "{" in out else {}
                st["signed_in"] = bool(info.get("loggedIn"))
                st["plan"] = info.get("subscriptionType") or info.get("authMethod")
                if st["signed_in"]:
                    self.auth_lost = False
            except Exception:
                decky.logger.exception("setup_status")
        return st

    def _plugin_version(self):
        try:
            with open(os.path.join(decky.DECKY_PLUGIN_DIR, "package.json")) as f:
                return json.load(f).get("version")
        except (OSError, ValueError):
            return None

    async def install_claude(self):
        """Install Claude Code for the deck user (official installer, into ~/.local)."""
        try:
            code, out = await self._cmd("bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash", timeout=600)
            return {"ok": code == 0 and os.path.exists(CLAUDE), "log": out[-600:]}
        except Exception as e:
            return {"ok": False, "log": str(e)}

    async def login_start(self):
        """Begin Claude sign-in; returns the URL to open (the code comes back via login_finish).

        `claude auth login --claudeai` prints "Opening browser to sign in…", then
        "If the browser didn't open, visit: <url>", then "Paste code here if prompted >" and reads
        the code from stdin. Return as soon as a whole URL has arrived (whitespace after it, or
        nothing more for a moment), without waiting for the prompt line."""
        await self._login_cancel()
        env = _env() | {"BROWSER": "true"}  # no browser on the Deck: just print the link
        try:
            self.login_proc = await asyncio.create_subprocess_exec(
                CLAUDE, "auth", "login", "--claudeai", env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        except OSError as e:
            return {"error": f"Couldn't run Claude Code: {e}", "log": ""}
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30
        buf, url, ended = "", None, False
        while (wait := deadline - loop.time()) > 0:
            try:
                chunk = await asyncio.wait_for(self.login_proc.stdout.read(4096), wait)
            except asyncio.TimeoutError:
                break
            if not chunk:
                ended = True
                break
            buf += chunk.decode(errors="replace")
            text = _ANSI_RE.sub("", buf)
            m = re.search(r"https://\S+", text)
            if m:
                url = m.group(0)
                if m.end() < len(text):  # something follows, so the URL is complete
                    break
                deadline = min(deadline, loop.time() + 1.5)  # it may continue in the next chunk
        if url and not ended:
            return {"url": url}
        log = _ANSI_RE.sub("", buf).strip()[-400:]
        decky.logger.warning("login_start: no sign-in link (%s)", log)
        await self._login_cancel()
        return {"error": "Claude Code didn't show a sign-in link." if not ended else "Claude Code stopped before showing a sign-in link.",
                "log": log}

    async def login_finish(self, code):
        p = getattr(self, "login_proc", None)
        if not p or p.returncode is not None:
            return {"error": "Sign-in expired. Start again."}
        try:
            p.stdin.write((code.strip() + "\n").encode())
            await p.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            await self._login_cancel()
            return {"error": "Sign-in expired. Start again."}
        try:
            out = await asyncio.wait_for(p.stdout.read(), 60)  # the rest of its output, until it exits
            await asyncio.wait_for(p.wait(), 10)
        except asyncio.TimeoutError:
            await self._login_cancel()
            return {"error": "Sign-in didn't finish. Check the code and try again."}
        self.login_proc = None
        st = await self.setup_status()
        if st["signed_in"]:
            await self._kill()  # the next message starts Claude with the new login
            await decky.emit("claude_auth", {"signed_in": True})
            return {"ok": True, "plan": st["plan"]}
        log = _ANSI_RE.sub("", out.decode(errors="replace")).strip()[-400:]
        decky.logger.warning("login_finish failed: %s", log)
        return {"error": "That code didn't work. Start again and paste the new code.", "log": log}

    async def _login_cancel(self):
        p = getattr(self, "login_proc", None)
        if p and p.returncode is None:
            p.kill()
            await p.wait()
        self.login_proc = None

    async def setup_voice(self):
        """Download Piper, a voice and the Whisper model, and a prebuilt whisper-cli from this
        project's latest release. Progress arrives as claude_setup events."""
        import tarfile
        import urllib.request
        base = os.path.join(HOME, ".local/share/claude-deck")
        piper_dir, whisper_dir = os.path.join(base, "piper"), os.path.join(base, "whisper")
        os.makedirs(piper_dir, exist_ok=True)
        os.makedirs(whisper_dir, exist_ok=True)

        def fetch(url, dest, step):
            tmp, done, last = dest + ".part", 0, -1
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "claude-deck"}),
                                        timeout=60, context=_ssl()) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                while chunk := r.read(1 << 16):
                    f.write(chunk)
                    done += len(chunk)
                    pct = int(done * 100 / total) if total else None
                    if pct is not None and pct // 5 != last:
                        last = pct // 5
                        asyncio.run_coroutine_threadsafe(decky.emit("claude_setup", {"step": step, "pct": pct}), loop)
            os.replace(tmp, dest)

        loop = asyncio.get_running_loop()
        try:
            if not os.path.exists(deck_tools.PIPER_BIN):
                tgz = os.path.join(base, "piper.tgz")
                await asyncio.to_thread(fetch, VOICE_FILES["piper"], tgz, "Downloading the voice engine")
                with tarfile.open(tgz) as t:
                    for m in t.getmembers():
                        m.name = m.name.split("/", 1)[1] if "/" in m.name else m.name
                        if m.name and not m.name.startswith(("/", "..")):
                            t.extract(m, piper_dir)
                os.remove(tgz)
            if not os.path.exists(deck_tools.PIPER_VOICE):
                await asyncio.to_thread(fetch, VOICE_FILES["voice"], deck_tools.PIPER_VOICE, "Downloading Claude's voice")
                await asyncio.to_thread(fetch, VOICE_FILES["voice"] + ".json", deck_tools.PIPER_VOICE + ".json", "Downloading Claude's voice")
            if not os.path.exists(deck_tools.WHISPER_MODEL):
                await asyncio.to_thread(fetch, VOICE_FILES["whisper_model"], deck_tools.WHISPER_MODEL, "Downloading speech recognition")
            if not os.path.exists(deck_tools.WHISPER_BIN):
                rel = await asyncio.to_thread(self._latest_release)
                asset = next((a for a in rel.get("assets", []) if a.get("name") == "whisper-cli-linux-x86_64"), None)
                if not asset:
                    raise RuntimeError("whisper-cli isn't in the latest release; run scripts/setup-voice.sh to build it")
                await asyncio.to_thread(fetch, asset["browser_download_url"], deck_tools.WHISPER_BIN, "Downloading the transcriber")
                os.chmod(deck_tools.WHISPER_BIN, 0o755)
            await decky.emit("claude_setup", {"step": "Voice is ready", "pct": 100, "done": True})
            return {"ok": True}
        except Exception as e:
            decky.logger.exception("setup_voice failed")
            await decky.emit("claude_setup", {"step": f"Voice setup failed: {e}", "error": True, "done": True})
            return {"ok": False, "error": str(e)}

    def _latest_release(self):
        import urllib.request
        req = urllib.request.Request(RELEASES_API, headers={"Accept": "application/vnd.github+json",
                                                            "User-Agent": "claude-deck"})
        with urllib.request.urlopen(req, timeout=15, context=_ssl()) as r:
            return json.load(r)

    async def check_update(self):
        """The newest release if it's newer than what's installed."""
        try:
            rel = await asyncio.to_thread(self._latest_release)
        except Exception as e:
            return {"error": str(e)}
        latest = (rel.get("tag_name") or "").lstrip("v")
        current = self._plugin_version() or "0"
        asset = next((a for a in rel.get("assets", []) if a.get("name") == "claude-deck.zip"), None)
        newer = asset and tuple(int(x) for x in re.findall(r"\d+", latest)[:3]) > tuple(
            int(x) for x in re.findall(r"\d+", current)[:3])
        return {"current": current, "latest": latest, "update": bool(newer),
                "url": asset["browser_download_url"] if asset else None, "notes": (rel.get("body") or "")[:600]}

    # --- background jobs (transient systemd user units named claude-*) ------------
    # --- Tailscale (v2: the Library entry + the panel row) ---------------------------
    async def _ts_run(self, *args, timeout=6):
        """Run the userspace tailscale CLI; stdout only (version warnings on stderr would break the JSON)."""
        try:
            p = await asyncio.create_subprocess_exec(*tailnet.cmd(HOME, *args), env=_env(),
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except (FileNotFoundError, PermissionError):
            return 127, "", ""
        try:
            out, err = await asyncio.wait_for(p.communicate(), timeout)
        except asyncio.TimeoutError:
            p.kill()
            return 124, "", "timed out"
        return p.returncode, out.decode(errors="replace"), err.decode(errors="replace")

    async def _ts_status(self, check_box=True):
        rc, out, err = await self._ts_run("status", "--json")
        st = tailnet.parse_status(out or err, rc)
        st["toggle"] = tailnet.paths(HOME)["toggle"]  # the Library entry runs this
        st["shortcut"] = self.ts_shortcut
        if check_box:
            st["box_ok"] = await asyncio.get_running_loop().run_in_executor(
                None, tailnet.box_reachable, BOX, st, _ssl())
        else:
            st["box_ok"] = self.ts.get("box_ok") if self.ts.get("state") == st["state"] else None
        await self._ts_changed(st)
        return st

    async def _ts_changed(self, st):
        old, self.ts = self.ts, st
        if (old.get("state"), old.get("box_ok"), old.get("auth_url")) != (st["state"], st.get("box_ok"), st["auth_url"]):
            await decky.emit("claude_tailscale", st)
        # A Claude started before Tailscale came up can't reach the box (or the reverse): mark it, and
        # _ensure restarts it before the next message when it's idle (same chat, resumed). Only settled
        # states count: a hung or starting tailscaled must not flip the proxy back and forth.
        if st["state"] in tailnet.SETTLED and self._alive():
            self.proxy_stale = bool(tailnet.proxy_env(st)) != self.proc_proxy

    async def _ts_watch(self):
        """Watch the Library toggle's event file; refresh the status every 30 s for the panel."""
        ev = tailnet.paths(HOME)["event"]
        seen = os.path.getmtime(ev) if os.path.exists(ev) else 0
        n = 0
        while True:
            try:
                await asyncio.sleep(1.5)
                n += 1
                m = os.path.getmtime(ev) if os.path.exists(ev) else 0
                if m != seen:
                    seen = m
                    try:
                        with open(ev) as f:
                            restarted = bool(json.load(f).get("restarted"))
                    except (OSError, ValueError):
                        restarted = False
                    st = await self._ts_status(check_box=True)
                    await decky.emit("claude_ptt", {"phase": "hint", "ms": 4000,
                                                    "text": tailnet.caption(st, st.get("box_ok"), restarted)})
                elif n % 20 == 0:
                    await self._ts_status(check_box=False)
                if n % 40 == 1:  # every 60 s (and right after load): Needs you + box jobs
                    if not self.ts:
                        await self._ts_status(check_box=False)
                    await self.box_glance()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                decky.logger.info("tailscale watch: %s", _clip(e, 160))

    async def tailscale_status(self):
        return await self._ts_status(check_box=True)

    async def box_glance(self):
        """Needs you (count + top 3) and the box's running jobs, for the panel. Polled every 60 s while connected
        (spec S8). Returns {} when the box can't be reached."""
        if self.ts.get("state") != "Running":
            return {}
        loop = asyncio.get_running_loop()
        out = {}
        try:
            out["needs"] = tailnet.parse_needs(await loop.run_in_executor(
                None, tailnet.call_tool, BOX, "needs_list", {}, self.ts, _ssl()))
            out["jobs"] = tailnet.parse_box_jobs(await loop.run_in_executor(
                None, tailnet.call_tool, BOX, "box_status", {}, self.ts, _ssl()))
        except Exception as e:  # noqa: BLE001
            decky.logger.info("box glance: %s", _clip(e, 160))
            return {}
        if out != self.glance:
            self.glance = out
            await decky.emit("claude_glance", out)
        return out

    async def tailscale_shortcut(self, appid):
        """The frontend added the Library entry: remember it so it's never added twice (or re-added after a delete)."""
        self.ts_shortcut = int(appid or 0)
        self._save()
        return True

    async def tailscale_set(self, up):
        """Connect or disconnect (the panel button: Ryan's own tap)."""
        await self._cmd("systemctl", "--user", "start", "tailscaled.service", timeout=10)
        if self.ts.get("state") == "Hung" or (await self._ts_status(check_box=False))["state"] == "Hung":
            # tailscaled stuck (status hangs): restart it, then wait for it to answer again
            await self._cmd("systemctl", "--user", "restart", "tailscaled.service", timeout=15)
            for _ in range(20):
                await asyncio.sleep(0.5)
                if (await self._ts_status(check_box=False))["state"] not in ("Hung", "Gone"):
                    break
            if self.ts.get("state") == "Running":  # the restart was the fix
                return await self._ts_status(check_box=True)
            up = True
        if not up:
            rc, out, err = await self._ts_run("down", timeout=10)
            st = await self._ts_status(check_box=True)
            if rc not in (0, 124):
                st["error"] = _clip((err or out).strip(), 200)
            return st
        # Bare `up`: any flag trips "mention all non-default flags" (the Deck has Hostname set). It blocks while
        # signed out, so run it in the background and answer as soon as there's a sign-in link or a connection.
        task = asyncio.create_task(self._ts_run("up", timeout=60))
        st = self.ts
        for _ in range(15):
            await asyncio.sleep(1)
            st = await self._ts_status(check_box=False)
            if st["state"] == "Running" or (st["state"] == "NeedsLogin" and st["auth_url"]) or task.done():
                break
        st = await self._ts_status(check_box=True)
        if task.done():
            rc, out, err = task.result()
            if rc not in (0, 124) and st["state"] not in ("Running", "NeedsLogin"):
                st["error"] = _clip((err or out).strip(), 200)
        return st

    async def list_jobs(self):
        out = []
        try:
            p = await asyncio.create_subprocess_exec(
                "systemctl", "--user", "list-units", "claude-*", "--all", "--no-legend", "--plain", "-o", "json",
                env=deck_tools.clean_env(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            raw, _ = await p.communicate()
            for u in json.loads(raw or b"[]"):
                name = u.get("unit", "")
                if name.endswith((".service", ".timer")):
                    out.append({"unit": name, "state": u.get("active"), "sub": u.get("sub"),
                                "description": u.get("description", "")})
        except Exception:
            decky.logger.exception("list_jobs failed")
        return out

    async def cancel_job(self, unit):
        if not re.fullmatch(r"claude-[\w@.-]+\.(service|timer)", unit or ""):
            return False
        p = await asyncio.create_subprocess_exec("systemctl", "--user", "stop", unit, env=deck_tools.clean_env())
        return await p.wait() == 0

    # --- hold-to-talk from anywhere ------------------------------------------------
    async def _ptt_down(self, role="ask"):
        if role == "fresh":  # A while "Start fresh?" (or job 988 "Switch to Offline?") is on the caption
            self.chords.bindings.pop("fresh", None)
            if self.offer_action == "offline":
                await self.set_brain("offline")
                await decky.emit("claude_ptt", {"phase": "fresh", "text": "Offline now. Ask again."})
            else:
                await self.start_fresh("A on the caption")
            return
        pend = self.pending
        if role == "ask" and pend and pend["kind"] == "announce":
            if not pend["fut"].done():
                pend["fut"].set_result(False)  # a tap during "Doing: ..." cancels the change
            return
        confirming = role == "ask" and pend and pend["kind"] == "confirm"
        if confirming:
            await self.stop_speaking()  # he's answering the read-back: record, don't dismiss
        elif role == "ask" and (self.caption_up or self.speaker.active) and not self.ptt_t0:
            # Pressing again while an answer is up dismisses it; press once more to ask again.
            await self.stop_speaking()
            await decky.emit("claude_ptt", {"phase": "dismiss"})
            self.caption_up = False
            return
        if self.ptt_t0 or self.recorder.active or not await self.voice_available():
            decky.logger.info("ptt ignored: t0=%s recorder=%s voice=%s", self.ptt_t0,
                              self.recorder.active, await self.voice_available())
            return  # already listening, the on-screen mic is in use, or voice isn't installed
        self.ptt_role = role
        self.ptt_t0 = time.monotonic()
        self.ptt_shot = None
        try:
            await self.recorder.start()  # start at once so the first word isn't lost
        except Exception as e:
            self.ptt_t0 = 0
            await decky.emit("claude_ptt", {"phase": "error", "text": f"Mic unavailable: {e}"})
            return
        await asyncio.sleep(TAP_SECONDS)
        if not self.ptt_t0:
            return  # it was a tap: _ptt_up dismissed instead
        await self.stop_speaking()
        if role == "dictate":
            await decky.emit("claude_ptt", {"phase": "dictating"})
            return
        await decky.emit("claude_ptt", {"phase": "listening"})
        try:  # what's on screen right now (the game, not our caption)
            self.ptt_shot = await deck_tools.screenshot()
        except Exception:
            decky.logger.exception("ptt screenshot failed")

    async def _ptt_up(self, role="ask"):
        if not self.ptt_t0 or role != self.ptt_role:
            return
        held, self.ptt_t0 = time.monotonic() - self.ptt_t0, 0
        if held < TAP_SECONDS:
            # Too short to be a question. Nothing was up to dismiss (that case returns in _ptt_down),
            # so say how it works instead of doing nothing (v2: the log had many 120-150 ms taps).
            await self.recorder.cancel()
            await self.stop_speaking()
            decky.logger.info("ptt tap (%.2fs): hint shown", held)
            await decky.emit("claude_ptt", {"phase": "hint", "text": "Hold the buttons while you talk, then let go."})
            return
        await decky.emit("claude_ptt", {"phase": "transcribing"})
        try:
            text = await self.recorder.stop()
        except Exception as e:
            await decky.emit("claude_ptt", {"phase": "error", "text": str(e)})
            return
        if not text:
            await decky.emit("claude_ptt", {"phase": "error", "text": "Didn't catch that. Hold the buttons while you talk."})
            return
        if role == "dictate":  # the frontend types it into whatever has focus
            await decky.emit("claude_ptt", {"phase": "dictated", "text": text})
            return
        pend = self.pending
        if pend and pend["kind"] == "confirm" and not pend["fut"].done():
            pend["fut"].set_result(consent.is_yes(text))  # the answer to the read-back, not a new question
            return
        # The frontend adds Deck context and sends it, so it lands in the chat like any message.
        await decky.emit("claude_ptt", {"phase": "heard", "text": text, "shot": self.ptt_shot})

    async def ptt_press(self, down, role="ask"):
        """Same as holding/releasing a chord; for demos and scripts/deckctl.py."""
        await (self._ptt_down(role) if down else self._ptt_up(role))
        return True

    def _tts_stream(self, text, flush=False):
        """Speak complete sentences as the reply streams in; skip code blocks."""
        if not self.speaker.active:
            self.tts_on = False  # stopped by the user (or the mic): stay quiet this turn
            return
        self.tts_buf += text
        while True:
            fence = self.tts_buf.find("```")
            m = re.search(r"[.!?…](?=\s)|\n", self.tts_buf)
            if fence != -1 and (not m or fence < m.start()):
                if not self.tts_code:
                    self.speaker.feed(self.tts_buf[:fence])
                self.tts_code = not self.tts_code
                self.tts_buf = self.tts_buf[fence + 3:]
                continue
            if not m:
                break
            chunk, self.tts_buf = self.tts_buf[:m.end()], self.tts_buf[m.end():]
            if not self.tts_code:
                self.speaker.feed(chunk)
        if flush and self.tts_buf and not self.tts_code:
            self.speaker.feed(self.tts_buf)
            self.tts_buf = ""

    async def _tts_finish(self):
        try:
            await self.speaker.end()
        finally:
            if not self.speaker.active:
                await decky.emit("claude_speaking", False)

    async def stop_speaking(self):
        stopped = await self.speaker.stop()
        await decky.emit("claude_speaking", False)
        return stopped

    async def remote(self, enabled):
        """Mirror this chat to claude.ai/code so it continues on a phone. Returns {url} or {error}."""
        try:
            await self._ensure()
            r = await self._control({"subtype": "remote_control", "enabled": bool(enabled)}, timeout=45)
            self.remote_url = (r or {}).get("session_url") if enabled else None
            return {"url": self.remote_url}
        except Exception as e:
            decky.logger.exception("remote control failed")
            return {"error": _clip(e, 300)}

    async def snap(self):
        """Take a screenshot for the next message. Returns {path} or {error}."""
        try:
            return {"path": await deck_tools.screenshot()}
        except Exception as e:
            decky.logger.exception("screenshot failed")
            return {"error": str(e)}

    async def battery_status(self):
        return deck_tools.battery()

    async def voice_available(self):
        return os.path.exists(deck_tools.WHISPER_BIN) and os.path.exists(deck_tools.WHISPER_MODEL)

    async def mic_start(self):
        await self.stop_speaking()  # don't talk over the user
        try:
            await self.recorder.start()
            return {"ok": True}
        except Exception as e:
            return {"error": str(e)}

    async def mic_stop(self):
        """Stop recording and return {text} or {error}."""
        try:
            return {"text": await self.recorder.stop()}
        except Exception as e:
            decky.logger.exception("voice input failed")
            return {"error": str(e)}

    async def mic_cancel(self):
        await self.recorder.cancel()
        return True

    async def stop(self):
        """Interrupt the current reply. Claude keeps what it said so far."""
        if not self._alive() or not self.running:
            return False
        for rid in list(self.asks):
            await self.answer(rid, "deny")
        try:
            await self._control({"subtype": "interrupt"}, timeout=5)
        except Exception:
            await self._kill()
        # Queued messages the interrupt dropped will never be echoed; don't wait for them.
        self.inflight = 0
        self.spoken.clear()
        if not self.turn_active:
            await self._set_running(False)
        return True

    async def new_chat(self):
        await self._kill()
        self._archive()
        self.session_id = None
        self.history = []
        self.chat_meta = {}
        self._save()
        return True

    # --- chat history and per-game threads ---------------------------------------
    def _archive(self):
        """Keep the current chat's messages so it can be reopened."""
        if not (self.session_id and self.history):
            return
        os.makedirs(CHATS_DIR, exist_ok=True)
        with open(os.path.join(CHATS_DIR, f"{self.session_id}.json"), "w") as f:
            json.dump(self.history, f)
        meta = self.chats.setdefault(self.session_id, {})
        meta.update({k: v for k, v in self.chat_meta.items() if v}, updated=time.time())
        meta.setdefault("title", next((e["text"][:70] for e in self.history if e["kind"] == "user"), "Chat"))

    def _note_chat(self, prompt, context):
        if not self.chat_meta.get("title"):
            self.chat_meta["title"] = prompt[:70]
        m = re.search(r"^(.*) \(appid (\d+)\)$", str((context or {}).get("Running game", "")))
        if m and not self.chat_meta.get("appid"):
            self.chat_meta.update(game=m.group(1), appid=int(m.group(2)))

    async def list_chats(self):
        cur = self.session_id
        items = [dict(meta, id=sid, current=sid == cur) for sid, meta in self.chats.items()]
        if cur and cur not in self.chats and self.history:
            items.append(dict(self.chat_meta, id=cur, current=True, updated=time.time()))
        return sorted(items, key=lambda c: -c.get("updated", 0))[:40]

    async def open_chat(self, sid):
        if sid == self.session_id:
            return True
        path = os.path.join(CHATS_DIR, f"{sid}.json")
        if not os.path.exists(path):
            return False
        await self._kill()
        self._archive()
        with open(path) as f:
            self.history = json.load(f)
        self.session_id = sid
        self.chat_meta = dict(self.chats.get(sid, {}))
        self._save()
        await decky.emit("claude_chat", {"title": self.chat_meta.get("title")})
        return True

    async def delete_chat(self, sid):
        if sid == self.session_id:
            return False
        self.chats.pop(sid, None)
        try:
            os.remove(os.path.join(CHATS_DIR, f"{sid}.json"))
        except OSError:
            pass
        self._save()
        return True

    async def set_brain(self, brain):
        """job 986: Local (the Deck's own Claude) or Box (the Studio chat session). Kept across restarts."""
        if brain not in BRAINS:
            return False
        was, self.brain = self.brain, brain
        self._save()
        await decky.emit("claude_brain", brain)
        if brain == "offline" and was != "offline":
            asyncio.create_task(offline.start())   # warm it up so the first answer doesn't wait on the load
        elif was == "offline" and brain != "offline":
            asyncio.create_task(offline.stop())    # give Kali and the radio their memory back
        return True

    async def set_box_context(self, on):
        self.box_context = bool(on)
        self._save()
        return True

    async def _studio_context(self):
        """Local mode: a short read-only summary from the box (deckmcp /deck/context): the whole picture once per Claude
        session, then only what is new in Studio chat. Empty when the box can't be reached (never blocks the turn)."""
        if not self.ts.get("box_ok"):
            return ""
        fresh = not self.session_id or self.session_id != self.ctx_sid
        try:
            r = await asyncio.get_running_loop().run_in_executor(
                None, _box_call, "GET", f"/deck/context?since={0 if fresh else self.ctx_last}", None, self.ts, 6)
        except Exception as e:  # noqa: BLE001
            decky.logger.info("studio context skipped: %s", _clip(e, 160))
            return ""
        self.ctx_last = int(r.get("last") or self.ctx_last)
        self.ctx_sid = self.session_id if not fresh else (self.session_id or "pending")
        text = (r.get("text") or "").strip()
        if fresh and text:
            self.studio_summary = text
        elif text:
            self.studio_summary = (self.studio_summary + "\n" + text)[-2500:]
        if text:
            self._save()
        return f"[From the box, read-only: what Ryan and his Studio chat have been doing]\n{text}" if text else ""

    async def set_game_threads(self, on):
        self.game_threads = bool(on)
        self._save()
        return True

    async def _game_thread(self, context):
        """Switch to the running game's own chat (or a fresh one) before a message about it."""
        m = re.search(r"\(appid (\d+)\)$", str((context or {}).get("Running game", "")))
        if not (self.game_threads and m) or self.running:
            return
        appid = int(m.group(1))
        cur_app = self.chat_meta.get("appid")
        if cur_app is None or cur_app == appid:
            return  # an untagged chat becomes this game's chat (_note_chat tags it)
        mine = [sid for sid, meta in self.chats.items() if meta.get("appid") == appid and sid != self.session_id]
        if mine:
            await self.open_chat(max(mine, key=lambda sid: self.chats[sid].get("updated", 0)))
        else:
            await self.new_chat()
            await decky.emit("claude_chat", {"title": None})

    # --- claude process --------------------------------------------------------
    def _alive(self):
        return self.proc is not None and self.proc.returncode is None

    def _write(self, obj):
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())

    def _respond(self, rid, response):
        if self._alive():
            self._write({"type": "control_response",
                         "response": {"subtype": "success", "request_id": rid, "response": response}})

    async def _control(self, request, timeout=30):
        rid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self.ctrl[rid] = fut
        self._write({"type": "control_request", "request_id": rid, "request": request})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self.ctrl.pop(rid, None)

    async def _ensure(self):
        """Start the long-lived Claude process if it isn't running (one caller at a time: no double spawn)."""
        async with self.ensure_lock:
            if (self._alive() and self.proxy_stale and self.ready is not None and self.ready.done()
                    and not self.turn_active and not self.inflight and not self.remote_url and not self.asks):
                decky.logger.info("tailscale changed: restarting Claude for the proxy (chat resumes)")
                await self._kill()
                if self.proc is not None and self.proc.returncode is None:
                    await self.proc.wait()
            self.proxy_stale = False
            await self._ensure_locked()

    async def _ensure_locked(self):
        if self._alive():
            await self.ready
            return
        args = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--replay-user-messages", "--permission-prompt-tool", "stdio",
                "--permission-mode", MODES[self.mode], "--allow-dangerously-skip-permissions",
                "--settings", json.dumps({"permissions": {"allow": SAFE_TOOLS, "deny": DENY_TOOLS}}),
                "--mcp-config", MCP_CONFIG, "--strict-mcp-config",
                "--system-prompt-snapshot", "off", "--append-system-prompt", SYSTEM_PROMPT,
                "--name", "Steam Deck"]
        if self.model != "default":
            args += ["--model", self.model]
        if self.session_id and not _transcript_exists(self.session_id):
            # Claude Code prunes transcripts after cleanupPeriodDays (30 by default); resuming one
            # that's gone makes the CLI exit on every message. Start a fresh session instead.
            decky.logger.info(f"session {self.session_id} has no transcript; starting a new one")
            self.session_id = None
            self._save()
        if self.session_id:
            args += ["--resume", self.session_id]
        self.stopping = False
        self.inflight = 0
        self.turn_active = False
        self.spoken.clear()
        self.remote_url = None
        # v2: userspace Tailscale -> the box MCP goes through tailscaled's proxy (Anthropic stays direct)
        try:
            st = await self._ts_status(check_box=False)
        except Exception as e:  # noqa: BLE001  (Tailscale trouble never stops Claude from starting)
            decky.logger.info("tailscale status failed: %s", _clip(e, 160))
            st = {}
        proxy = tailnet.proxy_env(st)
        self.proc_proxy = bool(proxy)
        self.proc = await asyncio.create_subprocess_exec(
            *args, cwd=HOME, env={**_env(), **proxy},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024)
        self.ready = asyncio.get_running_loop().create_future()
        self.reader = asyncio.create_task(self._read(self.proc))
        try:
            self.info = await self._control({"subtype": "initialize", "hooks": {"PreToolUse": [
                {"matcher": "Bash", "hookCallbackIds": ["deck_policy"]},
                {"matcher": "mcp__steam__steam_js", "hookCallbackIds": ["deck_policy"]},
                # v2: consent + saves-first also cover settings tools, restores and file edits
                {"matcher": "mcp__steam__set_.*|mcp__steam__restore_backup|mcp__steam__launch_game|mcp__box__.*|Write|Edit|MultiEdit",
                 "hookCallbackIds": ["deck_policy"]}]}}, timeout=60) or {}
            self.ready.set_result(True)
        except Exception as e:
            self.ready.set_exception(e)
            self.ready.exception()  # mark retrieved
            await self._kill()
            raise RuntimeError(f"Claude didn't start: {e}")

    async def _kill(self):
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        self.stopping = True
        try:
            proc.stdin.close()  # graceful: the CLI exits on EOF
            await asyncio.wait_for(proc.wait(), 1.5)
        except Exception:
            proc.terminate()  # Decky kills the whole plugin 5 s after asking it to stop
            try:
                await asyncio.wait_for(proc.wait(), 1.5)
            except asyncio.TimeoutError:
                proc.kill()

    async def _read(self, proc):
        stderr_tail = b""

        async def drain_stderr():
            nonlocal stderr_tail
            while chunk := await proc.stderr.read(4096):
                stderr_tail = (stderr_tail + chunk)[-2000:]

        err_task = asyncio.create_task(drain_stderr())
        try:
            async for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    # v2: plain text on stdout is usually the CLI explaining why it is about to exit
                    stderr_tail = (stderr_tail + line)[-2000:]
                    continue
                try:
                    await self._dispatch(ev)
                except Exception:
                    decky.logger.exception("event handling failed")
        finally:
            await proc.wait()
            await err_task
            if self.proc is proc:
                self.proc = None
            err_text = stderr_tail.decode(errors="replace").strip()
            if "No conversation found" in err_text:
                self.session_id = None
                self._save()
            if not self.stopping:  # v2: always log why, even with no stderr (Nov 27: 8 silent "Claude exited")
                decky.logger.error(f"claude exited {proc.returncode}: {err_text[-600:] or '(no output)'}")
            for fut in self.ctrl.values():
                if not fut.done():
                    fut.set_exception(RuntimeError(why_exited(err_text, proc.returncode)))
            for rid in list(self.asks):
                self.asks.pop(rid)
                await decky.emit("claude_ask_done", rid)
            if (self.inflight or self.turn_active) and not self.stopping:
                msg = why_exited(err_text, proc.returncode)
                if _AUTH_RE.search(err_text):
                    await self._signed_out()
                    msg = SIGNED_OUT_MSG
                await self._push("error", _clip(msg, 600))
            self.inflight = 0
            self.turn_active = False
            self.spoken.clear()
            self.turn_text.clear()
            self.remote_url = None
            await self._set_running(False)

    async def _signed_out(self):
        """Claude Code lost its login mid-session: tell the UI so it shows Sign in again."""
        if not self.auth_lost:
            decky.logger.warning("Claude Code is signed out")
        self.auth_lost = True
        await decky.emit("claude_auth", {"signed_in": False})

    async def _dispatch(self, ev):
        t = ev.get("type")
        if t == "control_response":
            r = ev.get("response", {})
            fut = self.ctrl.get(r.get("request_id"))
            if fut and not fut.done():
                if r.get("subtype") == "error":
                    fut.set_exception(RuntimeError(r.get("error") or "control request failed"))
                else:
                    fut.set_result(r.get("response"))
        elif t == "control_request":
            await self._on_request(ev.get("request_id"), ev.get("request", {}))
        elif t == "control_cancel_request":
            rid = ev.get("request_id")
            if self.asks.pop(rid, None):  # answered elsewhere (e.g. on the phone)
                await decky.emit("claude_ask_done", rid)
        elif t == "rate_limit_event":
            self.usage = ev.get("rate_limit_info")
            self._save()
            await decky.emit("claude_usage", self.usage)
        else:
            await self._handle(ev)

    # --- v2 consent: a spoken ask is Ryan's yes for that Deck change (Ryan 2026-12-03 11:43 PM) -----------
    async def _policy(self, inp):
        """Hard denies first (deck_policy), then consent.py: saves-first, announce-then-run, spoken confirm."""
        base = deck_policy(inp)
        if (base.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny":
            return base
        turn = {"spoken": self.turn_spoken, "heard": self.last_heard, "t0": self.turn_t0}
        decision, reason, how = consent.decide(inp.get("tool_name", ""), inp.get("tool_input") or {}, turn)
        if decision == "deny":
            return _hook_out("deny", reason)
        if decision == "announce":
            # job 979 (Ryan 3:55 PM "flashing ... back and forth"): the caption's quote line already shows what he
            # said, so the announce says only the step; after the wait the same step stays up (doing=...).
            ok = await self._wait_on_ryan("announce", f"Doing: {how}. Tap to cancel.", consent.ANNOUNCE_S,
                                          doing=f"Doing: {how}")
            return _hook_out("allow", reason) if ok else _hook_out("deny", "Ryan cancelled it with a tap.")
        if decision == "confirm":
            ok = await self._wait_on_ryan("confirm", f"{how}. Hold and say yes to do it.", consent.CONFIRM_S, speak=True)
            return _hook_out("allow", "Ryan said yes to the read-back.") if ok else \
                _hook_out("deny", "Ryan didn't say yes to the read-back, so nothing was changed.")
        return base

    async def _wait_on_ryan(self, kind, text, seconds, speak=False, doing="Doing it."):
        """Show (and maybe say) `text` on the caption, then wait. announce: True unless he taps the chord.
        confirm: True only if he holds the chord and says yes; silence or anything else is a no."""
        fut = asyncio.get_running_loop().create_future()
        self.pending = {"kind": kind, "fut": fut}
        decky.logger.info("consent %s: %s (heard: %s)", kind, text, _clip(self.last_heard, 80))
        await decky.emit("claude_ptt", {"phase": "consent", "text": text})
        if speak and self.speaker.available():
            asyncio.create_task(self.speaker.say(text))
        try:
            end = time.monotonic() + seconds
            while not fut.done():
                busy = self.ptt_t0 or self.recorder.active  # he's answering: don't time out mid-sentence
                if time.monotonic() > end and not busy:
                    break
                await asyncio.sleep(0.1)
            ok = fut.result() if fut.done() else (kind == "announce")
        finally:
            self.pending = None
        decky.logger.info("consent %s -> %s", kind, "go" if ok else "stopped")
        await decky.emit("claude_ptt", {"phase": "consent_done", "text": doing if ok else "Stopped. Nothing changed."})
        return ok

    async def _on_request(self, rid, req):
        sub = req.get("subtype")
        if sub == "hook_callback":
            try:
                self._respond(rid, await self._policy(req.get("input") or {}))
            except Exception:
                decky.logger.exception("deck policy failed")
                self._respond(rid, {})
        elif sub == "can_use_tool":
            name = req.get("tool_name", "")
            inp = req.get("input") or {}
            kind = {"AskUserQuestion": "question", "ExitPlanMode": "plan"}.get(name, "tool")
            card = {"id": rid, "kind": kind, "tool": _pretty_tool(name), "tool_name": name,
                    "title": _step_label(name, inp),
                    "summary": _tool_summary(name, inp), "reason": req.get("decision_reason") or "",
                    "description": req.get("description") or inp.get("description") or "",
                    "can_always": any(s.get("type") == "addRules" for s in req.get("permission_suggestions") or []),
                    "questions": inp.get("questions") if kind == "question" else None,
                    "plan": inp.get("plan") if kind == "plan" else None,
                    "ts": time.time(), "_req": req}
            self.asks[rid] = card
            await decky.emit("claude_ask", {k: v for k, v in card.items() if k != "_req"})
        else:
            self._respond(rid, {})

    async def _handle(self, ev):
        """Translate one stream-json event into UI entries."""
        self.last_ev_t = time.monotonic()
        t = ev.get("type")
        if ev.get("session_id"):
            self.session_id = ev["session_id"]
            if getattr(self, "ctx_sid", None) == "pending":   # job 986: the summary already went into this new session
                self.ctx_sid = self.session_id
        if t == "stream_event":
            e = ev.get("event", {})
            if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                await decky.emit("claude_delta", e["delta"].get("text", ""))
                if self.tts_on:
                    self._tts_stream(e["delta"].get("text", ""))
            elif e.get("type") == "content_block_stop" and self.tts_on:
                self._tts_stream("\n", flush=True)
        elif t == "assistant":
            if ev.get("error") == "authentication_failed" or (ev.get("is_api_error_message") and _AUTH_RE.search(
                    " ".join(b.get("text", "") for b in ev.get("message", {}).get("content", []) if isinstance(b, dict)))):
                await self._signed_out()  # the result event right after carries the message
                return
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "text" and block.get("text", "").strip():
                    self.turn_text.append(block["text"].strip())
                    await self._push("assistant", block["text"].strip())
                elif block.get("type") == "tool_use" and block.get("name") not in ("AskUserQuestion",):
                    name = block.get("name", "")
                    await self._push("tool", _step_label(name, block.get("input")), name=name,
                                     detail=_tool_summary(name, block.get("input")))
        elif t == "user" and ev.get("isReplay"):
            # The CLI took everything queued so far into this turn (it merges queued messages
            # into one echo), so nothing we've written is still waiting.
            self.inflight = 0
            self.turn_active = True
            if not self.turn_spoken and not any(self.spoken):
                self.last_heard = ""
            self.turn_spoken |= any(self.spoken)
            self.turn_t0 = time.time()
            self.spoken.clear()
            await self._set_running(True)
            if self.voice == "always" or (self.voice == "voice" and self.turn_spoken):
                if not self.tts_on:
                    self.tts_on, self.tts_buf, self.tts_code = True, "", False
                    await self.speaker.begin()
                    await decky.emit("claude_speaking", True)
        elif t == "user":
            content = ev.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_result" and block.get("is_error"):
                    c = block.get("content")
                    if isinstance(c, list):
                        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
                    if c and "user tapped Deny" not in c:
                        await self._push("tool_error", _clip(c, 300))
        elif t == "system":
            sub = ev.get("subtype")
            if sub == "compact_boundary":
                await self._push("info", "Conversation compacted to save space")
            elif sub == "api_retry":
                await decky.emit("claude_notice", f"Retrying… ({ev.get('error') or 'busy'})")
        elif t == "result":
            if self.turn_text and self.turn_question:  # v2: the turn goes into Studio's "Steam Deck" thread
                asyncio.create_task(_record_on_box(" / ".join(self.turn_question), "\n\n".join(self.turn_text), self.last_game, self.ts))
            self.turn_question = []
            self.turn_active = False
            self.turn_spoken = False
            self.turn_text = []
            if self.tts_on:
                self._tts_stream("", flush=True)
                self.tts_on = False
                asyncio.create_task(self._tts_finish())
            secs = (ev.get("duration_ms") or 0) / 1000
            if ev.get("is_error") or ev.get("subtype") not in (None, "success"):
                err = ev.get("result") or ev.get("subtype") or "error"
                if ev.get("subtype") == "error_during_execution" and not ev.get("result"):
                    await self._push("info", "Stopped.")
                else:
                    if "No conversation found" in str(err):
                        self.session_id = None
                    if _AUTH_RE.search(str(err)):
                        await self._signed_out()
                        err = SIGNED_OUT_MSG
                    await self._push("error", _clip(err, 600))
            else:
                await self._push("done", f"{secs:.0f}s" if secs >= 1 else "")
            if self.inflight == 0:
                await self._set_running(False)
            else:  # more messages are waiting; a new turn starts right away
                self.turn_active = True
