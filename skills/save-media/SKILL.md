---
name: save-media
description: Save a video or a song onto Ryan's Steam Deck from a link. Use this whenever he says save, download, grab, keep, get this video, get this song, put this on my Deck, "save the audio", "I want this song", or gives a YouTube/TikTok/Instagram/Vimeo link and wants it on the Deck, even when he doesn't say "download".
---

# Save a video or song

Tool (steam MCP): `save_media` (url, audio). Use it; never describe steps.

1. Song, music, "the audio", "the track" -> `audio: true` (m4a into ~/Music). Anything else -> video (mp4 up to
   1080p into ~/Videos).
2. No link in the ask: if Brave or Firefox is open, ask which page with one short question; otherwise ask for the
   link. Never search and pick a video for him.
3. Say one short line first ("Saving that song."). Downloads can take a minute; the tool returns the file.
4. Answer in one line: what was saved and where ("Saved 'Bling-Bang-Bang-Born' to Music.").
5. Error "yt-dlp is not on the Deck yet": tell him Settings > Repair installs it, then try again.
5b. Error mentions ffmpeg ("whole videos need ffmpeg"): Settings > Repair installs it (one 65 MB download), then try again. Songs never need it.
6. Other errors: say the one-line reason (private video, age gate, link not supported). Don't retry more than once.
7. Songs come from YouTube with yt-dlp, never bought (Ryan, 2026-11-16).
