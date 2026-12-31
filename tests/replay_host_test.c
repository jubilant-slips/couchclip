// Host test for the replay thread: offers frames slower than the output rate
// and checks the encoder pipe receives a constant 30 fps stream of whole
// frames, and that an encoder that dies or gets stuck is restarted without
// blocking offers, and never holds up the stop.
#include "hdr.h"
#include "replay.h"
#include "utils.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static long file_size(const char* p)
{
    struct stat st;
    return stat(p, &st) == 0 ? (long)st.st_size : -1;
}

// What a picture turns into on its way to the encoder: without a UI, under one that is
// empty, covers everything or half covers, and offered much faster than it is encoded.
static void test_pictures(const char* dir)
{
    const int w = 320, h = 180;
    const size_t y_size = (size_t)w * h, frame = y_size * 3 / 2;
    char path[300], pipeline[1200];
    snprintf(pipeline, sizeof(pipeline), "echo $MALLOC_MMAP_MAX_ $MALLOC_TRIM_THRESHOLD_ $MALLOC_ARENA_MAX > %s/env; exec cat > %s/pictures", dir, dir);
    replay_config_t cfg = { .width = w, .height = h, .fps = 30, .bitrate = 1000000, .seconds = 10,
        .segment_seconds = 2, .dir = dir, .encoder_opts = "", .pipeline = pipeline };
    replay_state_t* r = replay_start(&cfg);
    assert(r);
    assert(replay_picture_buffer(r, PIXFMT_YUV420_SEMI_PLANAR, w * 2, h) == NULL);
    assert(replay_picture_buffer(r, PIXFMT_RGB, w, h) == NULL);

    // Phases of 1 s: no UI, empty, opaque, half, empty again. Video pictures are one value
    // from 20 to 119, which goes up. The UI is white: Y 235 or so, colour 128.
    frame_info_t video = { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = w, .height = h };
    frame_info_t ui = { .pixel_format = PIXFMT_ARGB, .width = w, .height = h };
    video.planes[0].stride = video.planes[1].stride = w;
    ui.planes[0].stride = w * 4;
    const uint8_t alphas[] = { 0, 0, 255, 128, 0 };
    const uint64_t start = getticks_us();
    for (uint64_t now = start; now - start < 5000000; now = getticks_us()) {
        const int phase = (int)((now - start) / 1000000);
        uint8_t* slot = replay_picture_buffer(r, PIXFMT_YUV420_SEMI_PLANAR, w, h);
        assert(slot);
        memset(slot, 20 + (int)((now - start) / 50000), frame);
        video.planes[0].buffer = slot;
        video.planes[1].buffer = slot + y_size;
        if (phase > 0) {
            uint8_t* argb = replay_picture_buffer(r, PIXFMT_ARGB, w, h);
            assert(argb && argb != slot);
            memset(argb, 255, y_size * 4);
            for (size_t i = 3; i < y_size * 4; i += 4) {
                argb[i] = alphas[phase];
            }
            ui.planes[0].buffer = argb;
        }
        replay_offer(r, &video, phase > 0 ? &ui : NULL);
        assert(replay_picture_buffer(r, PIXFMT_YUV420_SEMI_PLANAR, w, h) != slot);
        usleep(1000);
    }
    replay_stop(r);

    snprintf(path, sizeof(path), "%s/pictures", dir);
    FILE* f = fopen(path, "rb");
    uint8_t* p = malloc(frame);
    int plain = 0, covered = 0, blended = 0, last = 0;
    while (fread(p, 1, frame, f) == frame) {
        // One value each: never parts of two pictures.
        for (size_t i = 1; i < frame; i++) {
            assert(p[i] == p[i < y_size ? 0 : y_size]);
        }
        const int y = p[0], uv = p[y_size];
        if (y == uv) {
            assert(y >= last && y < 120);
            last = y;
            plain++;
        } else if (y >= 230) {
            assert(uv >= 126 && uv <= 130);
            covered++;
        } else {
            // Halfway between the UI and the video, whose value comes from the colour.
            const int v = uv * 2 - 128;
            assert(abs(y - (235 + v) / 2) <= 3 && v > last);
            blended++;
        }
    }
    fclose(f);
    free(p);
    printf("pictures: %d video, %d covered, %d blended\n", plain, covered, blended);
    assert(plain > 80 && covered > 25 && covered < 35 && blended > 25 && blended < 35);

    char env[64] = "";
    snprintf(path, sizeof(path), "%s/env", dir);
    f = fopen(path, "r");
    assert(f && fgets(env, sizeof(env), f));
    fclose(f);
    assert(strcmp(env, "0 67108864 1\n") == 0);
}

