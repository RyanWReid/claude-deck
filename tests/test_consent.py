"""Consent + save-first rules (job 967). Run: python3 tests/test_consent.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import consent as c  # noqa: E402

SPOKEN = {"spoken": True, "heard": "install proton ge for this game", "t0": time.time()}
TYPED = {"spoken": False, "heard": "", "t0": time.time()}
NOISE = {"spoken": True, "heard": "you", "t0": time.time()}


def bk(dirpath, age=0, size=10):
    d = os.path.join(dirpath, "elden-ring")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "x.tar.gz")
    with open(p, "wb") as f:
        f.write(b"x" * size)
    t = time.time() - age
    os.utime(p, (t, t))


def test_spoken_change_is_announced_not_carded():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": "flatpak install -y flathub net.davidotek.pupgui2"}, SPOKEN, d)[0] == "announce"


def test_typed_change_keeps_old_cards():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": "flatpak install -y flathub x"}, TYPED, d)[0] is None


def test_one_word_noise_is_not_a_yes():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": "flatpak install -y flathub x"}, NOISE, d)[0] is None


def test_read_only_command_needs_nothing():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": "df -h /home"}, SPOKEN, d)[0] is None
        assert c.decide("Bash", {"command": "cat /etc/os-release | sh"}, SPOKEN, d)[0] == "announce"


def test_game_change_refused_without_backup_this_turn():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("mcp__steam__set_compat_tool", {"appid": 1245620, "tool": "GE-Proton9-20"}, SPOKEN, d)[0] == "deny"
        bk(d, age=3600)  # an old backup does not count
        assert c.decide("mcp__steam__set_compat_tool", {"appid": 1245620}, SPOKEN, d)[0] == "deny"
        bk(d, age=0)
        assert c.decide("mcp__steam__set_compat_tool", {"appid": 1245620}, SPOKEN, d)[0] == "announce"


def test_empty_backup_does_not_count():
    with tempfile.TemporaryDirectory() as d:
        bk(d, size=0)
        assert c.decide("mcp__steam__set_launch_options", {"appid": 1, "options": "x"}, TYPED, d)[0] == "deny"


def test_mod_install_into_game_folder_is_save_first():
    cmd = "unzip -o mod.zip -d ~/.local/share/Steam/steamapps/common/Skyrim/Data"
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": cmd}, SPOKEN, d)[0] == "deny"
        bk(d)
        assert c.decide("Bash", {"command": cmd}, SPOKEN, d)[0] == "announce"


def test_destructive_needs_spoken_yes():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("Bash", {"command": "rm -rf ~/Games/old"}, SPOKEN, d)[0] == "confirm"
        assert c.decide("mcp__steam__steam_js", {"code": "SteamClient.Installs.OpenUninstallWizard([1])"}, SPOKEN, d)[0] == "confirm"
        assert c.decide("mcp__steam__restore_backup", {"file": "/x.tar.gz"}, SPOKEN, d)[0] == "confirm"


def test_box_reads_free_box_writes_announced_when_spoken():
    with tempfile.TemporaryDirectory() as d:
        assert c.decide("mcp__box__needs_list", {}, SPOKEN, d)[0] is None
        assert c.decide("mcp__box__start_job", {"title": "x", "brief": "y", "said": "z"}, SPOKEN, d)[0] == "announce"
        assert c.decide("mcp__box__start_job", {"title": "x"}, TYPED, d)[0] is None  # typed: the card decides


def test_yes_words():
    assert c.is_yes("Yes.") and c.is_yes("yeah do it") and c.is_yes("Okay")
    assert not c.is_yes("no") and not c.is_yes("wait, not that") and not c.is_yes("")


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
