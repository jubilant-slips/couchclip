// Records a screen that flashes white for 100 ms at every even second of the
// monotonic clock, with the beeps of tests/fakebin/arecord, through the real
// pipeline (x264enc instead of the TV's rvenc). Saves a clip with the real save
// script while recording. tests/check_clip.py then measures the clip.
//
// With REAL_ENCODER set it keeps the TV's own encoder, to run on the TV.
//
// DEVICE is the sound device, "auto" to find it. With WANT_DEVICE, that one has to be in use.
//
// usage: replay_av_test DIR RECORD_SECONDS CLIP_SECONDS aac|ac3|silent [KILL_ENCODER_AT]
#include "replay.h"
#include "utils.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char** argv)
{
    assert(argc >= 5);
    const int real = getenv("REAL_ENCODER") != NULL;
    const int w = real ? 1280 : 320, h = real ? 720 : 180;
    const char* dir = argv[1];
    const double seconds = atof(argv[2]);
    const double kill_at = argc > 5 ? atof(argv[5]) : -1;

    replay_config_t cfg = {
        .width = w, .height = h, .fps = 30, .bitrate = 1000000, .seconds = 60,
        .segment_seconds = 2, .dir = dir, .encoder_opts = "", .pipeline = "",
        .audio_device = strcmp(argv[4], "silent") != 0 ? (getenv("DEVICE") ? getenv("DEVICE") : "hw:0,10") : NULL,
        .audio_aac = strcmp(argv[4], "aac") == 0,
    };
    char built[2048], pipeline[2048];
    assert(replay_build_pipeline(&cfg, built, sizeof(built)) == 0);
    char* from = strstr(built, " ! rvscale");
    char* to = strstr(built, " ! h264parse");
    assert(from && to);
    snprintf(pipeline, sizeof(pipeline), "%.*s ! x264enc tune=zerolatency bitrate=1000 key-int-max=20%s",
        (int)(from - built), built, to);
    cfg.pipeline = real ? "" : pipeline;

    // Start halfway between two flashes. FAKE_GAP counts from here, and a sound device that
    // comes back during a beep cuts its start off, which looks like sound that is late.
    while (getticks_us() % 2000000 / 10000 != 100) {
        usleep(1000);
    }

    char t0[32];
    const uint64_t start = getticks_us();
    snprintf(t0, sizeof(t0), "%.6f", start / 1e6);
    setenv("FAKE_T0", t0, 1);

    replay_state_t* r = replay_start(&cfg);
    assert(r);
    uint8_t* buf = malloc((size_t)w * h * 3 / 2);
    memset(buf + w * h, 128, (size_t)w * h / 2);
    frame_info_t video = { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = w, .height = h };
    video.planes[0].buffer = buf;
    video.planes[0].stride = w;
    video.planes[1].buffer = buf + w * h;
    video.planes[1].stride = w;

    int killed = 0;
    for (uint64_t now = start; now - start < seconds * 1e6; now = getticks_us()) {
        memset(buf, now % 2000000 < 100000 ? 235 : 16, (size_t)w * h);
        replay_offer(r, &video, NULL);
        if (kill_at > 0 && !killed && now - start > kill_at * 1e6) {
            killed = 1;
            assert(system("pkill -KILL gst-launch") == 0);
        }
        usleep(8000);
    }

    char cmd[512];
    snprintf(cmd, sizeof(cmd), "COUCHCLIP_DIR=%s tools/couchclip-save.sh %s > %s/clip.txt", dir, argv[3], dir);
    const int saved = system(cmd);
    replay_status_t status;
    replay_get_status(r, &status);
    printf("device \"%s\", heard %d, lost %d\n", status.sound_device, status.sound_heard, status.sound_lost);
    if (getenv("WANT_DEVICE")) {
        assert(strcmp(status.sound_device, getenv("WANT_DEVICE")) == 0);
        assert(status.sound_heard == (status.sound_device[0] != '\0'));
        assert(status.sound_lost == !status.sound_heard);
    }
    replay_stop(r);
    free(buf);
    return saved == 0 ? 0 : 1;
}
