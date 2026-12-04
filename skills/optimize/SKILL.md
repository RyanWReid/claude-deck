---
name: optimize
description: Make a game run better, cooler, quieter or longer on battery on Ryan's Steam Deck: FPS limit, refresh rate, TDP, Proton version, launch options. Use this whenever he says it's laggy, stuttering, hot, loud, draining battery, "make it run better", "save battery", "which Proton", "it won't start", or asks about performance settings, even without naming a setting.
---

# Optimize a game

Tools (steam MCP): `get_performance`, `set_performance`, `game_info`, `list_compat_tools`, `set_compat_tool`,
`set_launch_options`, `backup_saves`. Performance tools only work in Game Mode with the game running.

1. One short line first ("Checking your settings.").
2. Read before changing: `get_performance` (FPS limit, refresh, TDP and the allowed ranges for this screen) and
   `game_info` (current Proton, launch options). Only pick values inside the ranges `get_performance` returns;
   LCD and OLED Decks differ (OLED goes to 90 Hz).
3. Battery / heat: cap FPS to half or equal the refresh (30/60, 45/90), lower refresh to match, TDP 8-10 W for
   light games. Smoothness: raise the cap, TDP off.
4. Proton: `list_compat_tools` with the game's appid lists what's installed. Changing Proton can break saves:
   `backup_saves` first, say so in one line, then `set_compat_tool`. Default (empty) is usually right; GE-Proton
   for games with video/cutscene issues.
5. Anti-cheat games (most online multiplayer): never touch Proton, launch options or files; say why and stop.
6. Say what you changed and the number ("Capped at 40 FPS, 40 Hz, about an hour more battery"). If a tool
   failed, say it didn't change.
