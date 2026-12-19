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
# Run it from an unpacked package (scripts/build.sh makes one in dist/).
set -eu
what="${2:-install}"
case "$#-$what" in 1-install|2-lights|2-remove|2-check|2-report) ;; *) sed -n '2,12s/^# //p' "$0"; exit 1 ;; esac
here=$PWD
cd "$(dirname "$0")"
tv="root@$1"
D=/media/developer/couchclip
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
    exec ssh "$tv" "python3 $D/app/setup.py remove"
fi
[ -f engine/hyperion-webos ] || { echo "No recorder next to this script: run it from a package, see scripts/build.sh" >&2; exit 1; }
COPYFILE_DISABLE=1 tar cf - app engine couchclip-save.sh ts2mp4.py | ssh "$tv" \
    "mkdir -p $D/clips && rm -rf $D/engine && tar xf - -C $D && chown -R root:root $D/app $D/engine && python3 $D/app/setup.py $what"
