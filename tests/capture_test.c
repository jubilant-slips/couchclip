// The capture loop with made-up frames: with lights to feed, and only recording.
#include "replay.h"
#include "unicapture.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define W 1280
#define H 720
#define OUT_W 384
#define OUT_H 216

static uint8_t ui[W * H * 4], video[W * H * 3 / 2];
static int offered_video, offered_ui, bad, lit, held;

// Stands in for the recorder.
void replay_offer(replay_state_t* replay, const frame_info_t* v, const frame_info_t* u)
{
    (void)replay;
    if (v->pixel_format != PIXFMT_INVALID) {
        offered_video++;
        bad += v->width != W || v->height != H || v->planes[0].buffer[0] != 90;
    }
    if (u != NULL) {
        offered_ui++;
        bad += u->width != W || u->height != H || u->planes[0].buffer[W * H * 4 - 1] != 7;
    }
}

static int ok(void* s)
{
    (void)s;
    return 0;
}
static int grab_video(void* s, frame_info_t* f)
{
    (void)s;
    *f = (frame_info_t) { .pixel_format = PIXFMT_YUV420_SEMI_PLANAR, .width = W, .height = H };
    f->planes[0].buffer = video;
    f->planes[1].buffer = video + W * H;
    f->planes[0].stride = f->planes[1].stride = W;
    held++;
    return 0;
}
static int grab_ui(void* s, frame_info_t* f)
{
    (void)s;
    *f = (frame_info_t) { .pixel_format = PIXFMT_ARGB, .width = W, .height = H };
    f->planes[0].buffer = ui;
    f->planes[0].stride = W * 4;
    held++;
    return 0;
}
static int release(void* s, frame_info_t* f)
{
    (void)s;
    (void)f;
    held--;
    return 0;
}
static int light(void* d, int w, int h, uint8_t* y, uint8_t* uv, int sy, int suv)
{
    (void)d;
    (void)sy;
    (void)suv;
    lit++;
    bad += w != OUT_W || h != OUT_H || y == NULL || uv == NULL;
    return 0;
}

static int run(const char* name, bool lights, bool with_ui, bool with_video)
{
    static int recorder;
    capture_backend_t vb = { .name = "fake", .start = ok, .terminate = ok, .acquire_frame = grab_video, .release_frame = release };
    capture_backend_t ub = { .name = "fake", .start = ok, .terminate = ok, .acquire_frame = grab_ui, .release_frame = release };
    unicapture_state_t s;
    unicapture_init(&s);
    s.fps = 60;
    s.vsync = false;
    s.target_format = PIXFMT_YUV420_SEMI_PLANAR;
    s.video_capture = with_video ? &vb : NULL;
    s.ui_capture = with_ui ? &ub : NULL;
    s.callback_nv12 = lights ? light : NULL;
    s.replay = (replay_state_t*)&recorder;
    s.ui_interval = 3;
    s.out_width = OUT_W;
    s.out_height = OUT_H;
    offered_video = offered_ui = bad = lit = held = 0;
    unicapture_start(&s);
    sleep(3);
    unicapture_stop(&s);
    const bool pass = bad == 0 && held == 0 && (lit > 60) == lights && (offered_video > 60) == with_video
        && (offered_ui > 20) == with_ui && s.metrics.framerate > 20;
    printf("%s %s: %d video and %d UI pictures recorded, %d to the lights, %.0f fps\n", pass ? "ok  " : "FAIL",
        name, offered_video, offered_ui, lit, s.metrics.framerate);
    return !pass;
}

int main(void)
{
    memset(ui, 7, sizeof(ui));
    memset(video, 90, sizeof(video));
    int failed = run("lights and recording", true, true, true);
    failed += run("only recording", false, true, true);
    failed += run("only recording, video alone", false, false, true);
    failed += run("only recording, UI alone", false, true, false);
    return failed != 0;
}
