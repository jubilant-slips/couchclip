#!/bin/sh
# Save the last N seconds of the tv-replay buffer as an MP4.
#
# Usage: tvreplay-save.sh [SECONDS] [OUTDIR]
#   SECONDS  how much to save (default 30)
#   OUTDIR   where to write the clip (default /tmp/tvreplay/clips)
#
# Environment: TVREPLAY_DIR (segment directory, default /tmp/tvreplay),
#              TVREPLAY_SEGMENT_SECONDS (default 2).
# Prints the clip path on success. No re-encoding: segments are joined and
# remuxed from MPEG-TS to MP4.
set -eu

SECONDS_WANTED="${1:-30}"
DIR="${TVREPLAY_DIR:-/tmp/tvreplay}"
OUT="${2:-$DIR/clips}"
SEG="${TVREPLAY_SEGMENT_SECONDS:-2}"

case "$SECONDS_WANTED" in
    ''|*[!0-9]*) echo "seconds must be a number" >&2; exit 2 ;;
esac

mkdir -p "$OUT"

# Whole segments covering the request, plus the one being written now.
COUNT=$(( (SECONDS_WANTED + SEG - 1) / SEG + 1 ))
FILES=$(ls -1 "$DIR"/seg*.ts 2>/dev/null | tail -n "$COUNT")
if [ -z "$FILES" ]; then
    echo "no replay segments in $DIR (is replay enabled?)" >&2
    exit 1
fi

STAMP=$(date +%Y%m%d-%H%M%S)
JOINED="$OUT/.replay-$STAMP-$$.ts"
CLIP="$OUT/replay-$STAMP.mp4"

# shellcheck disable=SC2086 # word splitting of the file list is intended
cat $FILES > "$JOINED"

if ! gst-launch-1.0 -q filesrc location="$JOINED" ! tsdemux ! h264parse \
        ! mp4mux faststart=true ! filesink location="$CLIP" >"$OUT/.remux.log" 2>&1; then
    echo "remux failed, see $OUT/.remux.log" >&2
    rm -f "$JOINED"
    exit 1
fi

rm -f "$JOINED"
echo "$CLIP"
