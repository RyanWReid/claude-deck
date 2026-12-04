"""Consent and save-first rules for Deck changes (v2, job 967). Pure functions, no Decky imports, so they are tested
on any machine (tests/test_consent.py).

Ryan, 2026-12-03 11:43 PM: "i use claude for everything on deck: hey help me with this game, hey optimize this,
install this." When he says it out loud on the Deck, that is his yes for that Deck change.

  1. A spoken ask (>= 2 words) may change the Deck without an approval card...
  2. ...but each change is announced first ("Heard: .. / Doing: ..") with a few seconds to cancel by tapping the chord.
  3. Saves first: a change that touches a game is refused unless a save backup was written during this turn.
  4. Destructive changes (delete, uninstall, restore over saves) need one spoken "yes" to a read-back.
Typed asks keep the old approval cards (this module returns no opinion for them, except rule 3).
"""
import os
import re
import time

BACKUPS_DIR = os.path.expanduser("~deck/.local/share/claude-deck/backups")
ANNOUNCE_S = 3.0
CONFIRM_S = 10.0

GAME_TOOLS = {"mcp__steam__set_compat_tool", "mcp__steam__set_launch_options"}
GAME_PATH = re.compile(r"steamapps/(common|compatdata)|compatdata/|/mods?(/|\b)|\.minecraft|PrismLauncher/instances"
                       r"|/saves?(/|\b)|\.(esp|esm|pak|jar)\b", re.I)
WRITES = re.compile(r"(^|[\s;&|(])(cp|mv|rsync|unzip|7z|7za|tar|ln|sed\s+-i|install|wget|curl|rm|rmdir|truncate)\b"
                    r"|>\s*\S", re.I)
DESTRUCTIVE_BASH = re.compile(r"(^|[\s;&|(])(rm|rmdir|shred|truncate)\b|flatpak\s+(uninstall|remove)\b"
                              r"|steam://uninstall", re.I)
DESTRUCTIVE_JS = re.compile(r"Uninstall|Delete|Remove|Factory", re.I)
CHANGE_JS = re.compile(r"Set[A-Z]\w*\(|Install|Uninstall|Delete|Remove|Restart|Terminate|Shutdown|Launch|Apply", re.I)
READ_ONLY_BASH = re.compile(
    r"^\s*(ls|cat|grep|rg|find|df|du|ps|stat|head|tail|which|whereis|echo|pwd|uptime|free|sensors|lsblk|file|wc"
    r"|flatpak\s+(list|info|search)|systemctl\s+--user\s+(status|list-\S+)|journalctl|ip\s+addr|nmcli|id|uname|date"
    r"|readlink|realpath|md5sum|sha256sum)\b(?![^|;&]*(>|\|\s*(sh|bash|tee)\b))", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|ok(ay)?|do it|go( ahead)?|confirm(ed)?|correct)\b", re.I)


def words(text):
    return re.findall(r"[A-Za-z0-9']+", text or "")


def spoken_ok(turn):
    """A turn Ryan started by voice, with a real sentence (Whisper invents single words from noise)."""
    return bool(turn and turn.get("spoken") and len(words(turn.get("heard"))) >= 2)


def touches_game(tool, ti):
    if tool in GAME_TOOLS:
        return True
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return bool(GAME_PATH.search(str(ti.get("file_path", ""))))
    if tool == "Bash":
        cmd = ti.get("command", "")
        return bool(GAME_PATH.search(cmd) and WRITES.search(cmd))
    return False


def destructive(tool, ti):
    if tool == "Bash":
        return bool(DESTRUCTIVE_BASH.search(ti.get("command", "")))
    if tool == "mcp__steam__steam_js":
        return bool(DESTRUCTIVE_JS.search(ti.get("code", "")))
    return tool == "mcp__steam__restore_backup"


BOX_WRITES = {"mcp__box__" + n for n in ("start_job", "message_job", "job_action", "answer_need", "lab_decide",
                                         "lab_schedule", "save_idea", "add_to_calendar", "calendar_set", "save_memory")}


def is_change(tool, ti):
    if tool.startswith("mcp__box__"):
        return tool in BOX_WRITES  # the box keeps its own gate rules on top (plans, posting words)
    if tool == "Bash":
        return not READ_ONLY_BASH.search(ti.get("command", ""))
    if tool == "mcp__steam__steam_js":
        return bool(CHANGE_JS.search(ti.get("code", "")))
    return tool.startswith("mcp__steam__set_") or tool in GAME_TOOLS or tool in (
        "Write", "Edit", "MultiEdit", "mcp__steam__restore_backup", "mcp__steam__launch_game")


def backup_since(t0, backups_dir=BACKUPS_DIR):
    """True when a non-empty save backup was written at or after t0 (this turn)."""
    try:
        for game in os.listdir(backups_dir):
            d = os.path.join(backups_dir, game)
            for f in os.listdir(d) if os.path.isdir(d) else []:
                p = os.path.join(d, f)
                st = os.stat(p)
                if st.st_size > 0 and st.st_mtime >= t0 - 1:
                    return True
    except OSError:
        pass
    return False


def decide(tool, ti, turn, backups_dir=BACKUPS_DIR):
    """-> (decision, reason, how). decision: 'deny' | 'confirm' | 'announce' | None (no opinion: old rules).
    how is a short line for the caption."""
    ti = ti or {}
    if touches_game(tool, ti) and tool != "mcp__steam__restore_backup":
        if not backup_since((turn or {}).get("t0", time.time()), backups_dir):
            return ("deny", "Saves first: run backup_saves for this game, then make the change.", None)
    if not spoken_ok(turn):
        return (None, "", None)
    if destructive(tool, ti):
        return ("confirm", "Destructive change: Ryan must say yes to the read-back.", summary(tool, ti))
    if is_change(tool, ti):
        return ("announce", "Ryan asked for this out loud on the Deck.", summary(tool, ti))
    return (None, "", None)


def summary(tool, ti):
    if tool == "Bash":
        return (ti.get("description") or ti.get("command", ""))[:120]
    if tool in ("Write", "Edit", "MultiEdit"):
        return f"Edit {os.path.basename(str(ti.get('file_path', 'a file')))}"
    name = tool.replace("mcp__steam__", "").replace("_", " ")
    detail = ", ".join(f"{k} {v}" for k, v in ti.items() if isinstance(v, (str, int, float)) and k != "code")[:80]
    return f"{name.capitalize()}{': ' + detail if detail else ''}"


def is_yes(text):
    return bool(YES.search((text or "").strip()))
