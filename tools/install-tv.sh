#!/bin/sh
# Install CouchClip on a rooted TV with Homebrew Channel, or remove it:
#   install-tv.sh TV_ADDRESS           Record only. PicCap has to be off.
#   install-tv.sh TV_ADDRESS lights    Record, and feed your lights in PicCap's
#                                      place, with the settings PicCap has now.
#   install-tv.sh TV_ADDRESS remove    Remove it, and turn PicCap back on if
#                                      "lights" turned it off. Keeps your clips.
#   install-tv.sh TV_ADDRESS check     Show whether the TV has what it needs.
#                                      Changes nothing.
#   install-tv.sh TV_ADDRESS report    Save a description of the TV, with logs, in
#                                      this folder, to send in when it goes wrong.
# Run it from an unpacked package (scripts/build.sh makes one in dist/). Homebrew Channel
# can install CouchClip too, without a computer. Both end up the same.
set -eu
what="${2:-install}"
case "$#-$what" in 1-install|2-lights|2-remove|2-check|2-report) ;; *) sed -n '2,13s/^# //p' "$0"; exit 1 ;; esac
here=$PWD
cd "$(dirname "$0")"
tv="root@$1"
T=/tmp/couchclip-install
if [ "$what" = check ]; then
    exec ssh "$tv" "sh -s check" < tv-report.sh
elif [ "$what" = report ]; then
    out="$here/couchclip-report-$(date +%Y%m%d-%H%M%S).txt"
    ssh "$tv" "sh -s report" < tv-report.sh > "$out" || { rm -f "$out"; echo "No report: could not run it on the TV" >&2; exit 1; }
    echo "Saved $out"
    echo "Read it before you post it: addresses and clip links are taken out, but check."
    echo "Then add it to https://github.com/jubilant-slips/couchclip/issues/new/choose"
    exit
elif [ "$what" = remove ]; then
    COPYFILE_DISABLE=1 tar cf - setup.py | ssh "$tv" \
        "rm -rf $T && mkdir $T && tar xf - -C $T && python3 -B $T/setup.py remove; r=\$?; rm -rf $T; exit \$r"
    exit
fi
set -- io.github.*_all.ipk
[ -f "$1" ] || { echo "No package next to this script: run it from a release, or see scripts/build.sh" >&2; exit 1; }
COPYFILE_DISABLE=1 tar cf - setup.py "$1" | ssh "$tv" \
    "rm -rf $T && mkdir $T && tar xf - -C $T && python3 -B $T/setup.py $what $T/$1; r=\$?; rm -rf $T; exit \$r"
