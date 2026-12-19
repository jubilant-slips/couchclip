#!/bin/sh
# Save clips from the couchclip rolling buffer, cut at the moment of the request.
#
#   couchclip-save.sh freeze               Snapshot the buffer now; prints a snapshot id.
#   couchclip-save.sh export ID SECONDS    Write the last SECONDS before the freeze as MP4;
#                                         prints the clip path and drops the snapshot.
#   couchclip-save.sh discard ID           Drop a snapshot (e.g. the user pressed Cancel).
#   couchclip-save.sh SECONDS              freeze + export in one go.
#
# Freezing hard-links the segments (no copy, they survive the ring deleting
# them) and records how many bytes the newest segment had, so a menu shown
# after the press never ends up in the clip. Export joins segments and remuxes
# MPEG-TS to MP4 without re-encoding.
#
# Segments are picked by age (their last-write time), because their length
# follows the encoder's GOP rather than a fixed duration.
#
# Remux: uses ts2mp4.py next to this script when present (the TV's tsdemux does
# not link to mp4mux), otherwise gst-launch.
#
# Environment: COUCHCLIP_DIR (default /tmp/couchclip), COUCHCLIP_CLIPS (default
# $COUCHCLIP_DIR/clips), COUCHCLIP_KEEP=1 (export keeps the snapshot, to cut another
# length from it).
set -eu

DIR="${COUCHCLIP_DIR:-/tmp/couchclip}"
HERE="$(cd "$(dirname "$0")" && pwd)"
CLIPS="${COUCHCLIP_CLIPS:-$DIR/clips}"

die() { echo "$*" >&2; exit 1; }
is_num() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; }
check_id() { case "$1" in snap-[0-9]*) ;; *) die "bad snapshot id: $1" ;; esac; }

freeze() {
    files=$(ls -1 "$DIR"/seg*.ts 2>/dev/null) || true
    [ -n "$files" ] || die "no replay segments in $DIR (is replay enabled?)"
    id="snap-$(date +%Y%m%d-%H%M%S)-$$"
    snap="$DIR/$id"
    mkdir -p "$snap"
    newest=""
    # One ln for all of them: quick, so the cut is close to the press. The
    # oldest may be deleted by the ring meanwhile, which is fine.
    ln $files "$snap/" 2>/dev/null || true
    for f in $files; do
        newest="$f"
    done
    [ -e "$snap/${newest##*/}" ] || { rm -rf "$snap"; die "cannot hard-link in $DIR"; }
    # Size of the segment being written at the moment of the press.
    wc -c < "$newest" | tr -d ' ' > "$snap/.cut"
    date +%s > "$snap/.time"
    basename "$newest" > "$snap/.newest"
    echo "$id"
}

export_clip() {
    id="$1"; secs="$2"
    check_id "$id"; is_num "$secs" || die "seconds must be a number"
    snap="$DIR/$id"
    [ -d "$snap" ] || die "no such snapshot: $id"
    mkdir -p "$CLIPS"

    newest="$snap/$(cat "$snap/.newest")"
    cut=$(cat "$snap/.cut")
    start=$(( $(cat "$snap/.time") - secs ))

    # Every closed segment that ended inside the window, then the one that was
    # being written at the freeze (cut to its size at that moment).
    files=""
    for f in $(ls -1 "$snap"/seg*.ts); do
        [ "$f" = "$newest" ] && continue
        [ "$(stat -c %Y "$f")" -ge "$start" ] && files="$files $f"
    done
    files="$files $newest"

    joined="$snap/joined.ts"
    : > "$joined"
    for f in $files; do
        if [ "$f" = "$newest" ]; then
            head -c "$cut" "$f" >> "$joined"
        else
            cat "$f" >> "$joined"
        fi
    done

    clip="$CLIPS/replay-${id#snap-}-${secs}s.mp4"
    if [ -f "$HERE/ts2mp4.py" ]; then
        remux() { python3 "$HERE/ts2mp4.py" "$joined" "$clip"; }
    else
        remux() { gst-launch-1.0 -q filesrc location="$joined" ! tsdemux ! h264parse \
            ! mp4mux faststart=true ! filesink location="$clip"; }
    fi
    if ! remux > "$snap/remux.log" 2>&1; then
        cp "$snap/remux.log" "$CLIPS/.last-remux-error.log" 2>/dev/null || true
        die "remux failed, see $CLIPS/.last-remux-error.log"
    fi
    rm -f "$joined"
    [ -n "${COUCHCLIP_KEEP:-}" ] || rm -rf "$snap"
    echo "$clip"
}

case "${1:-}" in
    freeze) freeze ;;
    export) [ $# -eq 3 ] || die "usage: $0 export ID SECONDS"; export_clip "$2" "$3" ;;
    discard) [ $# -eq 2 ] || die "usage: $0 discard ID"; check_id "$2"; rm -rf "${DIR:?}/$2" ;;
    *)
        secs="${1:-30}"
        is_num "$secs" || die "usage: $0 [SECONDS] | freeze | export ID SECONDS | discard ID"
        id=$(freeze)
        export_clip "$id" "$secs"
        ;;
esac
