---
name: install
description: Install or remove things on Ryan's Steam Deck: apps (Flatpaks), games, mods, Decky plugins, Proton-GE, emulators. Use this whenever he says install, get me, download, add, set up, mod, uninstall, remove, or "can I get X on the Deck", even if he only names the app or mod.
---

# Install on the Deck (no root)

1. One short line first ("Looking up Spotify.").
2. Apps: Flatpak from Flathub, user install:
   `flatpak search <name>` -> pick the official id -> `flatpak install --user -y flathub <id>`
   (long download: run it in the background and tell him you'll say when it's done). Then `open_app` with the
   name makes the Library shortcut so it runs in Game Mode. Never pacman, never sudo.
3. Steam games: `steam_js` with `SteamClient.Installs.OpenInstallWizard([appid])` opens Steam's own install
   dialog; he confirms there. Non-Steam stores: Heroic (Epic/GOG) is installed; open it with `open_app`.
4. Mods: back up the game's saves with `backup_saves` first and say so. Use the game's mod manager if he has one
   (Stardrop for Stardew Valley is in his Library). Check the mod's page for the Deck/Proton notes first.
5. Decky plugins: the Decky store installs them; open it for him and name the plugin. Don't copy plugin files by hand.
6. Uninstall/remove is destructive: ONE read-back with AskUserQuestion ("Remove Spotify and its data?"), then
   `flatpak uninstall --user -y <id>`. Game uninstalls go through Steam.
7. Anything needing his Flathub/Steam/other login: `steam.sign_in`, never Desktop Mode.
8. Done = the command exited 0 (or the app opens). Say what got installed in one sentence.
