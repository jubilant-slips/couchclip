#!/bin/sh
# Runs on the TV: describes it and CouchClip for a problem report.
#   install-tv.sh TV_ADDRESS check     What the TV has of what CouchClip needs
#   install-tv.sh TV_ADDRESS report    The same, with settings, status and logs
#
# It only reads. Nothing is installed, started or captured, and CouchClip does not
# have to be installed. Plain sh, because a TV without python3 should get an answer too.
#
# Reports are posted in public: values are picked by name, only CouchClip's own log
# lines are copied, and hide() is the second line of defence. Keep it that way.

R="${COUCHCLIP_TEST_ROOT:-}"  # tests: a made-up TV in this folder
D=$R/media/developer/couchclip
SERVICES=$R/media/developer/apps/usr/palm/services
OURS=$SERVICES/io.github.jubilant-slips.couchclip.service
PICCAP=$SERVICES/org.webosbrew.piccap.service
INIT=$R/var/lib/webosbrew/init.d
RING=$R/tmp/couchclip
LOG=$R/var/log
missing=""

head_() { printf '\n## %s\n' "$1"; }
line() { printf '%-18s %s\n' "$1" "$2"; }
yes_no() { if "$@" > /dev/null 2>&1; then echo yes; else echo no; fi; }
need() { missing="$missing
  - $1"; }

# Is a program from this folder running?
runs_from() {
    for p in /proc/[0-9]*; do
        case "$(readlink "$p/exe" 2> /dev/null)" in "$1"/*) return 0 ;; esac
    done
    return 1
}

library() { ls "$R"/usr/lib/"$1"* "$R"/lib/"$1"* 2> /dev/null | sed 's|.*/||' | sort -u | tr '\n' ' '; }

# The second element does not exist, so gst-launch stops before it runs anything.
# It names the first one instead if that is what is missing.
element() {
    ! LC_ALL=C gst-launch-1.0 "$1" ! couchclip_no_such_element 2>&1 | grep -q "no element \"$1\""
}

tv() {
    head_ TV
    grep -h -E '"(hardware_id|core_os_release|product_id|webos_manufacturing_version|board_type)"' \
        "$R"/var/run/nyx/* 2> /dev/null | sed 's/^[[:space:]]*//; s/,[[:space:]]*$//' | sort -u
    line kernel "$(uname -r) $(uname -m)"
    line chip "$(cat "$R/proc/device-tree/compatible" 2> /dev/null | tr '\0' ' ')"
    line memory "$(awk '/^(MemTotal|MemAvailable)/ {printf "%s %d MB  ", $1, $2 / 1024}' /proc/meminfo)"
    for p in /tmp /media/developer; do
        line "space $p" "$(df -k "$R$p" 2> /dev/null | awk 'END {printf "%d MB free of %d MB", $(NF-2) / 1024, $(NF-4) / 1024}')"
    done
}

needs() {
    head_ "What CouchClip needs"
    root=$(yes_no test "$(id -u)" = 0)
    line root "$root"
    [ "$root" = yes ] || need "root access"

    hbc=$(yes_no test -e "$SERVICES/org.webosbrew.hbchannel.service/elevate-service")
    line "Homebrew Channel" "$hbc"
    [ "$hbc" = yes ] || need "Homebrew Channel"

    python=$(python3 --version 2>&1) || python=no
    line python3 "$python"
    [ "$python" != no ] || need "python3"

    if command -v gst-launch-1.0 > /dev/null; then
        line GStreamer "$(gst-launch-1.0 --version 2> /dev/null | sed -n 2p)"
        for e in rvenc rvscale videoconvert rawvideoparse h264parse splitmuxsink mpegtsmux; do
            has=$(yes_no element "$e")
            line "  $e" "$has"
            [ "$has" = yes ] || need "the GStreamer element $e$([ "$e" != rvenc ] || echo ', the video encoder')"
        done
    else
        line GStreamer no
        need "GStreamer (gst-launch-1.0)"
    fi

    video="$(library libvtcapture.so.1)$(library libdile_vt.so.0)"
    ui="$(library libhalgal.so)$(library libgm.so.1)"
    line "video capture" "${video:-no}"
    line "UI capture" "${ui:-no}"
    [ -n "$video" ] || need "a video capture library (libvtcapture or libdile_vt)"
    [ -n "$ui" ] || need "a UI capture library (libhalgal or libgm)"

    aac=$(library libavcodec.so.59)
    line "AAC sound" "${aac:-no, sound would be AC-3}"
    line "TV sound" "$(sound_device)"
    line "openssl (Share)" "$(yes_no command -v openssl)"
    piccap="not installed"
    [ ! -d "$PICCAP" ] || piccap=off
    [ ! -L "$INIT/piccapautostart" ] && [ ! -e "$INIT/piccapautostart" ] || piccap="starts with the TV"
    # Anything that asks for its status starts it. It only captures then with autostart.
    if grep -q '"autostart"[[:space:]]*:[[:space:]]*true' "$PICCAP/config.json" 2> /dev/null; then
        piccap="captures when started"
        ! runs_from "$PICCAP" || piccap="running, and captures by itself"
    elif runs_from "$PICCAP"; then
        piccap="running, but does not capture by itself"
    fi
    line PicCap "$piccap"
}

# The device that the recorder would try first: the rule of capture/unicapture/sound_device.c.
sound_device() {
    awk '{l = tolower($0)} !/^00-/ || !/: capture / || l ~ /mic|farfield|voice|kws|wov|pdm|feedback/ {next}
        /^00-13:/ {mix = 1} /^00-12:/ && l ~ /dsnoop/ {dsnoop = 1}
        END {print mix ? "hw:0,13" : dsnoop ? "hw:0,12" : "no known device, clips would be silent"}' \
        "$R/proc/asound/pcm" 2> /dev/null || echo unknown
}

hardware() {
    head_ "GStreamer plugins"
    ls "$R"/usr/lib/gstreamer-1.0/ 2> /dev/null | sed -n 's/^libgst\(.*\)\.so$/\1/p' | tr '\n' ' '
    echo
    head_ "Sound devices"
    cat "$R/proc/asound/pcm" 2> /dev/null || echo "(none listed)"
}

installed() {
    head_ "CouchClip"
    line version "$(cat "$OURS/version.txt" 2> /dev/null || echo unknown)"
    line app "$(yes_no test -d "$R/media/developer/apps/usr/palm/applications/io.github.jubilant-slips.couchclip")"
    # Its name up to 0.3.0. Setting up the new one removes it.
    [ ! -d "$R/media/developer/apps/usr/palm/applications/org.couchclip.app" ] || line "old app" "still there"
    line "starts with TV" "$(yes_no test -e "$INIT/70-couchclip")"
    line "clip server" "$(yes_no pgrep -f "$OURS/server.py")"
    if runs_from "$OURS"; then
        line recorder running
        # Only when it runs: asking starts it, and PicCap may have the capture.
        python3 -B -c 'import json, sys
sys.path.insert(0, sys.argv[1])
import setup
print(json.dumps(setup.engine_status(), indent=2))' "$OURS" 2>&1
    else
        line recorder "not running"
    fi
    now=$(date +%s) newest=0 count=0
    for f in "$RING"/seg*.ts; do
        [ -e "$f" ] || continue
        t=$(stat -c %Y "$f")
        count=$((count + 1))
        [ "$t" -le "$newest" ] || newest=$t
    done
    if [ $count -gt 0 ]; then
        line buffer "$count segments, $(du -sk "$RING" | cut -f1) kB, last written $((now - newest)) s ago"
    else
        line buffer empty
    fi
    line clips "$(ls "$D/clips" 2> /dev/null | grep -c '\.mp4$')"

    head_ Settings
    cat "$D/config.json" 2> /dev/null || echo "(none)"
    echo
}

log_file() {
    head_ "$1"
    if [ -s "$2" ]; then tail -n 60 "$2" | cut -c 1-400; else echo "(empty or not there)"; fi
}

# What the recorder logged, and the TV's capture library inside it. The recorder has its
# own log. The TV's has the library too, but the TV may block a program that logs a lot
# (NL_LOG_BLOCKED). webOS 10 keeps it in dbg-log, with older parts in dbg-log.N.gz, back to
# when the TV started. All apps log there: the fourth field is the program. Control
# characters go first, because awk and grep may take the log for a binary file.
recorder_messages() {
    own=no
    [ ! -s "$RING/recorder.log" ] || own=yes
    {
        cat "$RING/recorder.log.1" "$RING/recorder.log" 2> /dev/null | cut -c 1-300
        tv_messages | if [ $own = yes ]; then grep -v '^[^ ]* \[[^]]*\] hyperion-webos [A-Z]* {}'; else cat; fi
    } | sort | tail -n 5000
}

tv_messages() {
    {
        cat "$LOG/messages"
        for n in 9 8 7 6 5 4 3 2 1 0; do
            [ ! -e "$LOG/dbg-log.$n.gz" ] || gzip -dc "$LOG/dbg-log.$n.gz"
        done
        cat "$LOG/dbg-log"
    } 2> /dev/null | tr -cd '\11\12\40-\176' |
        awk '$4 == "hyperion-webos" {sub(/ user\.[a-z]+ hyperion-webos \[[^]]*\]/, ""); print substr($0, 1, 300)}'
}

logs() {
    log_file "Last failed install" "$D/install-error.txt"
    log_file "Clip server log" "$D/server.log"
    log_file "Clip server log before that" "$D/server.log.1"
    log_file "Last failed save" "$D/clips/.last-remux-error.log"
    log_file "Encoder log" "$RING/encoder.log"
    log_file "Encoder log before that" "$RING/encoder.log.1"
    log_file "Sound recorder log" "$RING/arecord.log"
    log_file "Sound recorder log before that" "$RING/arecord.log.1"

    ours=$(recorder_messages)
    # The regular lines would push out the ones that say what went wrong.
    rates='replay: composed|Framerate:'
    events=$(echo "$ours" | grep -v -E "$rates|try to update permission")
    if [ -z "$ours" ]; then
        head_ "Recorder messages"
        echo "(none found in $RING/recorder.log, /var/log/dbg-log or /var/log/messages)"
    else
        head_ "Recorder warnings and errors, and how often"
        echo "$events" | grep -E ' (WARN|ERR|ERROR) ' | sed -E 's/^[^ ]+ (\[[^]]*\] )?//; s/[0-9]+/N/g' |
            sort | uniq -c | sort -rn | head -n 30
        head_ "Recorder, from its last start"
        echo "$events" | awk '/main: (Starting up|Log opened)/ {n = 0} {line[n++] = $0} END {for (i = 0; i < n && i < 60; i++) print line[i]}'
        head_ "Recorder, latest"
        echo "$events" | tail -n 60
        echo "$ours" | grep -E "$rates" | tail -n 5
    fi
    head_ "Recorder crashes"
    ls "$R/var/log/reports/librdx" 2> /dev/null | grep hyperion || echo "(none)"
}

verdict() {
    head_ Result
    if [ -n "$missing" ]; then
        echo "CouchClip cannot record on this TV. It does not have:$missing"
    else
        echo "This TV has the parts CouchClip needs. Only installing it shows whether they work."
        case "$piccap" in *captures* | starts*) echo "PicCap is on: install with \"lights\", or turn PicCap off first." ;; esac
    fi
}

# A value as a sed pattern, or nothing if it is too short to replace safely.
literal() {
    case "$1" in 127.0.0.1 | localhost | ? | ?? | ???) return ;; esac
    [ -z "$1" ] || printf 's|%s|[hidden]|g\n' "$(printf '%s' "$1" | sed 's/[][\.*^$|]/\\&/g')"
}

