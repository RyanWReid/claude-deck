"""Open any app by name and control music on the Deck (job 970, Ryan 2026-12-04 12:53 AM: "can I have Claude say,
hey, I want to listen to Spotify and it activates that on my Steam Deck? Or open app and stuff like that?").

Apps: Steam games + non-Steam shortcuts (from Steam, via the CEF bridge) and installed Flatpaks (flatpak list).
A Flatpak with no Library shortcut gets one the first time, so it runs in Game Mode (gamescope only shows what
Steam launched). Music: MPRIS over the user's D-Bus session (busctl --json), so Spotify keeps playing behind a game.
Pure functions here are unit-tested on the box (tests/test_deck_apps.py); the Steam calls run in steam_mcp."""
import json
import os
import re
import shutil
import subprocess
import time

ALIASES = {  # spoken word -> what to look for (first that exists wins)
    "browser": ["brave", "firefox"], "web": ["brave", "firefox"], "internet": ["brave", "firefox"],
    "discord": ["vesktop", "discord"], "music": ["spotify"], "roblox": ["sober", "roblox"],
    "epic": ["heroic"], "gog": ["heroic"], "minecraft": ["minecraft java", "prism", "minecraft"],
}
MPRIS = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IF = "org.mpris.MediaPlayer2.Player"


FILLER = {"the", "my", "a", "an", "app", "open", "launch", "start", "please", "up", "on"}


def norm(s):
    words = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split()
    kept = [w for w in words if w not in FILLER]
    return kept or words


def score(query, name, extra=""):
    """0 = no match. 4 exact name, 3 name starts with the query, 2 every query word in the name, 1 in name+id."""
    q, n = " ".join(norm(query)), " ".join(norm(name))
    if not q:
        return 0
    if q == n:
        return 4
    if n.startswith(q):
        return 3
    words = q.split()
    if all(w in n.split() or w in n for w in words):
        return 2
    hay = n + " " + " ".join(norm(extra))
    return 1 if all(w in hay for w in words) else 0


def flatpaks(run=subprocess.run):
    """Installed Flatpak apps as [{id, name}] (user + system)."""
    try:
        out = run(["flatpak", "list", "--app", "--columns=application,name"], capture_output=True, text=True,
                  timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    seen, rows = set(), []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] not in seen and "." in parts[0]:
            seen.add(parts[0])
            rows.append({"id": parts[0], "name": parts[1].strip()})
    return rows


def resolve(query, steam_apps, flatpak_rows):
    """Pick what to open. steam_apps: [{appid, name, kind: game|shortcut, installed, exe?}].
    Returns {"pick": {...}} or {"choices": [names]} or {"none": True}."""
    tries = [query] + ALIASES.get(" ".join(norm(query)), [])
    for q in tries:
        cands = []
        for a in steam_apps:
            if a.get("kind") == "game" and not a.get("installed"):
                continue
            s = score(q, a["name"], a.get("exe", ""))
            if s:
                cands.append((s, 1, {"type": a["kind"], **a}))
        for f in flatpak_rows:
            s = score(q, f["name"], f["id"])
            if s:
                cands.append((s, 0, {"type": "flatpak", "name": f["name"], "flatpak": f["id"]}))
        if not cands:
            continue
        best = max(c[0] for c in cands)
        top = [c for c in cands if c[0] == best]
        top.sort(key=lambda c: -c[1])  # a Library entry beats the bare Flatpak of the same name
        names = []
        for c in top:
            if c[2]["name"].lower() not in [n.lower() for n in names]:
                names.append(c[2]["name"])
        if len(names) > 1 and best < 4:
            return {"choices": names[:4]}
        pick = top[0][2]
        if pick["type"] == "flatpak":  # an existing shortcut that plainly runs this Flatpak wins (not a kiosk/instance one)
            for a in steam_apps:
                if a.get("kind") == "shortcut" and ((a.get("launch") or "").strip().endswith(pick["flatpak"])
                                                    or score(pick["name"], a["name"]) == 4):
                    return {"pick": {"type": "shortcut", **a}}
        return {"pick": pick}
    return {"none": True}


