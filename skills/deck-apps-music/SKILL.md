---
name: deck-apps-music
description: Open any app or game on Ryan's Steam Deck by name and control music. Use this whenever he says open, launch, start, put on, play, pause, skip, next song, what's playing, turn the music off, or names an app (Spotify, Brave, Firefox, YouTube, Netflix, Hulu, Discord/Vesktop, Heroic, Prism, Minecraft, Roblox/Sober) or a game, even mid-game and even if he doesn't say "app".
---

# Apps and music on the Deck

Tools (steam MCP): `open_app`, `list_apps`, `music`. Use them; never describe steps.

## Open something
1. Say one short line first ("Opening Spotify.").
2. `open_app` with his words as `name` ("spotify", "the browser", "minecraft java"). It looks in Steam games,
   non-Steam shortcuts and installed Flatpaks, makes a Library shortcut the first time a Flatpak has none (so it
   runs in Game Mode), and launches it. Ambiguous result -> it returns choices: ask with AskUserQuestion (2-4).
3. Not installed -> say so in one line and offer to install it (the install skill handles Flatpaks).
4. Opening an app over a running game switches the screen to it; the game keeps running. Say "Steam button
   gets you back to the game" once.

## Music (MPRIS: works for Spotify, browsers playing media, most players)
- `music` action: `status` (what's playing, which players), `play`, `pause`, `toggle`, `next`, `previous`,
  `open_uri` (a `spotify:` URI or a link).
- "Play Spotify" / "put on music": `music status` first. Spotify not running -> `open_app spotify`, wait for
  `music status` to list it (poll 2-3 times, ~2 s apart), then `music play`. Already running -> `music play`.
- Music keeps playing behind a game: start the music, then he goes back to the game; never stop the game for it.
- "What's playing" -> one sentence: title by artist.
- "Play my X playlist / play song X": MPRIS can't search Spotify. If he gives a link or you know the exact
  `spotify:` URI, `music open_uri`. Otherwise say plainly you can open Spotify and press play on what was last
  playing, but picking a named playlist needs a Spotify link for now. Never claim it played what he named
  unless `music status` shows it.

## Done means
The tool said ok and, for music, `music status` shows Playing. Then one spoken sentence.
