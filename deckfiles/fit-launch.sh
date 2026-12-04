#!/bin/bash
# claude-deck fit-launch (job 973): start a non-Steam app, then keep its windows the size of the screen.
# Game Mode (gamescope) only fills the screen for windows that ask for it; Spotify, Prism etc. open small and get bars.
# Usage (Steam shortcut exe = this file): fit-launch.sh WINDOW_CLASS COMMAND [ARGS...]
# Only windows whose WM class matches WINDOW_CLASS are touched, so a game behind it is never resized.
CLASS=$1; shift
W=${CDECK_FIT_W:-1280}; H=${CDECK_FIT_H:-800}
LOG=${XDG_STATE_HOME:-$HOME/.local/state}/claude-deck/fit-launch.log
mkdir -p "$(dirname "$LOG")"
# Steam starts shortcuts inside its runtime container, which has no xdotool: borrow the host's copy with the host's own
# loader and libraries (the container mounts the host at /run/host).
if command -v xdotool >/dev/null 2>&1; then
  xdotool() { command xdotool "$@"; }
elif [ -x /run/host/usr/bin/xdotool ]; then
  xdotool() { /run/host/usr/lib/ld-linux-x86-64.so.2 --library-path /run/host/usr/lib /run/host/usr/bin/xdotool "$@"; }
else
  echo "$(date '+%F %T') no xdotool, cannot fit $CLASS" >> "$LOG"
  exec "$@"
fi
"$@" &
APP=$!
echo "$(date '+%F %T') start class=$CLASS display=$DISPLAY cmd=$*" >> "$LOG"
# Only the app's biggest window (its main one) is fitted: dialogs and pop-ups keep their own size.
MAIN=""
fit() {
  local best=0 bw="" bwid=0 bhei=0
  for w in $(xdotool search --onlyvisible --class "$CLASS" 2>/dev/null); do
    eval "$(xdotool getwindowgeometry --shell "$w" 2>/dev/null)"
    [ "${WIDTH:-0}" -lt 200 ] && continue
    [ "$w" = "$MAIN" ] && { bw=$w; bwid=$WIDTH; bhei=$HEIGHT; break; }
    if [ $((WIDTH * HEIGHT)) -gt $best ]; then best=$((WIDTH * HEIGHT)); bw=$w; bwid=$WIDTH; bhei=$HEIGHT; fi
  done
  [ -z "$bw" ] && return
  MAIN=$bw
  if [ "$bwid" != "$W" ] || [ "$bhei" != "$H" ]; then
    xdotool windowsize "$bw" "$W" "$H" windowmove "$bw" 0 0 2>/dev/null
    echo "$(date '+%F %T') fit $bw ${bwid}x${bhei} -> ${W}x${H}" >> "$LOG"
  fi
}
# "flatpak run" hands off to its sandbox and returns at once, so follow the windows, not the launcher's pid: run until the
# app's windows have been gone for 10 s (or none showed up in 90 s).
n=0; seen=0; gone=0
while :; do
  if [ -n "$(xdotool search --onlyvisible --class "$CLASS" 2>/dev/null)" ]; then
    [ $seen -eq 0 ] && echo "$(date '+%F %T') window up after ${n}s" >> "$LOG"
    seen=1; gone=0; fit
  else
    gone=$((gone + 1))
  fi
  n=$((n + 1))
  [ $seen -eq 1 ] && [ $gone -ge 5 ] && break
  [ $seen -eq 0 ] && [ $n -ge 90 ] && { echo "$(date '+%F %T') no $CLASS window in 90 s: $(xdotool search --class "$CLASS" 2>&1 | head -3 | tr '\n' ' ')" >> "$LOG"; break; }
  if [ $seen -eq 0 ] || [ $n -lt 60 ]; then sleep 1; else sleep 2; fi
done
echo "$(date '+%F %T') end class=$CLASS" >> "$LOG"
wait "$APP"
