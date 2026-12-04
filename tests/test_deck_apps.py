"""deck_apps (job 970): open any app by name, music over MPRIS, Proton list from disk. Runs on the box, no Deck."""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import deck_apps as da  # noqa: E402

passed = total = 0


def check(name, cond):
    global passed, total
    total += 1
    passed += bool(cond)
    print(("ok   " if cond else "FAIL ") + name)


# Real shapes from Ryan's Deck (read-only probe 2026-12-04)
STEAM = [
    {"appid": 1, "name": "Spotify", "kind": "shortcut", "installed": True, "launch": "run com.spotify.Client"},
    {"appid": 2, "name": "Brave", "kind": "shortcut", "installed": True, "launch": "run com.brave.Browser --no-first-run"},
    {"appid": 3, "name": "Netflix", "kind": "shortcut", "installed": True, "launch": "run com.brave.Browser --kiosk https://netflix.com"},
    {"appid": 4, "name": "Minecraft Java (Prism)", "kind": "shortcut", "installed": True, "launch": "run --command=prismlauncher org.prismlauncher.PrismLauncher"},
    {"appid": 5, "name": "Prominence II", "kind": "shortcut", "installed": True, "launch": "run org.prismlauncher.PrismLauncher -l Prominence2"},
    {"appid": 6, "name": "Hades", "kind": "game", "installed": True},
    {"appid": 7, "name": "Hades II", "kind": "game", "installed": False},
    {"appid": 8, "name": "Minecraft Bedrock", "kind": "shortcut", "installed": True, "launch": ""},
]
FLAT = [{"id": "com.spotify.Client", "name": "Spotify"}, {"id": "com.brave.Browser", "name": "Brave"},
        {"id": "dev.vencord.Vesktop", "name": "Vesktop"}, {"id": "org.mozilla.firefox", "name": "Firefox"},
        {"id": "org.prismlauncher.PrismLauncher", "name": "Prism Launcher"}]


def pick(q):
    r = da.resolve(q, STEAM, FLAT)
    return r.get("pick") or r


check("spotify -> existing shortcut, not a new one", pick("spotify")["appid"] == 1)
check("'open the browser' -> Brave shortcut", pick("open the browser").get("appid") == 2)
check("'discord' -> Vesktop flatpak (will get a shortcut)", pick("discord").get("flatpak") == "dev.vencord.Vesktop")
check("firefox with no shortcut -> flatpak", pick("firefox").get("flatpak") == "org.mozilla.firefox")
check("netflix -> its kiosk shortcut", pick("Netflix").get("appid") == 3)
check("'hades' -> installed Hades, not uninstalled Hades II", pick("hades").get("appid") == 6)
check("'minecraft' -> ambiguous choices", "choices" in pick("minecraft") or pick("minecraft").get("appid") == 4)
check("unknown -> none", pick("obs studio") == {"none": True})
check("prism launcher flatpak does not reuse an instance shortcut",
      pick("prism launcher").get("appid") != 5)
check("empty -> none", da.resolve("", STEAM, FLAT) == {"none": True})


class Bus:
    """Fake busctl: one Spotify player; records calls."""

    def __init__(self, names=("org.mpris.MediaPlayer2.spotify",), status="Paused"):
        self.names, self.status, self.calls = list(names), status, []

    def __call__(self, cmd, **kw):
        args = cmd[3:]
        self.calls.append(args)
        if args[:1] == ["call"] and args[-1] == "ListNames":
            out = {"type": "as", "data": [["org.freedesktop.DBus", ":1.4", *self.names]]}
        elif args[:1] == ["get-property"] and args[-1] == "PlaybackStatus":
            out = {"type": "s", "data": self.status}
        elif args[:1] == ["get-property"] and args[-1] == "Metadata":
            out = {"type": "a{sv}", "data": {"xesam:title": {"type": "s", "data": "Bling-Bang-Bang-Born"},
                                              "xesam:artist": {"type": "as", "data": ["Creepy Nuts"]}}}
        elif args[:1] == ["call"]:
            if args[-1] in ("Play", "PlayPause"):
                self.status = "Playing"
            out = None
        else:
            return subprocess.CompletedProcess(cmd, 1, "", "unknown")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out) if out is not None else "", "")


