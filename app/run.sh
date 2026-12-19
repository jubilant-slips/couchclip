#!/bin/sh
# Boot hook: keeps the clip server running.
D=/media/developer/tvreplay
[ -f "$D/app/server.py" ] || exit 0
if [ "${1:-}" != loop ]; then
    pgrep -f "$D/app/run.sh loop" > /dev/null && exit 0
    setsid sh "$D/app/run.sh" loop > /dev/null 2>&1 < /dev/null &
    exit 0
fi
export TVREPLAY_CLIPS="$D/clips" TVREPLAY_SAVE="$D/tvreplay-save.sh"
while [ -f "$D/app/server.py" ]; do
    [ ! -s "$D/server.log" ] || mv -f "$D/server.log" "$D/server.log.1"
    python3 "$D/app/server.py" > "$D/server.log" 2>&1
    sleep 5
done
