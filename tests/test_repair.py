"""Repair (job 973): break each file-side piece in a temp home, check finds it, fix puts it back, check is clean.
The Steam side is exercised on the real Deck (break -> Repair -> read back), see the job log."""
import asyncio
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import repair  # noqa: E402


def _no_net(url, dst):
    open(dst, "wb").write(b"y" * 2_000_000)
repair._fetch = _no_net

PASS = []


def ok(name, cond):
    PASS.append(bool(cond))
    print(("ok  " if cond else "FAIL") + " " + name)


def sync(home, src):
    for n in os.listdir(src):
        os.makedirs(os.path.join(home, ".claude/skills", n), exist_ok=True)
        shutil.copyfile(os.path.join(src, n, "SKILL.md"), os.path.join(home, ".claude/skills", n, "SKILL.md"))


async def fake_cdp(js, args):
    assert "SetSelectedConfigForApp" in js and args["layouts"]["app"].startswith("template://")
    return json.dumps([{"name": "Studio", "ok": True, "fixed": args["fix"], "note": ""}])


def main():
    home = tempfile.mkdtemp()
    os.makedirs(os.path.join(home, ".var/app/com.spotify.Client/config"))
    res = asyncio.run(repair.run(False, fake_cdp, sync, home))
    ok("fresh Deck: check finds every file missing", sum(not i["ok"] for i in res["items"]) >= 6)
    res = asyncio.run(repair.run(True, fake_cdp, sync, home))
    ok("fix: everything ok after", res["ok"])
    res = asyncio.run(repair.run(False, fake_cdp, sync, home))
    ok("check after fix: clean, nothing fixed", res["ok"] and not res["fixed"])
    fit = os.path.join(home, ".local/share/claude-deck/fit-launch.sh")
    ok("fit script is executable", os.access(fit, os.X_OK))

    breaks = {
        "fit script deleted": lambda: os.remove(fit),
        "fit script loses +x": lambda: os.chmod(fit, 0o644),
        "fit script edited": lambda: open(fit, "a").write("# changed\n"),
        "layout file deleted": lambda: os.remove(os.path.join(home, ".local/share/Steam/controller_base/templates/controller_neptune_cdeck_app.vdf")),
        "icon deleted": lambda: os.remove(os.path.join(home, ".local/share/claude-deck/icons/studio.png")),
        "spotify flag removed": lambda: open(os.path.join(home, ".var/app/com.spotify.Client/config/spotify-flags.conf"), "w").write("--foo\n"),
        "skill edited": lambda: open(os.path.join(home, ".claude/skills/game-help/SKILL.md"), "a").write("x"),
    }
    for name, brk in breaks.items():
        brk()
        bad = [i["name"] for i in asyncio.run(repair.run(False, fake_cdp, sync, home))["items"] if not i["ok"]]
        fixed = asyncio.run(repair.run(True, fake_cdp, sync, home))
        after = asyncio.run(repair.run(False, fake_cdp, sync, home))
        ok(f"{name}: found ({', '.join(bad)}), fixed, clean after", len(bad) == 1 and fixed["ok"] and after["ok"])
    flags = open(os.path.join(home, ".var/app/com.spotify.Client/config/spotify-flags.conf")).read()
    ok("spotify flags keep his other lines", "--foo" in flags and repair.SPOTIFY_FLAG in flags)

    home2 = tempfile.mkdtemp()
    res = asyncio.run(repair.run(True, fake_cdp, sync, home2))
    ok("no Spotify installed: not an error", [i for i in res["items"] if i["name"] == "Spotify scale"][0]["note"] == "Spotify not installed")

    osr = os.path.join(home, "os-release")
    open(osr, "w").write('VERSION_ID=3.7.13\nBUILD_ID=20250630\n')
    v1 = repair.versions(osr, "3.3.0")
    ok("first run counts as changed", repair.changed_since_last(v1, home))
    repair.remember(v1, {"ok": True, "fixed": []}, home)
    ok("same versions: no auto repair", not repair.changed_since_last(repair.versions(osr, "3.3.0"), home))
    open(osr, "w").write('VERSION_ID=3.8.0\nBUILD_ID=20260101\n')
    ok("SteamOS update: auto repair", repair.changed_since_last(repair.versions(osr, "3.3.0"), home))
    ok("Decky update: auto repair", repair.changed_since_last(repair.versions(os.path.join(home, "nope"), "3.4.0"), home))

    async def broken(js, args):
        raise RuntimeError("Steam's debugger at :8080 is not reachable")
    res = asyncio.run(repair.run(False, broken, sync, home))
    ok("Steam down: one clear item, no crash", any("Steam not reachable" in i["note"] for i in res["items"]))
    home3 = tempfile.mkdtemp()
    got = []

    def fake_fetch(url, dst):
        got.append(url)
        open(dst, "wb").write(b"x" * 2_000_000)
    bad = [i for i in asyncio.run(repair.run(False, fake_cdp, sync, home3, fetch=fake_fetch))["items"] if i["name"].startswith("yt-dlp")]
    ok("yt-dlp missing: found", bad and not bad[0]["ok"])
    asyncio.run(repair.run(True, fake_cdp, sync, home3, fetch=fake_fetch))
    y = os.path.join(home3, ".local/bin/yt-dlp")
    ok("yt-dlp: fetched from its GitHub release, executable", got == [repair.YTDLP_URL] and os.access(y, os.X_OK))

    def offline(url, dst):
        raise OSError("no network")
    home4 = tempfile.mkdtemp()
    r = asyncio.run(repair.run(True, fake_cdp, sync, home4, fetch=offline))
    yi = [i for i in r["items"] if i["name"].startswith("yt-dlp")][0]
    ok("offline: yt-dlp item says why, the rest still repaired", not yi["ok"] and "no network" in yi["note"]
       and all(i["ok"] for i in r["items"] if not i["name"].startswith("yt-dlp")))
    # job 974: ffmpeg for whole YouTube videos, only when SteamOS has none
    import io
    import tarfile

    def fake_tar(url, dst):
        got.append(url)
        with tarfile.open(dst, "w:xz") as t:
            for n in ("ffmpeg-x/bin/ffmpeg", "ffmpeg-x/bin/ffprobe", "ffmpeg-x/doc/ffmpeg"):
                data = b"f" * 1_100_000
                ti = tarfile.TarInfo(n)
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
    home5 = tempfile.mkdtemp()
    ok("ffmpeg: system one counts, nothing fetched", repair.ffmpeg(True, home5, fake_tar, system="/usr/bin/ffmpeg")[0]["ok"]
       and not os.path.exists(os.path.join(home5, ".local/bin/ffmpeg")))
    ok("ffmpeg missing: found", not repair.ffmpeg(False, home5, fake_tar, system="")[0]["ok"])
    got.clear()
    fi = repair.ffmpeg(True, home5, fake_tar, system="")[0]
    b = os.path.join(home5, ".local/bin")
    ok("ffmpeg: static build fetched, ffmpeg + ffprobe only, executable, no leftovers",
       fi["ok"] and fi["fixed"] and got == [repair.FFMPEG_URL] and sorted(os.listdir(b)) == ["ffmpeg", "ffprobe"]
       and os.access(os.path.join(b, "ffmpeg"), os.X_OK))
    ok("ffmpeg: second run fixes nothing", repair.ffmpeg(True, home5, fake_tar, system="")[0]["fixed"] is False)
    fo = repair.ffmpeg(True, tempfile.mkdtemp(), offline, system="")[0]
    ok("ffmpeg offline: says why", not fo["ok"] and "no network" in fo["note"])
    print(f"{sum(PASS)}/{len(PASS)} passed")
    sys.exit(0 if all(PASS) else 1)


main()
