"""Repair (job 973, Ryan 2026-12-04 1:00/1:02 AM): one button that checks everything claude-deck adds to the Deck and
puts back whatever is missing or changed. It also runs by itself after a SteamOS or Decky update.

What it owns (golden copies ship in the plugin's deckfiles/):
  files    fit-launch.sh (sizes a non-Steam app's window to the screen), two controller layouts, tile icons
  config   Spotify's scale flag (--force-device-scale-factor=1.25)
  skills   the plugin's five skills in ~/.claude/skills
  steam    the Studio website tile, Spotify/Stardrop through fit-launch, each app's controller layout, the "Apps" tab
           membership, Studio/Tailscale library art
Never touches: games, a layout Ryan picked himself (only Steam's untouched default:// is replaced), other shortcuts.
check() reports; fix() repairs then checks again. Each item: {"name", "ok", "fixed", "note"}.
"""
import base64
import filecmp
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(HERE, "deckfiles")
FIT = "~/.local/share/claude-deck/fit-launch.sh"
TEMPLATES = "~/.local/share/Steam/controller_base/templates"
ICONS = "~/.local/share/claude-deck/icons"
SPOTIFY_DIR = "~/.var/app/com.spotify.Client"
SPOTIFY_FLAG = "--force-device-scale-factor=1.25"
STATE = "~/.local/state/claude-deck/repair.json"
LAYOUT_URL = {"app": "template://controller_neptune_cdeck_app.vdf",
              "spotify": "template://controller_neptune_cdeck_spotify.vdf"}
STUDIO_URL = "https://ai-box.tail9d1de9.ts.net:8447/"
STUDIO_OPTS = ("run --branch=stable --arch=x86_64 com.brave.Browser --no-first-run --force-device-scale-factor=1.25 --kiosk"
               " --proxy-server=socks5://127.0.0.1:1055 --user-data-dir=/home/deck/.var/app/com.brave.Browser/webapps/studio "
               + STUDIO_URL)
# Library tiles. create: made when missing. wrap: run through fit-launch with this window class. layout: always ours.
# soft_layout: ours only while Steam's default is still there (Ryan's own pick wins). art: library art set.
TILES = [
    {"name": "Studio", "create": {"exe": "/usr/bin/flatpak", "start": "/usr/bin/", "opts": STUDIO_OPTS},
     "layout": "app", "apps": True, "art": "studio"},
    {"name": "Spotify", "wrap": "spotify", "layout": "spotify", "apps": True},
    {"name": "Stardrop (Stardew mods)", "wrap": "Stardrop", "soft_layout": "app", "apps": True},
    {"name": "Tailscale", "apps": True, "art": "tailscale"},
    {"name": "Brave", "soft_layout": "app", "apps": True},
    {"name": "Netflix", "soft_layout": "app", "apps": True},
    {"name": "Hulu", "soft_layout": "app", "apps": True},
    {"name": "Disney+", "soft_layout": "app", "apps": True},
]
ART_TYPES = {"grid_p": 0, "hero": 1, "logo": 2, "grid_l": 3}


def x(p, home=None):
    return os.path.join(home, p[2:]) if home and p.startswith("~/") else os.path.expanduser(p)


def file_plan(home=None, gold=GOLD):
    """(label, golden file, target, mode) for every file Repair owns."""
    out = [("window fit script", os.path.join(gold, "fit-launch.sh"), x(FIT, home), 0o755)]
    for v in ("controller_neptune_cdeck_app.vdf", "controller_neptune_cdeck_spotify.vdf"):
        out.append(("controller layout " + v.split("_")[-1][:-4], os.path.join(gold, v), os.path.join(x(TEMPLATES, home), v), 0o644))
    for art in ("studio", "tailscale"):
        out.append((art + " tile icon", os.path.join(gold, "art", art + "-icon.png"), os.path.join(x(ICONS, home), art + ".png"), 0o644))
    return out


def _file_ok(gold, path, mode):
    return (os.path.isfile(path) and filecmp.cmp(gold, path, shallow=False)
            and bool(os.stat(path).st_mode & 0o100) == bool(mode & 0o100))


