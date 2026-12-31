// Runs the replay recorder on the TV with made-up frames, to see what the
// blending, encoder and sound can keep up with. Needs no video capture, so it
// can run next to PicCap. Prints the recorder's own statistics.
//
// Pictures are copied once and the UI is offered with every third, as unicapture.c does.
//
// usage: replay_bench DIR WIDTH HEIGHT FPS SECONDS video|mixed|app encode|discard [AUDIO_DEVICE]
// With HDR=1 in the environment, as for an HDR video.
#include "replay.h"
#include "utils.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <unistd.h>

#define PICTURES 4

// As the capture thread does: into the recorder's memory, or else into its own.
static void copy_picture(replay_state_t* r, frame_info_t* f, const uint8_t* src, size_t size, uint8_t* own)
{
    uint8_t* to = replay_picture_buffer(r, f->pixel_format, f->width, f->height);
    f->planes[0].buffer = to != NULL ? to : own;
    f->planes[1].buffer = f->planes[0].buffer + (size_t)f->width * f->height;
    memcpy(f->planes[0].buffer, src, size);
}

int main(int argc, char** argv)
{
    assert(argc >= 8);
    const int w = atoi(argv[2]), h = atoi(argv[3]), fps = atoi(argv[4]);
    const size_t y_size = (size_t)w * h;
    replay_config_t cfg = {
        .width = w, .height = h, .fps = fps, .bitrate = 4000000, .seconds = 60,
        .segment_seconds = 2, .dir = argv[1], .encoder_opts = "",
        .pipeline = strcmp(argv[7], "discard") == 0 ? "exec cat > /dev/null" : "",
        .audio_device = argc > 8 ? argv[8] : NULL,
        .audio_aac = true,
    };

    // Moving stripes with some noise, so the encoder has real work.
    uint8_t* pictures[PICTURES];
    for (int p = 0; p < PICTURES; p++) {
        pictures[p] = malloc(y_size * 3 / 2);
        assert(pictures[p]);
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                pictures[p][(size_t)y * w + x] = (uint8_t)(64 + ((x + y + p * 8) & 127) + (rand() & 7));
            }
        }
        memset(pictures[p] + y_size, 110 + p * 8, y_size / 2);
    }
    // Nothing, player controls over the lower third, half transparent, or a whole app.
    uint8_t* argb = calloc(1, y_size * 4);
    assert(argb);
    if (strcmp(argv[6], "mixed") == 0) {
        memset(argb + y_size * 8 / 3 / 4 * 4, 0x80, y_size * 4 / 3 / 4 * 4);
    } else if (strcmp(argv[6], "app") == 0) {
        memset(argb, 0xff, y_size * 4);
    }
    uint8_t* own_video = malloc(y_size * 3 / 2);
    uint8_t* own_ui = malloc(y_size * 4);
    assert(own_video && own_ui);

    frame_info_t video = { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = w, .height = h };
    video.planes[0].stride = video.planes[1].stride = w;
    frame_info_t ui = { .pixel_format = PIXFMT_ARGB, .width = w, .height = h };
    ui.planes[0].stride = w * 4;

    replay_state_t* r = replay_start(&cfg);
    assert(r);
    replay_set_hdr(r, getenv("HDR") != NULL);
    const uint64_t start = getticks_us();
    const uint64_t total = strtoull(argv[5], NULL, 10) * (uint64_t)fps;
    uint64_t busy = 0, offered = 0;
    for (uint64_t i = 0; i < total; i = (getticks_us() - start) * fps / 1000000) {
        const uint64_t t = getticks_us();
        const bool with_ui = offered % 3 == 0;
        if (with_ui) {
            copy_picture(r, &ui, argb, y_size * 4, own_ui);
        }
        copy_picture(r, &video, pictures[i % PICTURES], y_size * 3 / 2, own_video);
        replay_offer(r, &video, with_ui ? &ui : NULL);
        busy += getticks_us() - t;
        offered++;
        const uint64_t next = start + (i + 1) * 1000000 / fps, now = getticks_us();
        if (next > now) {
            usleep(next - now);
        }
    }
    const double secs = (getticks_us() - start) / 1e6;
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    const double cpu = u.ru_utime.tv_sec + u.ru_stime.tv_sec + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1e6;
    printf("offered %.1f fps, %.1f ms each on the capture thread; recorder used %.1f%% of one core\n",
        offered / secs, busy / 1000.0 / offered, 100 * cpu / secs);
    fflush(stdout);
    if (argc > 9) { // keep recording while a clip is saved
        assert(system(argv[9]) == 0);
    }
    replay_stop(r);
    return 0;
}
