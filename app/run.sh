#!/bin/sh
# Keeps the clip server running. The TV runs this at boot, through a link in init.d, and
# waits for it, so it starts the loop in the background and returns.
D=/media/developer/couchclip
S=/media/developer/apps/usr/palm/services/io.github.jubilant-slips.couchclip.service
[ -f "$S/server.py" ] || exit 0
if [ "${1:-}" != loop ]; then
    pgrep -f "$S/run.sh loop" > /dev/null && exit 0
    setsid sh "$S/run.sh" loop > /dev/null 2>&1 < /dev/null &
    exit 0
fi
cd /
export COUCHCLIP_CLIPS="$D/clips" COUCHCLIP_SAVE="$S/couchclip-save.sh" PYTHONDONTWRITEBYTECODE=1
while [ -f "$S/server.py" ]; do
    [ ! -s "$D/server.log" ] || mv -f "$D/server.log" "$D/server.log.1"
    python3 "$S/server.py" > "$D/server.log" 2>&1
    sleep 5
done