def files(fix, home=None, gold=GOLD):
    items = []
    for label, src, dst, mode in file_plan(home, gold):
        ok, fixed = _file_ok(src, dst, mode), False
        if not ok and fix:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            os.chmod(dst, mode)
            ok, fixed = _file_ok(src, dst, mode), True
        items.append({"name": label, "ok": ok, "fixed": fixed, "note": "" if ok else "missing or changed: " + dst})
    return items


YTDLP = "~/.local/bin/yt-dlp"
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux"


def ytdlp(fix, home=None, fetch=None):
    """The save-video/song skill needs yt-dlp (one self-contained file from its GitHub releases)."""
    p = x(YTDLP, home)
    ok, fixed, note = os.path.isfile(p) and os.access(p, os.X_OK) and os.path.getsize(p) > 1_000_000, False, ""
    if not ok and fix:
        try:
            tmp = p + ".part"
            os.makedirs(os.path.dirname(p), exist_ok=True)
            (fetch or _fetch)(YTDLP_URL, tmp)
            os.chmod(tmp, 0o755)
            os.replace(tmp, p)
            ok, fixed = os.path.getsize(p) > 1_000_000, True
        except Exception as e:  # offline: say so, the rest of Repair still runs
            note = "download failed: %s" % e
    return [{"name": "yt-dlp (save videos and songs)", "ok": ok, "fixed": fixed, "note": note if not ok else ""}]


FFMPEG = "~/.local/bin/ffmpeg"
FFMPEG_URL = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz"


def ffmpeg(fix, home=None, fetch=None, system=None):
    """Saving a YouTube video needs ffmpeg (YouTube serves picture and sound apart; job 974). SteamOS may have none:
    then put yt-dlp's own static build (ffmpeg + ffprobe, ~65 MB download) in ~/.local/bin. system: a system ffmpeg
    path or None (default: look on PATH and /usr/bin)."""
    import tarfile
    if system is None:
        system = shutil.which("ffmpeg") or (os.access("/usr/bin/ffmpeg", os.X_OK) and "/usr/bin/ffmpeg") or ""
    p = x(FFMPEG, home)
    name = "ffmpeg (save whole videos)"
    if system and not system.startswith(os.path.dirname(p)):
        return [{"name": name, "ok": True, "fixed": False, "note": "SteamOS has its own: " + system}]
    ok, fixed, note = os.path.isfile(p) and os.access(p, os.X_OK) and os.path.getsize(p) > 1_000_000, False, ""
    if not ok and fix:
        tmp = p + ".tar.xz.part"
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            (fetch or _fetch)(FFMPEG_URL, tmp)
            with tarfile.open(tmp) as t:
                for m in t.getmembers():
                    base = os.path.basename(m.name)
                    if m.isfile() and base in ("ffmpeg", "ffprobe") and os.path.basename(os.path.dirname(m.name)) == "bin":
                        dst = os.path.join(os.path.dirname(p), base)
                        with t.extractfile(m) as src, open(dst + ".part", "wb") as out:
                            shutil.copyfileobj(src, out)
                        os.chmod(dst + ".part", 0o755)
                        os.replace(dst + ".part", dst)
            ok, fixed = os.path.isfile(p) and os.path.getsize(p) > 1_000_000, True
        except Exception as e:  # offline: say so, the rest of Repair still runs
            note = "download failed: %s" % e
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return [{"name": name, "ok": ok, "fixed": fixed, "note": note if not ok else ""}]


def _fetch(url, dst):
    import urllib.request
    with urllib.request.urlopen(url, timeout=60) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f)


def spotify_flags(fix, home=None):
    if not os.path.isdir(x(SPOTIFY_DIR, home)):
        return [{"name": "Spotify scale", "ok": True, "fixed": False, "note": "Spotify not installed"}]
    f = os.path.join(x(SPOTIFY_DIR, home), "config", "spotify-flags.conf")
    lines = open(f, encoding="utf-8").read().splitlines() if os.path.isfile(f) else []
    scale = [ln for ln in lines if ln.strip().startswith("--force-device-scale-factor")]
    ok, fixed = scale == [SPOTIFY_FLAG], False
    if not ok and fix:
        keep = [ln for ln in lines if not ln.strip().startswith("--force-device-scale-factor")]
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("\n".join(keep + [SPOTIFY_FLAG]) + "\n")
        ok, fixed = True, True
    return [{"name": "Spotify scale", "ok": ok, "fixed": fixed, "note": "" if ok else "scale flag missing"}]


