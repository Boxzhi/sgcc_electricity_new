#!/bin/sh
set -eu
# Docker init forwards signals to the exec'd Python process. Xvfb is a child of
# the same container and is stopped when the container exits.
export DISPLAY=:99
Xvfb "$DISPLAY" -screen 0 1920x1080x24 -nolisten tcp &
xpid=$!
i=0
while [ ! -S /tmp/.X11-unix/X99 ]; do
  kill -0 "$xpid" || exit 1
  i=$((i+1))
  [ "$i" -lt 50 ] || exit 1
  sleep 0.1
done
exec "$@"