# Network addresses, the name of the TV and of the lights' server, and links to clips.
hide() {
    sed -E 's/("address"[[:space:]]*:[[:space:]]*")(127\.0\.0\.1|localhost)"/\1@this-tv@"/g
        s/("address"[[:space:]]*:[[:space:]]*")[^"@]+"/\1[hidden]"/g' |
    sed "$(literal "$(sed -n 's/.*"address"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$D/config.json" 2> /dev/null)")
$(literal "$(cat "$D/clips/.key" 2> /dev/null)")
$(literal "$(uname -n)")" |
    sed -E 's/127\.0\.0\.1/@this-tv@/g
        s/([0-9]{1,3}\.){3}[0-9]{1,3}/[address]/g
        s/([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}/[address]/g
        s/[0-9A-Fa-f]{1,4}(:[0-9A-Fa-f]{0,4}){3,7}/[address]/g
        s/(fe80|f[cd][0-9A-Fa-f]{2}|2[0-9A-Fa-f]{3}):[0-9A-Fa-f:]*:[0-9A-Fa-f]*/[address]/g
        s#/([cCrR])/[A-Za-z0-9_-]{10,}#/\1/[hidden]#g
        s/@this-tv@/127.0.0.1/g'
}

main() {
    echo "CouchClip $1, $(date -u +%Y-%m-%dT%H:%MZ)"
    tv
    needs
    [ "$1" = check ] || { hardware; installed; logs; }
    verdict
}

case "${1:-}" in
    check | report) main "$1" < /dev/null 2>&1 | hide ;;
    *) echo "usage: tv-report.sh check | report" >&2; exit 1 ;;
esac
