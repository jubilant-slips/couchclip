// Host test for the replay thread: offers frames slower than the output rate
// and checks the encoder pipe receives a constant 30 fps stream of whole
// frames, and that a dying encoder is restarted without blocking offers.
#include "replay.h"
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
    assert(strstr(built, "format=i420"));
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
    printf("OK\n");
    free(nv12); free(argb); free(vbuf);
    return 0;
}