// Only the video is made SDR, and only while the TV shows HDR: a UI over it is SDR already.
static void test_hdr(const char* dir)
{
    enum { W = 320, H = 180, Y_SIZE = W * H, FRAME = Y_SIZE * 3 / 2 };
    char path[300], pipeline[320];
    snprintf(path, sizeof(path), "%s/hdr", dir);
    snprintf(pipeline, sizeof(pipeline), "exec cat > %s", path);
    replay_config_t cfg = { .width = W, .height = H, .fps = 30, .bitrate = 1000000, .seconds = 10,
        .segment_seconds = 2, .dir = dir, .encoder_opts = "", .pipeline = pipeline };
    replay_state_t* r = replay_start(&cfg);
    assert(r);

    // The upper half is a white UI, the lower half grey video.
    static uint8_t nv12[FRAME], argb[Y_SIZE * 4];
    memset(nv12, 137, Y_SIZE);
    memset(nv12 + Y_SIZE, 100, Y_SIZE / 2);
    memset(argb, 255, sizeof(argb) / 2);
    frame_info_t video = { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = W, .height = H };
    frame_info_t ui = { .pixel_format = PIXFMT_ARGB, .width = W, .height = H };
    video.planes[0].buffer = nv12;
    video.planes[1].buffer = nv12 + Y_SIZE;
    video.planes[0].stride = video.planes[1].stride = W;
    ui.planes[0].buffer = argb;
    ui.planes[0].stride = W * 4;
    // SDR, HDR, and SDR again.
    for (int i = 0; i < 90; i++) {
        replay_set_hdr(r, i >= 30 && i < 60);
        replay_offer(r, &video, i == 0 ? &ui : NULL);
        usleep(33333);
    }
    replay_stop(r);

    uint8_t colour[2], in_y[2 * 2], in_uv[2] = { 100, 100 }, out_y[2 * 2];
    memset(in_y, 137, sizeof(in_y));
    hdr_to_sdr(in_y, 2, in_uv, 2, out_y, 2, colour, 2, 2, 2);
    const int bright = out_y[0];
    assert(bright > 160 && colour[0] < 100);

    static uint8_t p[FRAME];
    FILE* f = fopen(path, "rb");
    assert(f);
    int changes = 0, frames[2] = { 0, 0 }, last = 0;
    while (fread(p, 1, FRAME, f) == FRAME) {
        const int hdr = p[Y_SIZE - 1] != 137;
        assert(p[Y_SIZE - 1] == (hdr ? bright : 137) && p[FRAME - 1] == (hdr ? colour[0] : 100));
        assert(p[0] >= 234 && abs(p[Y_SIZE] - 128) <= 1);
        changes += hdr != last;
        last = hdr;
        frames[hdr]++;
    }
    fclose(f);
    printf("hdr: %d SDR and %d HDR pictures\n", frames[0], frames[1]);
    assert(changes == 2 && frames[1] >= 20 && frames[0] >= 40);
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
        .seconds = 10, .segment_seconds = 2,
        .dir = dir, .encoder_opts = "", .pipeline = pipeline,
    };

    // Default pipeline builds and mentions the key elements.
    char built[2048];
    replay_config_t def = cfg;
    def.pipeline = "";
    assert(replay_build_pipeline(&def, built, sizeof(built)) == 0);
    assert(strstr(built, "rvenc target-bitrate=1000000"));
    assert(strstr(built, "rawvideoparse format=nv12"));
    assert(strstr(built, "memory:DMABuf"));
    printf("default pipeline: %s\n", built);

    // It runs through sh -c, so the shell has to accept it, with and without sound.
    char check[2200];
    for (int sound = 0; sound < 3; sound++) {
        def.audio_device = sound ? "hw:0,10" : NULL;
        def.audio_aac = sound == 2;
        assert(replay_build_pipeline(&def, built, sizeof(built)) == 0);
        assert((strstr(built, "avenc_ac3") != NULL) == (sound == 1));
        assert((strstr(built, "aacparse") != NULL) == (sound == 2));
        FILE* sh = popen("sh -n", "w");
        snprintf(check, sizeof(check), "%s\n", built);
        fputs(check, sh);
        assert(pclose(sh) == 0);
    }

    test_pictures(dir);
    test_hdr(dir);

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

    // Offer at ~15 fps for 3 s: output must still be ~30 fps. Pauses can take longer than asked.
    const uint64_t offers_from = getticks_us();
    for (int i = 0; i < 45; i++) {
        memset(vbuf, i, (size_t)vw * vh);
        replay_offer(r, &video, &ui);
        usleep(66667);
    }
    const double offered_s = (double)(getticks_us() - offers_from) / 1e6;
    replay_stop(r);

    char out[600];
    snprintf(out, sizeof(out), "%s/out.nv12", dir);
    long size = file_size(out);
    long frames = size / (long)frame;
    printf("wrote %ld bytes = %ld frames (%.1f s at 30 fps), remainder %ld\n",
        size, frames, frames / 30.0, size % (long)frame);
    assert(size % (long)frame == 0);
    assert(frames >= offered_s * 30 - 10 && frames <= offered_s * 30 + 5);

    // Encoder that exits immediately: offers must not block, and stop is clean. The
    // status says how it went, and its message is kept when the next one starts (2 s).
    cfg.pipeline = "echo broken >&2; exit 3";
    r = replay_start(&cfg);
    assert(r);
    replay_status_t status;
    replay_get_status(r, &status);
    assert(status.restarts == 0 && status.last_exit == -1 && status.sound == NULL && !status.sound_lost);
    for (int i = 0; i < 90; i++) {
        replay_offer(r, &video, &ui);
        usleep(33333);
    }
    replay_get_status(r, &status);
    assert(status.restarts >= 1 && status.last_exit == 3);
    replay_stop(r);
    snprintf(out, sizeof(out), "%s/encoder.log.1", dir);
    assert(file_size(out) == (long)strlen("broken\n"));

    // Encoder that stops reading, and does not end when asked: stop still returns. The
    // service stops on every standby, from the thread that answers everything else.
    cfg.pipeline = "trap '' TERM; exec sleep 1000";
    r = replay_start(&cfg);
    assert(r);
    for (int i = 0; i < 60; i++) {
        replay_offer(r, &video, &ui);
        usleep(33333);
    }
    alarm(30); // rather fail than hang
    uint64_t t0 = getticks_us();
    replay_stop(r);
    alarm(0);
    printf("stop with a stuck encoder: %.1f s\n", (getticks_us() - t0) / 1e6);
    assert(getticks_us() - t0 < 6000000);

    // Encoder that gets stuck once: it is replaced, and the recording goes on.
    char once[700];
    snprintf(once, sizeof(once), "[ ! -e %s/stuck ] || exec cat > %s/again.nv12; touch %s/stuck; exec sleep 1000", dir, dir, dir);
    cfg.pipeline = once;
    r = replay_start(&cfg);
    assert(r);
    for (int i = 0; i < 18 * 30; i++) {
        replay_offer(r, &video, &ui);
        usleep(33333);
    }
    replay_get_status(r, &status);
    assert(status.restarts == 1 && status.encoding);
    replay_stop(r);
    snprintf(out, sizeof(out), "%s/again.nv12", dir);
    printf("after a stuck encoder: %ld frames\n", file_size(out) / (long)frame);
    assert(file_size(out) / (long)frame > 30 && file_size(out) % (long)frame == 0);
    printf("OK\n");
    free(nv12); free(argb); free(vbuf);
    return 0;
}