def skills(fix, sync, home=None, src=None):
    """sync(home, src) is main.sync_skills; compares each SKILL.md with the plugin's copy."""
    src = src or os.path.join(HERE, "skills")
    names = sorted(d for d in os.listdir(src) if os.path.isfile(os.path.join(src, d, "SKILL.md"))) if os.path.isdir(src) else []
    dst = os.path.join(home or os.path.expanduser("~"), ".claude", "skills")
    bad = [n for n in names if not (os.path.isfile(os.path.join(dst, n, "SKILL.md"))
                                    and filecmp.cmp(os.path.join(src, n, "SKILL.md"), os.path.join(dst, n, "SKILL.md"), shallow=False))]
    fixed = False
    if bad and fix:
        sync(home, src)
        fixed, bad = True, []
    return [{"name": "Claude skills (%d)" % len(names), "ok": not bad, "fixed": fixed,
             "note": ("out of date: " + ", ".join(bad)) if bad else ""}]


STEAM_JS = r"""
const A = ARGS, out = [];
const coll = (collectionStore.userCollections || []).find(c => c.displayName === "Apps");
const byName = (n) => (appStore.allApps || []).find(o => o.app_type === SHORTCUT && o.display_name === n);
const pads = async (id) => {
  const r = [];
  for (let i = 0; i < 16; i++) {
    const c = await Promise.race([SteamClient.Input.GetConfigForAppAndController(id, i), sleep(800).then(() => null)]).catch(() => null);
    if (c && c.URL && (c.nControllerType === 4 || c.nControllerType === 100)) r.push([i, c.URL]);
  }
  return r;
};
for (const t of A.tiles) {
  const item = { name: t.name, ok: true, fixed: false, note: [] };
  let o = byName(t.name);
  if (!o && t.create && A.fix) {
    const id = await SteamClient.Apps.AddShortcut(t.name, t.create.exe, "", "");
    SteamClient.Apps.SetShortcutName(id, t.name);
    SteamClient.Apps.SetShortcutExe(id, '"' + t.create.exe + '"');
    SteamClient.Apps.SetShortcutStartDir(id, '"' + t.create.start + '"');
    SteamClient.Apps.SetShortcutLaunchOptions(id, t.create.opts);
    for (let i = 0; i < 25 && !(o = appStore.GetAppOverviewByAppID(id)); i++) await sleep(200);
    item.fixed = true; item.note.push("tile made");
    t.setArt = true;
  }
  if (!o) { item.ok = !t.create; item.note.push(t.create ? "tile missing" : "not on this Deck"); out.push(item); continue; }
  const id = o.appid;
  const d = await appDetails(id).catch(() => null);
  if (t.create && d) {
    const good = d.strShortcutLaunchOptions === t.create.opts && d.strShortcutExe === '"' + t.create.exe + '"';
    if (!good && A.fix) {
      SteamClient.Apps.SetShortcutExe(id, '"' + t.create.exe + '"');
      SteamClient.Apps.SetShortcutStartDir(id, '"' + t.create.start + '"');
      SteamClient.Apps.SetShortcutLaunchOptions(id, t.create.opts);
      item.fixed = true; item.note.push("launch options put back");
    } else if (!good) { item.ok = false; item.note.push("launch options changed"); }
  }
  if (t.wrap && d) {
    const wrapped = d.strShortcutExe === '"' + A.fit + '"' && (d.strShortcutLaunchOptions || "").startsWith(t.wrap + " ");
    if (!wrapped && A.fix) {
      const exe = d.strShortcutExe.replace(/^"|"$/g, "");
      if (exe !== A.fit) {
        SteamClient.Apps.SetShortcutExe(id, '"' + A.fit + '"');
        SteamClient.Apps.SetShortcutLaunchOptions(id, (t.wrap + " " + exe + " " + (d.strShortcutLaunchOptions || "")).trim());
        item.fixed = true; item.note.push("window fit put back");
      } else { item.ok = false; item.note.push("fit-launch options broken"); }
    } else if (!wrapped) { item.ok = false; item.note.push("not sized to the screen"); }
  }
  const want = t.layout || t.soft_layout;
  if (want) {
    const url = A.layouts[want];
    for (const [i, cur] of await pads(id)) {
      if (cur === url) continue;
      if (t.soft_layout && !cur.startsWith("default://")) { item.note.push("your own layout kept"); continue; }
      if (A.fix) {
        await SteamClient.Input.SetSelectedConfigForApp(id, i, url, false, 1);
        await sleep(1500);
        const now = (await SteamClient.Input.GetConfigForAppAndController(id, i)).URL;
        if (now === url) { item.fixed = true; item.note.push("controller layout put back"); }
        else { item.ok = false; item.note.push("layout did not stick"); }
      } else { item.ok = false; item.note.push("controller layout is " + cur); }
    }
  }
  if (t.apps && coll && !coll.apps.has(id)) {
    if (A.fix) { coll.AsDragDropCollection().AddApps([o]); item.fixed = true; item.note.push("moved to Apps"); }
    else { item.ok = false; item.note.push("not in the Apps tab"); }
  }
  if (t.art && A.art[t.art]) {
    if (t.setArt || A.forceArt) {
      for (const [type, b64] of A.art[t.art]) await SteamClient.Apps.SetCustomArtworkForApp(id, b64, "png", type);
      SteamClient.Apps.SetShortcutIcon(id, A.icons[t.art]);
      if (!t.setArt) item.fixed = true;
      item.note.push("art set");
    }
  }
  item.note = [...new Set(item.note)].join(", ");
  out.push(item);
}
return out;
"""


