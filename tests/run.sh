#!/bin/sh
# Host tests, run in tests/Dockerfile (takes about a minute):
#   docker build -t couchclip-hosttest tests
#   docker run --rm -v "$PWD:/work:ro" -w /work couchclip-hosttest tests/run.sh
set -eu
T=$(mktemp -d)
CC="gcc -std=gnu11 -O2 -Wall -Wextra -Icapture/src -Icapture/unicapture"
SRC="capture/unicapture/replay.c capture/unicapture/blend.c capture/unicapture/hdr.c capture/unicapture/replay_audio.c capture/unicapture/replay_aac.c capture/unicapture/sound_device.c capture/src/utils.c tests/host_log.c"
$CC -o "$T/host" tests/replay_host_test.c $SRC -lyuv -lpthread -lm -ldl
$CC -DPCM_LIST='getenv("FAKE_PCM")' -DQUIET_US=6000000 -o "$T/av" tests/replay_av_test.c $SRC -lyuv -lpthread -lm -ldl
$CC -o "$T/blend" tests/blend_test.c capture/unicapture/blend.c -lyuv
$CC -o "$T/hdr" tests/hdr_test.c -lm
$CC -o "$T/sound" tests/sound_device_test.c capture/unicapture/sound_device.c
$CC -o "$T/timer" tests/frame_timer_test.c
$CC -o "$T/rate" tests/rate_check_test.c capture/unicapture/rate_check.c
$CC -Wno-format -fsanitize=address -o "$T/capture" tests/capture_test.c capture/unicapture/unicapture.c capture/unicapture/converter.c capture/unicapture/blend.c \
    capture/unicapture/rate_check.c capture/src/utils.c tests/host_log.c -lyuv -lpthread -lm -ldl
$CC -Itests/fakeinclude -o "$T/log" tests/log_test.c capture/src/log.c capture/src/utils.c -lpthread
# The same under ThreadSanitizer, only when asked for (tests/run.sh tsan), because it does not
# start on every kernel. unicapture_stop() sets `running` without a lock, as upstream does.
if [ "${1:-all}" = tsan ]; then
    echo "race:unicapture_stop" > "$T/tsan.txt"
    $CC -Wno-format -g -fsanitize=thread -o "$T/tsan" tests/capture_test.c capture/unicapture/unicapture.c capture/unicapture/converter.c \
        capture/unicapture/blend.c capture/unicapture/rate_check.c capture/src/utils.c tests/host_log.c -lyuv -lpthread -lm -ldl
    TSAN_OPTIONS="suppressions=$T/tsan.txt" "$T/tsan"
    exit
fi
"$T/rate"
"$T/timer"
"$T/sound"
"$T/log"
"$T/blend"
"$T/hdr"
export PATH="$PWD/tests/fakebin:$PATH" PYTHONDONTWRITEBYTECODE=1
gst-inspect-1.0 > /dev/null 2>&1 # build the plugin cache once, not in every test

# name, record s, clip s, aac|ac3|silent, kill encoder at, checker arguments...
av() {
    name=$1 rec=$2 secs=$3 audio=$4 kill=$5
    shift 5
    mkdir "$T/$name"
    # A private process namespace would be nicer; pkill only runs in "restart".
    if "$T/av" "$T/$name" "$rec" "$secs" "$audio" $kill > "$T/$name.log" 2>&1 \
        && python3 tests/check_clip.py "$(cat "$T/$name/clip.txt")" "$@" >> "$T/$name.log" 2>&1; then
        echo "ok   $name: $(grep -h 'flashes' "$T/$name.log" | sed 's/^[^ ]* //')"
    else
        echo "FAIL $name"; sed 's/^/     /' "$T/$name.log"; touch "$T/failed"
    fi
}

# The same, but the recorder has to find the sound device: the one it should use, then as av.
auto() {
    want=$1
    shift
    DEVICE=auto WANT_DEVICE=$want FAKE_PCM=${FAKE_PCM:-$T/pcm} av "$@"
}
printf '00-12: MARS DSNOOP : MARS DSNOOP : capture 1\n00-13: MARS CAPTURE_TEST : MARS CAPTURE_TEST : capture 1\n' > "$T/pcm"
printf '01-00: MARS2 FARFIELD : MARS PCM : capture 1\n' > "$T/pcm-mic"

capture() { "$T/capture" 2> "$T/capture.log" || { cat "$T/capture.log"; touch "$T/failed"; }; }

case "${1:-all}" in
restart) av restart 32 12 aac 10 10 60 3 ;;
capture) capture ;;
all)
    capture &
    { python3 tests/ts2mp4_test.py > "$T/ts2mp4.log" 2>&1 && cat "$T/ts2mp4.log"; } || { cat "$T/ts2mp4.log"; touch "$T/failed"; } &
    { "$T/host" > "$T/host.log" 2>&1 && echo "ok   pacing"; } || { cat "$T/host.log"; touch "$T/failed"; } &
    av steady 30 20 aac "" 18 60 7 &
    av steady-ac3 30 20 ac3 "" 18 60 7 ac3 &
    FAKE_PPM=1500 av fast-clock 45 20 aac "" 18 60 7 &
    FAKE_PPM=-1500 av slow-clock 45 20 aac "" 18 60 7 &
    FAKE_GAP=12-18 av device-lost 34 25 aac "" 23 60 5 &
    FAKE_ABSENT=1 av no-device 15 10 aac "" 8 60 0 silent &
    auto plughw:0,13 auto 30 20 aac "" 18 60 7 &
    FAKE_13=absent auto plughw:0,12 auto-busy 30 20 aac "" 18 60 7 &
    FAKE_13=fast auto plughw:0,12 auto-fast 34 20 aac "" 18 60 7 &
    FAKE_13=slow auto plughw:0,12 auto-slow 34 20 aac "" 18 60 7 &
    FAKE_13=silent auto plughw:0,12 auto-silent 36 20 aac "" 18 60 7 &
    FAKE_GAP=12-18 auto plughw:0,13 auto-lost 40 30 aac "" 28 60 5 &
    FAKE_PCM=$T/pcm-mic auto "" auto-none 15 10 aac "" 8 60 0 silent &
    av no-audio 15 10 silent "" 8 60 0 notrack &
    wait ;;
esac
[ ! -e "$T/failed" ]
