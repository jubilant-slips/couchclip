#!/bin/sh
# Runs in the tests' Docker image: a clip server with the made-up match in its buffer.
# /demo is the folder with match.mp4, /work the repository.
set -eu
export COUCHCLIP_DIR=/tmp/couchclip COUCHCLIP_CLIPS=/tmp/clips COUCHCLIP_SAVE=/work/tools/couchclip-save.sh
export COUCHCLIP_MAX_MB=1740  # half of what the B4 has free
mkdir -p $COUCHCLIP_DIR $COUCHCLIP_CLIPS
ffmpeg -v error -i /demo/match.mp4 -t 70 -c copy -f segment -segment_time 2 -segment_format mpegts $COUCHCLIP_DIR/seg%06d.ts
# Earlier clips, for the list.
n=0
for c in "60 5 26 hours" "60 0 47 hours" "30 30 73 hours"; do
    set -- $c
    n=$((n + 1))
    ffmpeg -v error -ss "$2" -i /demo/match.mp4 -t "$1" -c copy -movflags +faststart "$COUCHCLIP_CLIPS/replay-old-$n.mp4"
    touch -d "$3 $4 ago" "$COUCHCLIP_CLIPS/replay-old-$n.mp4"
done
# The server takes a press only from the TV itself, so pass the browser's on from here.
python3 - <<'P' &
import socket, threading
def copy(a, b):
    try:
        while d := a.recv(65536): b.sendall(d)
    except OSError: pass
    for s in (a, b):
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
def join(c):
    s = socket.create_connection(("127.0.0.1", 8095))
    threading.Thread(target=copy, args=(c, s), daemon=True).start(); copy(s, c)
l = socket.create_server(("0.0.0.0", 9095))
while True: threading.Thread(target=join, args=(l.accept()[0],), daemon=True).start()
P
exec python3 /work/app/server.py