# ------------------------------------------------------------------ Proton list (Steam removed the API)

SKIP_TOOLS = ("easyanticheat", "voice files", "runtime", "battleye")


def official_name(folder):
    """Steam's internal tool name for an official Proton folder: 'Proton 9.0 (Beta)' -> proton_9."""
    f = folder.lower()
    if "experimental" in f:
        return "proton_experimental"
    if "hotfix" in f:
        return "proton_hotfix"
    m = re.match(r"proton (\d+)", f)
    return f"proton_{m.group(1)}" if m else None


def compat_tools(steam_root="~/.steam/steam"):
    """Installed compatibility tools from disk: [{strToolName, strDisplayName}]. Used when
    SteamClient.Apps.GetAvailableCompatTools is gone (Steam client 2026-12, job 970)."""
    root = os.path.expanduser(steam_root)
    out = []
    custom = os.path.join(root, "compatibilitytools.d")
    for d in sorted(os.listdir(custom)) if os.path.isdir(custom) else []:
        vdf = os.path.join(custom, d, "compatibilitytool.vdf")
        name = d
        try:
            m = re.search(r'"compat_tools"\s*\{\s*"([^"]+)"', open(vdf, encoding="utf-8", errors="replace").read())
            name = m.group(1) if m else d
        except OSError:
            pass
        out.append({"strToolName": name, "strDisplayName": d})
    common = os.path.join(root, "steamapps", "common")
    for d in sorted(os.listdir(common)) if os.path.isdir(common) else []:
        if d.lower().startswith("proton") and not any(s in d.lower() for s in SKIP_TOOLS):
            n = official_name(d)
            if n:
                out.append({"strToolName": n, "strDisplayName": d})
    return out


# ------------------------------------------------------------------ music (MPRIS)

def _bus_env():
    env = dict(os.environ)
    if not env.get("DBUS_SESSION_BUS_ADDRESS"):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    return env


def busctl(*args, run=subprocess.run):
    r = run(["busctl", "--user", "--json=short", *args], capture_output=True, text=True, timeout=10, env=_bus_env())
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "busctl failed").strip()[:200])
    return json.loads(r.stdout) if r.stdout.strip() else None


def players(run=subprocess.run):
    names = busctl("call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames",
                   run=run)["data"][0]
    return [n for n in names if n.startswith(MPRIS)]


def _meta(data):
    def val(k):
        v = (data.get(k) or {}).get("data")
        return ", ".join(v) if isinstance(v, list) else (v or "")
    return {"title": val("xesam:title"), "artist": val("xesam:artist"), "album": val("xesam:album")}


def player_status(name, run=subprocess.run):
    st = busctl("get-property", name, MPRIS_PATH, PLAYER_IF, "PlaybackStatus", run=run)["data"]
    try:
        meta = _meta(busctl("get-property", name, MPRIS_PATH, PLAYER_IF, "Metadata", run=run)["data"])
    except (RuntimeError, KeyError, TypeError):
        meta = {}
    return {"player": name[len(MPRIS):], "status": st, **meta}


def choose(names, statuses, want=""):
    """The player to act on: the one named, else Spotify, else the one Playing, else the first."""
    short = {n: n[len(MPRIS):] for n in names}
    if want:
        for n in names:
            if want.lower() in short[n].lower():
                return n
        return None
    for n in names:
        if short[n].lower().startswith("spotify"):
            return n
    for n in names:
        if statuses.get(n) == "Playing":
            return n
    return names[0] if names else None


ACTIONS = {"play": "Play", "pause": "Pause", "toggle": "PlayPause", "next": "Next", "previous": "Previous",
           "stop": "Stop"}


