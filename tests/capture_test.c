// The capture loop with made-up frames: with lights to feed, only recording, and while
// the video capture restarts.
#include "replay.h"
#include "unicapture.h"
#include "utils.h"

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
static enum { UI_MOVES, UI_STILL, UI_ONE_ROW } ui_plays;
static int ui_grabs, row_grab, row_seen; // UI_ONE_ROW: the grabs until its change was recorded
#define ONE_ROW 333

// Stands in for the recorder. With `slots` it takes pictures in its own memory, and like
// the real one hands out another buffer after each offer.
static bool slots;
static uint8_t video_slots[2][W * H * 3 / 2], ui_slots[2][W * H * 4];

uint8_t* replay_picture_buffer(replay_state_t* replay, pixel_format_t format, int width, int height)
{
    (void)replay;
    bad += width != W || height != H;
    return !slots ? NULL : format == PIXFMT_ARGB ? ui_slots[offered_ui % 2] : video_slots[offered_video % 2];
}

void replay_offer(replay_state_t* replay, const frame_info_t* v, const frame_info_t* u)
{
    (void)replay;
    if (v->pixel_format != PIXFMT_INVALID) {
        bad += slots && v->planes[0].buffer != video_slots[offered_video % 2];
        offered_video++;
        bad += v->width != W || v->height != H || v->planes[0].buffer[0] != 90;
    }
    if (u != NULL) {
        bad += slots && u->planes[0].buffer != ui_slots[offered_ui % 2];
        offered_ui++;
        bad += u->width != W || u->height != H || u->planes[0].buffer[W * H * 4 - 1] != 7;
        if (ui_plays == UI_ONE_ROW && row_seen == 0 && u->planes[0].buffer[ONE_ROW * W * 4 + 5000] == 9) {
            row_seen = ui_grabs;
        }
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
    ui_grabs++;
    if (ui_plays == UI_MOVES) { // a block of 8 rows, as the smallest that has to show at once
        for (int y = 100; y < 108; y++) {
            ui[y * W * 4 + 3000] = (uint8_t)ui_grabs;
        }
    } else if (ui_plays == UI_ONE_ROW && ui_grabs == 20) {
        ui[ONE_ROW * W * 4 + 5000] = 9;
        row_grab = ui_grabs;
    }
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
    offered_video = offered_ui = bad = lit = held = ui_grabs = row_grab = row_seen = 0;
    unicapture_start(&s);
    sleep(3);
    unicapture_stop(&s);
    bool pass = bad == 0 && held == 0 && (lit > 60) == lights && (offered_video > 60) == with_video
        && s.metrics.framerate > 20;
    if (ui_plays == UI_MOVES) { // every change is recorded; the last copy may not be finished
        pass = pass && (offered_ui > 20) == with_ui && offered_ui >= ui_grabs - 1;
    } else { // the first, one each time 50 were the same, and the row
        const int expected = 1 + ui_grabs / 51 + (ui_plays == UI_ONE_ROW);
        pass = pass && ui_grabs > 20 && offered_ui >= expected - 1 && offered_ui <= expected + 1;
    }
    if (ui_plays == UI_ONE_ROW) {
        pass = pass && row_seen >= row_grab && row_seen - row_grab <= 8;
    }
    printf("%s %s: %d video and %d UI pictures recorded, %d to the lights, %.0f fps\n", pass ? "ok  " : "FAIL",
        name, offered_video, offered_ui, lit, s.metrics.framerate);
    return !pass;
}

// A video capture that has to be restarted. Its pictures are gone once it is stopped, and the
// first attempt to start it again fails. wait() runs on its own thread, hence the atomics.
static uint8_t* shared; // the picture, while capture runs
static int starts, stops, waiting, frame_us, fail_after;
static int waits, bad_waits; // only for the thread that waits

static int start_video(void* s)
{
    (void)s;
    if (__atomic_add_fetch(&starts, 1, __ATOMIC_SEQ_CST) == 2) {
        return -1;
    }
    uint8_t* picture = malloc(sizeof(video));
    memset(picture, 90, sizeof(video));
    __atomic_store_n(&shared, picture, __ATOMIC_SEQ_CST);
    return 0;
}
static int stop_video(void* s)
{
    (void)s;
    // Not while it is waited for, and not twice.
    uint8_t* picture = __atomic_exchange_n(&shared, NULL, __ATOMIC_SEQ_CST);
    bad += picture == NULL || __atomic_load_n(&waiting, __ATOMIC_SEQ_CST);
    free(picture);
    __atomic_add_fetch(&stops, 1, __ATOMIC_SEQ_CST);
    return 0;
}
static int wait_video(void* s)
{
    (void)s;
    __atomic_store_n(&waiting, 1, __ATOMIC_SEQ_CST);
    usleep(frame_us);
    bad_waits += __atomic_load_n(&shared, __ATOMIC_SEQ_CST) == NULL;
    __atomic_store_n(&waiting, 0, __ATOMIC_SEQ_CST);
    return ++waits == fail_after ? -99 : 0;
}
static int grab_shared(void* s, frame_info_t* f)
{
    grab_video(s, f);
    f->planes[0].buffer = __atomic_load_n(&shared, __ATOMIC_SEQ_CST);
    f->planes[1].buffer = f->planes[0].buffer + W * H;
    return 0;
}

static bool ui_on;
static int lit_again; // pictures sent after the restart
static uint64_t dark_from, dark_for; // us from the stop to the first picture without video

static int light_restart(const uint8_t* picture)
{
    lit++;
    const bool stopped = __atomic_load_n(&shared, __ATOMIC_SEQ_CST) == NULL;
    if (stopped && !ui_on) {
        bad++; // there is nothing new to send
    } else if (stopped && dark_from != 0 && dark_for == 0) {
        dark_for = getticks_us() - dark_from;
    } else if (!stopped) {
        dark_from = getticks_us();
        lit_again += __atomic_load_n(&stops, __ATOMIC_SEQ_CST) > 0;
    }
    // AddressSanitizer stops here when the picture belongs to a stopped capture.
    return *(const volatile uint8_t*)picture;
}
static int light_restart_nv12(void* d, int w, int h, uint8_t* y, uint8_t* uv, int sy, int suv)
{
    (void)d, (void)w, (void)h, (void)uv, (void)sy, (void)suv;
    return light_restart(y);
}
static int light_restart_rgb(void* d, int w, int h, uint8_t* rgb)
{
    (void)d, (void)w, (void)h;
    return light_restart(rgb);
}

// `rate`: restarted because 15 pictures a second arrive of a 30 fps video, after 2 seconds.
// Otherwise because the backend asks for it.
static int run_restart(const char* name, bool rate, bool with_ui, bool recording, pixel_format_t format)
{
    static int recorder;
    capture_backend_t vb = { .name = rate ? "libvtcapture" : "fake", .start = start_video, .terminate = stop_video,
        .wait = wait_video, .acquire_frame = grab_shared, .release_frame = release };
    capture_backend_t ub = { .name = "fake", .start = ok, .terminate = ok, .acquire_frame = grab_ui, .release_frame = release };
    unicapture_state_t s;
    unicapture_init(&s);
    s.fps = 30;
    s.source_fps = rate ? 30 : 0;
    s.target_format = format;
    s.video_capture = &vb;
    s.ui_capture = with_ui ? &ub : NULL;
    s.callback = light_restart_rgb;
    s.callback_nv12 = light_restart_nv12;
    if (recording) {
        s.replay = (replay_state_t*)&recorder;
        s.ui_interval = 3;
        s.out_width = OUT_W;
        s.out_height = OUT_H;
    }
    ui_on = with_ui;
    frame_us = rate ? 1000000 / 15 : 1000000 / 60;
    fail_after = rate ? 0 : 30;
    offered_video = offered_ui = bad = lit = held = starts = stops = waits = bad_waits = lit_again = 0;
    dark_from = dark_for = 0;
    unicapture_start(&s);
    usleep(rate ? 4200000 : 3000000);
    unicapture_stop(&s);
    bad += bad_waits;
    // Started, failed, started again; stopped for the restart and at the end.
    bool pass = bad == 0 && held == 0 && starts == 3 && stops == 2 && lit_again > 5 && shared == NULL;
    if (with_ui && rate) {
        pass = pass && dark_for > 400000; // the last picture stays for a moment
    }
    printf("%s %s: %d pictures to the lights, %d of them after the restart, %d wrong\n", pass ? "ok  " : "FAIL",
        name, lit, lit_again, bad);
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
    slots = true;
    failed += run("lights and recording, in the recorder's memory", true, true, true);
    failed += run("only recording, in the recorder's memory", false, true, true);
    for (int own = 0; own < 2; own++) {
        slots = own;
        ui_plays = UI_STILL;
        failed += run(own ? "a still UI, in the recorder's memory" : "a still UI", true, true, true);
        ui_plays = UI_ONE_ROW;
        ui[ONE_ROW * W * 4 + 5000] = 7;
        failed += run(own ? "one row changes, in the recorder's memory" : "one row changes", true, true, true);
    }
    ui_plays = UI_MOVES;
    slots = false;
    failed += run_restart("restart, NV12", false, false, false, PIXFMT_YUV420_SEMI_PLANAR);
    failed += run_restart("restart, RGB", false, false, false, PIXFMT_RGB);
    failed += run_restart("restart for the frame rate", true, false, false, PIXFMT_YUV420_SEMI_PLANAR);
    failed += run_restart("restart for the frame rate, with UI", true, true, false, PIXFMT_RGB);
    failed += run_restart("restart while recording", false, false, true, PIXFMT_YUV420_SEMI_PLANAR);
    return failed != 0;
}
