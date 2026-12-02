#!/bin/sh
set -eu
# Docker init forwards signals to the exec'd Python process.
export DISPLAY=:99
# /tmp belongs to this single-app container; Docker start retains its files.
# Never remove the socket of a responding X server.
if timeout 2 xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
  echo "[Luxe] ERROR: display $DISPLAY already in use" >&2
  exit 1
fi
# The previous container process namespace is gone after Docker stop/kill.
# Remove only the fixed display artifacts, not the entire X11 directory.
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
echo "[Luxe] Starting Xvfb on $DISPLAY (60 readiness attempts)" >&2
Xvfb "$DISPLAY" -screen 0 1920x1080x24 -nolisten tcp &
xpid=$!
i=0
while :; do
  if ! kill -0 "$xpid" 2>/dev/null; then
    echo "[Luxe] ERROR: Xvfb exited before readiness" >&2
    exit 1
  fi
  if [ -S /tmp/.X11-unix/X99 ] && timeout 2 xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
    break
  fi
  i=$((i+1))
  if [ "$i" -ge 60 ]; then
    echo "[Luxe] ERROR: Xvfb readiness timed out" >&2
    kill "$xpid" 2>/dev/null || true
    exit 1
  fi
  sleep 1
done
echo "[Luxe] Xvfb ready; starting application" >&2
exec "$@"
