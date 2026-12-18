// Host test for the replay thread: offers frames slower than the output rate
// and checks the encoder pipe receives a constant 30 fps stream of whole
// frames, and that a dying encoder is restarted without blocking offers.
#include "replay.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

extern int audio_stub_rate;

static long file_size(const char* p)
{
    struct stat st;
    return stat(p, &st) == 0 ? (long)st.st_size : -1;
}

int main(void)
{
    const int w = 320, h = 180;
    const size_t frame = (size_t)w * h * 3 / 2;
    char dir[] = "/tmp/replay-test-XXXXXX";
    assert(mkdtemp(dir));

    char pipeline[512];
    snprintf(pipeline, sizeof(pipeline), "exec cat > %s/out.nv12", dir);

    replay_config_t cfg = {
        .width = w, .height = h, .fps = 30, .bitrate = 1000000,
        .seconds = 10, .segment_seconds = 2, .ui_interval = 3,
        .dir = dir, .encoder_opts = "", .pipeline = pipeline,
    };

    // Default pipeline builds and mentions the key elements.
    char built[2048];
    replay_config_t def = cfg;
    def.pipeline = "";
    assert(replay_build_pipeline(&def, false, built, sizeof(built)) == 0);
    assert(strstr(built, "rvenc target-bitrate=1000000"));
    assert(strstr(built, "format=i420"));
    assert(strstr(built, "memory:DMABuf"));
    printf("default pipeline: %s\n", built);
    // The pipeline runs through /bin/sh: it must parse (caps with parentheses need quoting).
    char check[2300];
    snprintf(check, sizeof(check), "sh -n -c \"%s\"", built);
    assert(system(check) == 0);
    assert(replay_build_pipeline(&def, true, built, sizeof(built)) == 0);
    assert(strstr(built, "fdsrc fd=3") && strstr(built, "mux.audio_%u"));
    snprintf(check, sizeof(check), "sh -n -c \"%s\"", built);
    assert(system(check) == 0);

    replay_state_t* r = replay_start(&cfg);
    assert(r);

    uint8_t* nv12 = calloc(1, frame);
    uint8_t* argb = calloc(1, (size_t)w * h * 4);
    // Video at a different size to exercise scaling.
    const int vw = 640, vh = 360;
    uint8_t* vbuf = calloc(1, (size_t)vw * vh * 3 / 2);
    frame_info_t video = { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = vw, .height = vh };
    video.planes[0].buffer = vbuf; video.planes[0].stride = vw;
    video.planes[1].buffer = vbuf + vw * vh; video.planes[1].stride = vw;
    frame_info_t ui = { .pixel_format = PIXFMT_ARGB, .width = w, .height = h };
    ui.planes[0].buffer = argb; ui.planes[0].stride = w * 4;

    // Offer at ~15 fps for 3 s: output must still be ~30 fps.
    for (int i = 0; i < 45; i++) {
        memset(vbuf, i, (size_t)vw * vh);
        replay_offer(r, &video, &ui);
        usleep(66667);
    }
    replay_stop(r);

    char out[600];
    snprintf(out, sizeof(out), "%s/out.nv12", dir);
    long size = file_size(out);
    long frames = size / (long)frame;
    printf("wrote %ld bytes = %ld frames (%.1f s at 30 fps), remainder %ld\n",
        size, frames, frames / 30.0, size % (long)frame);
    assert(size % (long)frame == 0);
    assert(frames >= 80 && frames <= 95);

    // Encoder that exits immediately: offers must not block, and stop is clean.
    cfg.pipeline = "exit 0";
    r = replay_start(&cfg);
    assert(r);
    for (int i = 0; i < 30; i++) {
        replay_offer(r, &video, &ui);
        usleep(33333);
    }
    replay_stop(r);
    // Audio-clock pacing: a correct 48 kHz clock gives ~30 fps; a clock at a
    // fifth of real time must slow video down without spinning the CPU.
    cfg.pipeline = pipeline;
    cfg.audio = true;
    for (int pass = 0; pass < 2; pass++) {
        audio_stub_rate = pass == 0 ? 48000 : 9600;
        r = replay_start(&cfg);
        assert(r);
        clock_t c0 = clock();
        for (int i = 0; i < 60; i++) {
            replay_offer(r, &video, &ui);
            usleep(33333);
        }
        replay_stop(r);
        double cpu = (double)(clock() - c0) / CLOCKS_PER_SEC;
        long f = file_size(out) / (long)frame;
        printf("audio clock %d Hz: %ld frames in 2 s, cpu %.2f s\n", audio_stub_rate, f, cpu);
        if (pass == 0) {
            assert(f >= 55 && f <= 65);
        } else {
            assert(f >= 9 && f <= 15);
        }
        assert(cpu < 1.0);
    }
    printf("OK\n");
    free(nv12); free(argb); free(vbuf);
    return 0;
}
