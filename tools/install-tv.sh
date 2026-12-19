#!/bin/sh
# Install the TV Replay app and its clip server on a rooted TV, or remove them:
#   tools/install-tv.sh TV_ADDRESS [remove]
# The recorder itself (the hyperion-webos engine) is installed separately.
set -eu
[ $# -ge 1 ] || { sed -n '2,4s/^# //p' "$0"; exit 1; }
cd "$(dirname "$0")/.."
tv="root@$1"
D=/media/developer/tvreplay
if [ "${2:-install}" = remove ]; then
    exec ssh "$tv" "python3 $D/app/setup.py remove"
fi
COPYFILE_DISABLE=1 tar cf - app -C tools tvreplay-save.sh ts2mp4.py | ssh "$tv" \
    "mkdir -p $D/clips && tar xf - -C $D && chown -R root:root $D/app && python3 $D/app/setup.py install"