b = Bus()
r = da.music("play", run=b)
check("play -> Spotify Playing", r["ok"] and r["status"] == "Playing" and r["player"] == "spotify")
check("play sent Player.Play", any(c[-1] == "Play" for c in b.calls))
s = da.music("status", run=b)
check("status names the song", s["players"][0]["title"] == "Bling-Bang-Bang-Born" and s["players"][0]["artist"] == "Creepy Nuts")
check("no player -> clear error, opens nothing", "Open Spotify" in da.music("play", run=Bus(names=()))["error"])
check("status with no player -> note", "open_app spotify" in da.music("status", run=Bus(names=()))["note"])
b2 = Bus()
da.music("open_uri", uri="spotify:playlist:37i9dQZF1DXcBWIGoYBM5M", run=b2)
check("open_uri passes the uri", any(c[-3:] == ["OpenUri", "s", "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"] for c in b2.calls))
check("unknown action refused", da.music("dance", run=Bus())["ok"] is False)
check("prefers spotify over a playing browser",
      da.choose(["org.mpris.MediaPlayer2.brave", "org.mpris.MediaPlayer2.spotify"],
                {"org.mpris.MediaPlayer2.brave": "Playing"}) == "org.mpris.MediaPlayer2.spotify")

root = tempfile.mkdtemp()
os.makedirs(f"{root}/compatibilitytools.d/GE-Proton8-9")
open(f"{root}/compatibilitytools.d/GE-Proton8-9/compatibilitytool.vdf", "w").write(
    '"compatibilitytools"\n{\n  "compat_tools"\n  {\n    "GE-Proton8-9" // Internal name\n    {\n')
for d in ["Proton - Experimental", "Proton 9.0 (Beta)", "Proton 11.0", "Proton EasyAntiCheat Runtime", "Proton Hotfix", "LEGO Voyagers"]:
    os.makedirs(f"{root}/steamapps/common/{d}")
names = [t["strToolName"] for t in da.compat_tools(root)]
check("proton list from disk", names == ["GE-Proton8-9", "proton_11", "proton_9", "proton_experimental", "proton_hotfix"]
      or sorted(names) == sorted(["GE-Proton8-9", "proton_11", "proton_9", "proton_experimental", "proton_hotfix"]))
check("EAC runtime and games left out", "LEGO Voyagers" not in str(da.compat_tools(root)) and "EasyAntiCheat" not in str(da.compat_tools(root)))
# save-media (job 973)
c = da.save_cmd("https://youtu.be/abc", True, home="/home/deck", ytdlp="/y", ffmpeg=True)
check("song: audio only m4a into ~/Music", c[:1] == ["/y"] and "-x" in c and "m4a" in c and "/home/deck/Music" in c and c[-1] == "https://youtu.be/abc")
c = da.save_cmd("https://youtu.be/abc", False, home="/home/deck", ytdlp="/y", ffmpeg=True)
check("video: mp4 <=1080p into ~/Videos, one video not a playlist", "/home/deck/Videos" in c and "mp4" in c and "--no-playlist" in c and "-x" not in c)
# job 974: SteamOS may have no ffmpeg; then nothing may need converting or merging
c = da.save_cmd("https://youtu.be/abc", True, home="/home/deck", ytdlp="/y", ffmpeg=False)
check("song without ffmpeg: native m4a, no -x convert", "-x" not in c and "ba[ext=m4a]/ba" in c and "/home/deck/Music" in c)
c = da.save_cmd("https://youtu.be/abc", False, home="/home/deck", ytdlp="/y", ffmpeg=False)
check("video without ffmpeg: one-file format, no merge", "--merge-output-format" not in c and not any("+" in a for a in c[:-1]) and "/home/deck/Videos" in c)
fh = tempfile.mkdtemp()
os.makedirs(f"{fh}/.local/bin")
open(f"{fh}/.local/bin/ffmpeg", "w").close()
os.chmod(f"{fh}/.local/bin/ffmpeg", 0o755)
c = da.save_cmd("https://youtu.be/abc", False, home=fh, ytdlp="/y")
check("Repair's ffmpeg in ~/.local/bin is used (--ffmpeg-location) and videos merge",
      c[c.index("--ffmpeg-location") + 1] == f"{fh}/.local/bin/ffmpeg" and "--merge-output-format" in c)
try:
    da.save_cmd("rm -rf ~", True)
    check("non-link refused", False)
except ValueError:
    check("non-link refused", True)
da.YTDLP = "/nonexistent/yt-dlp"
check("no yt-dlp: says Repair installs it", "Repair" in da.save_media("https://x.y/z").get("error", ""))
print(f"{passed}/{total}")
sys.exit(0 if passed == total else 1)