def steam_args(fix, home=None, gold=GOLD, force_art=False):
    art, icons = {}, {}
    for name in ("studio", "tailscale"):
        art[name] = []
        for kind, t in ART_TYPES.items():
            with open(os.path.join(gold, "art", f"{name}-{kind}.png"), "rb") as f:
                art[name].append([t, base64.b64encode(f.read()).decode()])
        icons[name] = os.path.join(x(ICONS, home), name + ".png")
    return {"fix": bool(fix), "tiles": json.loads(json.dumps(TILES)), "fit": x(FIT, home), "layouts": LAYOUT_URL,
            "art": art, "icons": icons, "forceArt": bool(force_art)}


async def steam(fix, cdp_eval, home=None, force_art=False):
    try:
        res = await cdp_eval(STEAM_JS, steam_args(fix, home, force_art=force_art))
        return [dict(i, name="Library: " + i["name"]) for i in json.loads(res)]
    except Exception as e:  # Steam not up yet, or its API moved
        return [{"name": "Library tiles", "ok": False, "fixed": False, "note": "Steam not reachable: %s" % e}]


async def run(fix, cdp_eval, sync, home=None, force_art=False, fetch=None):
    """The whole Repair. Files first (the tiles point at them), then Steam."""
    items = files(fix, home) + ytdlp(fix, home, fetch) + ffmpeg(fix, home, fetch) + spotify_flags(fix, home) + skills(fix, sync, home) + await steam(fix, cdp_eval, home, force_art)
    return {"ok": all(i["ok"] for i in items), "fixed": [i["name"] for i in items if i["fixed"]], "items": items}


def versions(os_release="/etc/os-release", decky_version=""):
    """What a SteamOS/Decky update changes: Repair runs by itself when this differs from the last run."""
    v = {}
    try:
        for line in open(os_release, encoding="utf-8"):
            k, _, val = line.strip().partition("=")
            if k in ("VERSION_ID", "BUILD_ID"):
                v[k] = val.strip('"')
    except OSError:
        pass
    v["decky"] = decky_version or ""
    return v


def changed_since_last(now, home=None):
    try:
        with open(x(STATE, home), encoding="utf-8") as f:
            return json.load(f).get("versions") != now
    except (OSError, ValueError):
        return True


def remember(now, result, home=None):
    p = x(STATE, home)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"versions": now, "ok": result.get("ok"), "fixed": result.get("fixed")}, f)