def music(action, player="", uri="", run=subprocess.run, sleep=time.sleep):
    action = (action or "status").lower()
    names = players(run=run)
    if action == "status":
        return {"players": [player_status(n, run=run) for n in names] or [],
                "note": "" if names else "No music player is running. open_app spotify starts Spotify."}
    if not names:
        return {"ok": False, "error": "No music player is running. Open Spotify first (open_app spotify)."}
    statuses = {}
    for n in names:
        try:
            statuses[n] = player_status(n, run=run)["status"]
        except RuntimeError:
            statuses[n] = ""
    target = choose(names, statuses, player)
    if not target:
        return {"ok": False, "error": f"No player named {player}. Running: {[n[len(MPRIS):] for n in names]}"}
    if action == "open_uri":
        if not uri:
            return {"ok": False, "error": "open_uri needs a uri (spotify:... or a link)"}
        busctl("call", target, MPRIS_PATH, PLAYER_IF, "OpenUri", "s", uri, run=run)
    elif action in ACTIONS:
        busctl("call", target, MPRIS_PATH, PLAYER_IF, ACTIONS[action], run=run)
    else:
        return {"ok": False, "error": f"Unknown action {action}. Use status, {', '.join(ACTIONS)}, open_uri."}
    want = {"play": "Playing", "pause": "Paused", "stop": "Stopped"}.get(action)
    after = player_status(target, run=run)
    for _ in range(15):  # Spotify reports the new state ~1-3 s late (real Deck, 2026-12-04)
        if not want or after["status"] == want:
            break
        sleep(0.2)
        after = player_status(target, run=run)
    return {"ok": True, "action": action, **after}


# --- save a video or song (job 973, Ryan 2026-12-04 1:00 AM; songs come from YouTube with yt-dlp, never bought) ------
YTDLP = os.path.expanduser("~/.local/bin/yt-dlp")
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux"


def save_cmd(url, audio, home=None, ytdlp=YTDLP, ffmpeg=None):
    """yt-dlp command: songs -> ~/Music as m4a (audio only), videos -> ~/Videos as mp4 (<=1080p). Pure, tested.
    ffmpeg: is an ffmpeg binary on PATH (None = look). Without it (SteamOS may ship none, job 974) yt-dlp can't convert
    or merge, so it takes formats that need neither: the site's own m4a audio, and a single-file mp4."""
    if not re.match(r"^https?://", url or ""):
        raise ValueError("give a full http(s) link")
    home = home or os.path.expanduser("~")
    local = os.path.join(home, ".local", "bin", "ffmpeg")  # Repair's static build (job 974)
    if ffmpeg is None:
        ffmpeg = local if os.access(local, os.X_OK) else bool(shutil.which("ffmpeg"))
    out = os.path.join(home, "Music" if audio else "Videos")
    cmd = [ytdlp, "--no-playlist", "--restrict-filenames", "-P", out, "-o", "%(title).80s.%(ext)s",
           "--print", "after_move:filepath"]
    if isinstance(ffmpeg, str):
        cmd += ["--ffmpeg-location", ffmpeg]
    if audio and ffmpeg:
        cmd += ["-x", "--audio-format", "m4a"]
    elif audio:
        cmd += ["-f", "ba[ext=m4a]/ba"]
    elif ffmpeg:
        cmd += ["-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
                "--merge-output-format", "mp4"]  # H.264 first: plays everywhere on the Deck (job 974)
    else:
        cmd += ["-f", "b[height<=1080][ext=mp4]/b[ext=mp4]/b"]
    return cmd + [url]


def save_media(url, audio=False, run=subprocess.run, timeout=900):
    if not os.access(YTDLP, os.X_OK):
        return {"error": "yt-dlp is not on the Deck yet: Settings > Repair installs it"}
    r = run(save_cmd(url, audio), capture_output=True, text=True, timeout=timeout)
    files = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("/")]
    if r.returncode or not files:
        err = ((r.stderr or r.stdout or "").strip().splitlines() or ["yt-dlp failed"])[-1][:300]
        if not audio and "format is not available" in err:
            err += " (whole videos need ffmpeg: Settings > Repair installs it)"
        return {"error": err}
    return {"saved": files[-1], "folder": "Music" if audio else "Videos"}
