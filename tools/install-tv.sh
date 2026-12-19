#!/bin/sh
# Install TV Replay on a rooted TV with Homebrew Channel, or remove it:
#   install-tv.sh TV_ADDRESS           Record only. PicCap has to be off.
#   install-tv.sh TV_ADDRESS lights    Record, and feed your lights in PicCap's
#                                      place, with the settings PicCap has now.
#   install-tv.sh TV_ADDRESS remove    Remove it, and turn PicCap back on if
#                                      "lights" turned it off. Keeps your clips.
# Run it from an unpacked package (scripts/build.sh makes one in dist/).
set -eu
what="${2:-install}"
case "$#-$what" in 1-install|2-lights|2-remove) ;; *) sed -n '2,8s/^# //p' "$0"; exit 1 ;; esac
cd "$(dirname "$0")"
tv="root@$1"
D=/media/developer/tvreplay
if [ "$what" = remove ]; then
    exec ssh "$tv" "python3 $D/app/setup.py remove"
fi
[ -f engine/hyperion-webos ] || { echo "No recorder next to this script: run it from a package, see scripts/build.sh" >&2; exit 1; }
COPYFILE_DISABLE=1 tar cf - app engine tvreplay-save.sh ts2mp4.py | ssh "$tv" \
    "mkdir -p $D/clips && rm -rf $D/engine && tar xf - -C $D && chown -R root:root $D/app $D/engine && python3 $D/app/setup.py $what"
