#include "unicapture.h"
#include "blend.h"
#include "converter.h"
#include "rate_check.h"
#include "replay.h"
#include "log.h"
#include "utils.h"
#include <dlfcn.h>
#include <libyuv.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define DLSYM_ERROR_CHECK()                         \
    if ((error = dlerror()) != NULL) {              \
        ERR("Error! dlsym failed, msg: %s", error); \
        return -2;                                  \
    }

static int reserve_buffer(uint8_t** buffer, size_t* capacity, size_t size)
{
    if (*capacity >= size) {
        return 0;
    }

    uint8_t* new_buffer = realloc(*buffer, size);
    if (!new_buffer) {
        return -1;
    }

    *buffer = new_buffer;
    *capacity = size;
    return 0;
}

static void borrow_frame(frame_info_t* output, const frame_info_t* input)
{
    *output = *input;
}

#define UI_SAME_STEP 8 // rows between those compared
#define UI_SAME_MAX 50 // grabs (5 s) after which the UI is copied even so

// Whether a UI picture looks like the last one copied. Reading graphics memory is slow, so
// this reads one row in 8, others each time: a change of 8 rows shows at once, and a
// smaller one that stays within 8 grabs.
static bool ui_same(const frame_info_t* grabbed, const frame_info_t* last, unsigned round)
{
    static const uint8_t order[UI_SAME_STEP] = { 0, 4, 2, 6, 1, 5, 3, 7 };
    if (last->pixel_format != PIXFMT_ARGB || last->width != grabbed->width || last->height != grabbed->height) {
        return false;
    }
    uint8_t part[1024];
    const int row = grabbed->width * 4;
    for (int y = order[round % UI_SAME_STEP]; y < grabbed->height; y += UI_SAME_STEP) {
        const uint8_t* now = grabbed->planes[0].buffer + (size_t)y * grabbed->planes[0].stride;
        const uint8_t* before = last->planes[0].buffer + (size_t)y * last->planes[0].stride;
        for (int x = 0; x < row; x += (int)sizeof(part)) {
            const int n = row - x < (int)sizeof(part) ? row - x : (int)sizeof(part);
            // Copied first: memcmp() reads such memory in small steps.
            CopyPlane(now + x, n, part, n, n, 1);
            if (memcmp(part, before + x, (size_t)n) != 0) {
                return false;
            }
        }
    }
    return true;
}

// Points `frame` at a tightly packed ARGB or NV12 picture in `buffer`.
static void point_frame(frame_info_t* frame, uint8_t* buffer, pixel_format_t format, int width, int height)
{
    memset(frame, 0, sizeof(*frame));
    frame->pixel_format = format;
    frame->width = width;
    frame->height = height;
    frame->planes[0].buffer = buffer;
    if (format == PIXFMT_ARGB) {
        frame->planes[0].stride = width * 4;
    } else {
        frame->planes[0].stride = width;
        frame->planes[1].buffer = buffer + (size_t)width * height;
        frame->planes[1].stride = width;
    }
}

static bool layout_frame(frame_info_t* frame, uint8_t** buffer, size_t* capacity, pixel_format_t format, int width, int height)
{
    const size_t pixels = (size_t)width * height;
    frame->pixel_format = PIXFMT_INVALID;
    if (reserve_buffer(buffer, capacity, format == PIXFMT_ARGB ? pixels * 4 : pixels * 3 / 2) != 0) {
        return false;
    }
    point_frame(frame, *buffer, format, width, height);
    return true;
}

// The same in the recorder's own memory if it can take this size, which saves it a copy.
static bool layout_recorded(frame_info_t* frame, uint8_t** buffer, size_t* capacity, replay_state_t* replay, const frame_info_t* src)
{
    uint8_t* slot = replay_picture_buffer(replay, src->pixel_format, src->width, src->height);
    if (slot != NULL) {
        point_frame(frame, slot, src->pixel_format, src->width, src->height);
        return true;
    }
    return layout_frame(frame, buffer, capacity, src->pixel_format, src->width, src->height);
}

static bool copy_recorded(frame_info_t* dst, uint8_t** buffer, size_t* capacity, replay_state_t* replay, const frame_info_t* src)
{
    if (!layout_recorded(dst, buffer, capacity, replay, src)) {
        return false;
    }
    const int row = src->pixel_format == PIXFMT_ARGB ? src->width * 4 : src->width;
    CopyPlane(src->planes[0].buffer, src->planes[0].stride, dst->planes[0].buffer, row, row, src->height);
    if (src->pixel_format != PIXFMT_ARGB) {
        CopyPlane(src->planes[1].buffer, src->planes[1].stride, dst->planes[1].buffer, row, row, src->height / 2);
    }
    return true;
}

static bool scale_frame(frame_info_t* dst, uint8_t** buffer, size_t* capacity, const frame_info_t* src, int width, int height)
{
    if (!layout_frame(dst, buffer, capacity, src->pixel_format, width, height)) {
        return false;
    }
    if (src->pixel_format == PIXFMT_ARGB) {
        ARGBScale(src->planes[0].buffer, src->planes[0].stride, src->width, src->height,
            dst->planes[0].buffer, dst->planes[0].stride, width, height, kFilterBilinear);
    } else {
        NV12Scale(src->planes[0].buffer, src->planes[0].stride, src->planes[1].buffer, src->planes[1].stride,
            src->width, src->height, dst->planes[0].buffer, dst->planes[0].stride,
            dst->planes[1].buffer, dst->planes[1].stride, width, height, kFilterBilinear);
    }
    return true;
}

int unicapture_init_backend(cap_backend_config_t* config, capture_backend_t* backend, const char* name)
{
    char* error;
    void* handle = dlopen(name, RTLD_LAZY);

    DBG("%s: loading...", name);

    if (handle == NULL) {
        WARN("Unable to load %s: %s", name, dlerror());
        return -1;
    }

    dlerror();

    *(void**)(&backend->init) = dlsym(handle, "capture_init");
    DLSYM_ERROR_CHECK();
    *(void**)(&backend->cleanup) = dlsym(handle, "capture_cleanup");
    DLSYM_ERROR_CHECK();

    *(void**)(&backend->start) = dlsym(handle, "capture_start");
    DLSYM_ERROR_CHECK();
    *(void**)(&backend->terminate) = dlsym(handle, "capture_terminate");
    DLSYM_ERROR_CHECK();

    *(void**)(&backend->acquire_frame) = dlsym(handle, "capture_acquire_frame");
    DLSYM_ERROR_CHECK();
    *(void**)(&backend->release_frame) = dlsym(handle, "capture_release_frame");
    DLSYM_ERROR_CHECK();

    *(void**)(&backend->wait) = dlsym(handle, "capture_wait");
    DLSYM_ERROR_CHECK();

    DBG("%s: loaded, initializing...", name);

    int ret = backend->init(config, &backend->state);

    if (ret == 0) {
        backend->name = strdup(name);
        DBG("%s: success", name);
    } else {
        ERR("%s: init failure, code: %d", name, ret);
    }

    return ret;
}

int unicapture_try_backends(cap_backend_config_t* config, capture_backend_t* backend, const char* const* candidates)
{
    int ret = 0;
    for (int i = 0; candidates[i] != NULL; i++) {
        ret = unicapture_init_backend(config, backend, candidates[i]);
        if (ret == 0) {
            DBG("try_backends: %s succeeded", candidates[i]);
            return 0;
        } else {
            WARN("try_backends: backend: %s failed with code: %d", candidates[i], ret);
        }
    }

    ERR("Try backends failed!");
    return -1;
}

void* unicapture_vsync_handler(void* data)
{
    unicapture_state_t* this = (unicapture_state_t*)data;

    rate_check_t rate = { 0 };

    INFO("vsync thread starting...");

    pthread_mutex_lock(&this->vsync_lock);
    while (this->vsync_thread_running) {
        if (this->vsync && this->video_capture_running && !this->video_capture_restart && this->video_capture->wait) {
            pthread_mutex_unlock(&this->vsync_lock);
            const int ret = this->video_capture->wait(this->video_capture->state);
            bool restart = false;
            // Only vtcapture is known to keep a divider (see rate_check.h).
            if (ret == 0 && strstr(this->video_capture->name, "libvtcapture") != NULL) {
                double source_fps;
                __atomic_load(&this->source_fps, &source_fps, __ATOMIC_RELAXED);
                restart = rate_check_frame(&rate, getticks_us(), source_fps, this->fps);
                if (restart) {
                    INFO("Video capture does not keep up with a %.2f fps source, restarting it", source_fps);
                }
            }
            if (ret == -99 || restart) { // unicapture_run() stops video capture and starts it again
                INFO("Video capture restart requested.");
                pthread_mutex_lock(&this->vsync_lock);
                this->video_capture_restart = true;
                if (restart) {
                    this->video_restarted = getticks_us();
                }
                pthread_mutex_unlock(&this->vsync_lock);
            }
        } else {
            pthread_mutex_unlock(&this->vsync_lock);
            usleep(1000000 / (this->fps == 0 ? 30 : this->fps));
        }
        pthread_mutex_lock(&this->vsync_lock);
        pthread_cond_signal(&this->vsync_cond);
    }
    pthread_mutex_unlock(&this->vsync_lock);

    INFO("vsync thread finished");

    return NULL;
}

void* unicapture_run(void* data)
{
    unicapture_state_t* this = (unicapture_state_t*)data;
    capture_backend_t* ui_capture = this->ui_capture;
    capture_backend_t* video_capture = this->video_capture;

    uint64_t framecounter = 0;
    uint64_t framecounter_start = getticks_us();

    uint64_t last_video_start = 0;
    uint64_t last_ui_start = 0;

    converter_t ui_converter;
    converter_t video_converter;
    converter_t final_converter;

    converter_init(&ui_converter);
    converter_init(&video_converter);
    converter_init(&final_converter);

    pthread_mutex_init(&this->vsync_lock, NULL);
    pthread_cond_init(&this->vsync_cond, NULL);

    frame_info_t blended_frame = { PIXFMT_INVALID };
    size_t blended_frame_capacities[MAX_PLANES] = { 0 };
    uint8_t* blend_alpha_y = NULL;
    size_t blend_alpha_y_capacity = 0;

    // Replay: full-size copies of both layers and their ambient-size versions.
    frame_info_t ui_held = { PIXFMT_INVALID }; // grabbed, not completely copied yet
    int ui_rows = 0; // rows of it copied so far
    unsigned ui_round = 0, ui_sames = 0; // grabs, and those in a row that were like the last copy
    frame_info_t ui_copy = { PIXFMT_INVALID };
    frame_info_t ui_small = { PIXFMT_INVALID };
    uint8_t *ui_copy_buf = NULL, *ui_small_buf = NULL, *video_copy_buf = NULL, *video_small_buf = NULL;
    size_t ui_copy_capacity = 0, ui_small_capacity = 0, video_copy_capacity = 0, video_small_capacity = 0;
    uint64_t ui_counter = 0;
    uint64_t step_us[5] = { 0 };
    unsigned step_frames = 0, step_ui_frames = 0;

    this->vsync_thread_running = true;
    pthread_create(&this->vsync_thread, NULL, unicapture_vsync_handler, this);

    while (this->running) {
        uint64_t now = getticks_us();

        if ((now - last_ui_start) > 1000000 && ui_capture != NULL && !this->ui_capture_running) {
            last_ui_start = now;
            DBG("Attempting UI capture init...");
            if (ui_capture->start(ui_capture->state) == 0) {
                INFO("UI capture started");
                this->ui_capture_running = true;
            }
        }

        if ((now - last_video_start) > 1000000 && video_capture != NULL && !this->video_capture_running) {
            last_video_start = now;
            DBG("Attempting video capture init...");
            if (video_capture->start(video_capture->state) == 0) {
                INFO("Video capture started");
                pthread_mutex_lock(&this->vsync_lock);
                this->video_capture_running = true;
                pthread_mutex_unlock(&this->vsync_lock);
            }
        }

        int ret = 0;
        uint64_t frame_start = getticks_us();

        pthread_mutex_lock(&this->vsync_lock);
        if (!this->video_capture_restart) {
            pthread_cond_wait(&this->vsync_cond, &this->vsync_lock);
        }
        uint64_t frame_wait = getticks_us();
        const uint64_t video_restarted = this->video_restarted;

        if (this->video_capture_restart) {
            // The vsync thread leaves video capture alone until both are cleared.
            pthread_mutex_unlock(&this->vsync_lock);
            INFO("Stopping video capture.");
            video_capture->terminate(video_capture->state);
            pthread_mutex_lock(&this->vsync_lock);
            this->video_capture_running = false;
            this->video_capture_restart = false;
        }
        pthread_mutex_unlock(&this->vsync_lock);

        frame_info_t ui_frame = { PIXFMT_INVALID };
        frame_info_t ui_frame_converted = { PIXFMT_INVALID };
        frame_info_t video_frame = { PIXFMT_INVALID };
        frame_info_t video_frame_converted = { PIXFMT_INVALID };
        // May point into a captured frame, so it must not outlive this round.
        frame_info_t final_frame = { PIXFMT_INVALID };

        // With the replay buffer on, frames are large and reading them out of
        // graphics memory is slow. So each layer is copied out exactly once. The
        // UI layer is grabbed every ui_interval frames, and that snapshot is
        // copied in as many slices, so that no single frame runs late.
        const bool replaying = this->replay != NULL && this->out_width > 0 && this->out_height > 0;
        // Only recording: nothing needs the small picture.
        const bool replay_only = replaying && this->callback == NULL && this->callback_nv12 == NULL && !this->dump_frames;
        const int ui_interval = replaying && this->ui_interval > 1 ? this->ui_interval : 1;
        if (!replaying || !this->ui_capture_running) {
            ui_held.pixel_format = PIXFMT_INVALID;
            ui_small.pixel_format = PIXFMT_INVALID;
        }
        const bool grab_ui = !replaying
            || (ui_held.pixel_format == PIXFMT_INVALID
                && (ui_small.pixel_format == PIXFMT_INVALID || ui_counter % (uint64_t)ui_interval == 0));
        ui_counter++;

        // Capture frames
        if (this->ui_capture_running && grab_ui) {
            if ((ret = ui_capture->acquire_frame(ui_capture->state, &ui_frame)) != 0) {
                ui_frame.pixel_format = PIXFMT_INVALID;
            }
        }
        const uint64_t ui_grabbed = getticks_us();

        if (this->video_capture_running) {
            if ((ret = video_capture->acquire_frame(video_capture->state, &video_frame)) != 0) {
                DBG("video_capture acquire_frame failed: %d", ret);
                video_frame.pixel_format = PIXFMT_INVALID;
            }
        }
        const uint64_t video_grabbed = getticks_us();
        // While capture restarts, the last picture stays: without the video the
        // lights would go dark for a moment.
        const bool hold = video_frame.pixel_format == PIXFMT_INVALID && video_restarted != 0
            && video_grabbed - video_restarted < 500000;

        // The raw frames are kept for release_frame().
        frame_info_t ui_raw = ui_frame;
        frame_info_t video_raw = video_frame;

        if (replaying) {
            if (ui_raw.pixel_format == PIXFMT_ARGB) {
                // Released once the last slice is copied, not at the end of this frame.
                borrow_frame(&ui_held, &ui_raw);
                ui_raw.pixel_format = PIXFMT_INVALID;
                ui_rows = 0;
                ui_round++;
                if (ui_small.pixel_format != PIXFMT_INVALID && ui_sames < UI_SAME_MAX && ui_same(&ui_held, &ui_copy, ui_round)) {
                    ui_sames++;
                    ui_capture->release_frame(ui_capture->state, &ui_held);
                    ui_held.pixel_format = PIXFMT_INVALID;
                } else {
                    ui_sames = 0;
                    if (!layout_recorded(&ui_copy, &ui_copy_buf, &ui_copy_capacity, this->replay, &ui_held)) {
                        ui_rows = ui_held.height;
                    }
                }
            }
            bool new_ui = false;
            if (ui_held.pixel_format != PIXFMT_INVALID) {
                // The very first UI picture is needed at once.
                const int slices = ui_small.pixel_format == PIXFMT_INVALID ? 1 : ui_interval;
                const int left = ui_held.height - ui_rows;
                const int slice = (ui_held.height + slices - 1) / slices;
                const int rows = left < slice ? left : slice;
                if (rows > 0) {
                    CopyPlane(ui_held.planes[0].buffer + (size_t)ui_rows * ui_held.planes[0].stride, ui_held.planes[0].stride,
                        ui_copy.planes[0].buffer + (size_t)ui_rows * ui_copy.planes[0].stride, ui_copy.planes[0].stride,
                        ui_held.width * 4, rows);
                    ui_rows += rows;
                }
                if (ui_rows >= ui_held.height) {
                    new_ui = ui_copy.pixel_format != PIXFMT_INVALID;
                    ui_capture->release_frame(ui_capture->state, &ui_held);
                    ui_held.pixel_format = PIXFMT_INVALID;
                }
            }
            const uint64_t ui_copied = getticks_us();
            if (video_raw.pixel_format == PIXFMT_YUV420_SEMI_PLANAR) {
                copy_recorded(&video_frame, &video_copy_buf, &video_copy_capacity, this->replay, &video_raw);
            }
            const uint64_t video_copied = getticks_us();

            if (!hold) {
                replay_offer(this->replay, &video_frame, new_ui ? &ui_copy : NULL);
            }

            // Scale down to the ambient size, so that everything below costs the
            // same as without the replay buffer.
            if (new_ui && !replay_only) {
                scale_frame(&ui_small, &ui_small_buf, &ui_small_capacity, &ui_copy, this->out_width, this->out_height);
            }
            if (new_ui && replay_only) {
                ui_small.pixel_format = ui_copy.pixel_format; // says that there is a UI picture
            }
            borrow_frame(&ui_frame, &ui_small);
            if (!replay_only && video_frame.pixel_format == PIXFMT_YUV420_SEMI_PLANAR) {
                const frame_info_t full = video_frame;
                scale_frame(&video_frame, &video_small_buf, &video_small_capacity, &full, this->out_width, this->out_height);
            }

            step_us[0] += ui_grabbed - frame_wait;
            step_us[1] += video_grabbed - ui_grabbed;
            step_us[2] += ui_copied - video_grabbed;
            step_us[3] += video_copied - ui_copied;
            step_us[4] += getticks_us() - video_copied;
            step_ui_frames += new_ui;
            if (++step_frames == 150) {
                DBG("replay: average us per frame: video grab %llu, copy %llu; offer and scale %llu; per UI grab: grab %llu, copy %llu",
                    (unsigned long long)(step_us[1] / step_frames), (unsigned long long)(step_us[3] / step_frames),
                    (unsigned long long)(step_us[4] / step_frames),
                    (unsigned long long)(step_us[0] / (step_ui_frames ? step_ui_frames : 1)),
                    (unsigned long long)(step_us[2] / (step_ui_frames ? step_ui_frames : 1)));
                memset(step_us, 0, sizeof(step_us));
                step_frames = step_ui_frames = 0;
            }
        }

        uint64_t frame_acquired = getticks_us();
        const bool recorded = replay_only
            && (ui_frame.pixel_format != PIXFMT_INVALID || video_frame.pixel_format != PIXFMT_INVALID);
        if (replay_only) {
            ui_frame.pixel_format = PIXFMT_INVALID;
            video_frame.pixel_format = PIXFMT_INVALID;
        }
        pixel_format_t target_format = this->target_format;
        pixel_format_t blend_format = (target_format == PIXFMT_RGB || target_format == PIXFMT_ARGB) ? PIXFMT_ARGB : PIXFMT_YUV420_SEMI_PLANAR;

        // Convert frame to suitable video formats
        if (ui_frame.pixel_format != PIXFMT_INVALID) {
            if (ui_frame.pixel_format == blend_format) {
                borrow_frame(&ui_frame_converted, &ui_frame);
            } else {
                converter_run(&ui_converter, &ui_frame, &ui_frame_converted, blend_format);
            }
        }

        if (video_frame.pixel_format != PIXFMT_INVALID) {
            if (video_frame.pixel_format == blend_format) {
                borrow_frame(&video_frame_converted, &video_frame);
            } else {
                converter_run(&video_converter, &video_frame, &video_frame_converted, blend_format);
            }
        }

        uint64_t frame_converted = getticks_us();

        bool got_frame = true;

        // Blend frames and prepare for sending
        if (video_frame_converted.pixel_format != PIXFMT_INVALID && ui_frame_converted.pixel_format != PIXFMT_INVALID) {
            const int width = video_frame_converted.width;
            const int height = video_frame_converted.height;

            if (target_format == PIXFMT_RGB || target_format == PIXFMT_ARGB) {
                if (reserve_buffer(&blended_frame.planes[0].buffer, &blended_frame_capacities[0], width * height * 4) != 0) {
                    got_frame = false;
                    WARN("Unable to allocate ARGB blend buffer");
                } else {
                    blended_frame.planes[0].stride = width * 4;
                    blended_frame.pixel_format = PIXFMT_ARGB;
                    blended_frame.width = width;
                    blended_frame.height = height;

                    ARGBBlend(ui_frame_converted.planes[0].buffer,
                        ui_frame_converted.planes[0].stride,
                        video_frame_converted.planes[0].buffer,
                        video_frame_converted.planes[0].stride,
                        blended_frame.planes[0].buffer,
                        4 * width,
                        width,
                        height);
                }
            }

            if (got_frame && target_format == PIXFMT_YUV420_SEMI_PLANAR) {
                const int uv_height = height / 2;

                if (reserve_buffer(&blended_frame.planes[0].buffer, &blended_frame_capacities[0], width * height) != 0
                    || reserve_buffer(&blended_frame.planes[1].buffer, &blended_frame_capacities[1], width * height / 2) != 0
                    || reserve_buffer(&blend_alpha_y, &blend_alpha_y_capacity, width * height) != 0) {
                    got_frame = false;
                    WARN("Unable to allocate NV12 blend buffers");
                } else {
                    blended_frame.planes[0].stride = width;
                    blended_frame.planes[1].stride = width;
                    blended_frame.height = height;
                    blended_frame.width = width;
                    blended_frame.pixel_format = PIXFMT_YUV420_SEMI_PLANAR;

                    ARGBExtractAlpha(ui_frame.planes[0].buffer,
                        ui_frame.planes[0].stride,
                        blend_alpha_y,
                        width,
                        width,
                        height);

                    blend_plane(ui_frame_converted.planes[0].buffer,
                        ui_frame_converted.planes[0].stride,
                        video_frame_converted.planes[0].buffer,
                        video_frame_converted.planes[0].stride,
                        blend_alpha_y,
                        width,
                        blended_frame.planes[0].buffer,
                        blended_frame.planes[0].stride,
                        width,
                        height);

                    blend_plane(ui_frame_converted.planes[1].buffer,
                        ui_frame_converted.planes[1].stride,
                        video_frame_converted.planes[1].buffer,
                        video_frame_converted.planes[1].stride,
                        blend_alpha_y,
                        width * 2,
                        blended_frame.planes[1].buffer,
                        blended_frame.planes[1].stride,
                        width,
                        uv_height);
                }
            }
            if (got_frame) {
                if (blended_frame.pixel_format == target_format) {
                    final_frame = blended_frame;
                } else {
                    converter_run(&final_converter, &blended_frame, &final_frame, target_format);
                }
            }
        } else if (ui_frame_converted.pixel_format != PIXFMT_INVALID) {
            if (ui_frame_converted.pixel_format == target_format) {
                borrow_frame(&final_frame, &ui_frame_converted);
            } else {
                converter_run(&final_converter, &ui_frame_converted, &final_frame, target_format);
            }
        } else if (video_frame_converted.pixel_format != PIXFMT_INVALID) {
            if (video_frame_converted.pixel_format == target_format) {
                borrow_frame(&final_frame, &video_frame_converted);
            } else {
                converter_run(&final_converter, &video_frame_converted, &final_frame, target_format);
            }
        } else {
            got_frame = recorded; // counts for the frame rate
            if (!recorded) {
                WARN("No valid frame to send...");
            }
        }

        uint64_t frame_processed = getticks_us();

        // Not got_frame: that is also set when a picture was only recorded.
        const bool have_picture = final_frame.pixel_format != PIXFMT_INVALID;

        if (this->dump_frames && have_picture && framecounter % 30 == 0) {
            char filename[256];
            snprintf(filename, sizeof(filename), "/tmp/hyperion-webos-dump.%03d.data", (int)(framecounter / 30) % 10);
            FILE* fd = fopen(filename, "wb");
            if (target_format == PIXFMT_RGB)
                fwrite(final_frame.planes[0].buffer, 3 * final_frame.width * final_frame.height, 1, fd);
            if (target_format == PIXFMT_ARGB)
                fwrite(final_frame.planes[0].buffer, 4 * final_frame.width * final_frame.height, 1, fd);
            if (target_format == PIXFMT_YUV420_SEMI_PLANAR) {
                fwrite(final_frame.planes[0].buffer, final_frame.width * final_frame.height, 1, fd);
                fwrite(final_frame.planes[1].buffer, final_frame.width * final_frame.height / 2, 1, fd);
            }
            fclose(fd);
            INFO("Buffer dumped to: %s", filename);
        }

        if (have_picture && !hold && this->callback != NULL && (target_format == PIXFMT_RGB || target_format == PIXFMT_ARGB)) {
            this->callback(this->callback_data, final_frame.width, final_frame.height, final_frame.planes[0].buffer);
        }

        if (have_picture && !hold && this->callback_nv12 != NULL && target_format == PIXFMT_YUV420_SEMI_PLANAR) {
            this->callback_nv12(this->callback_data, final_frame.width, final_frame.height, final_frame.planes[0].buffer,
                final_frame.planes[1].buffer, final_frame.planes[0].stride, final_frame.planes[1].stride);
        }

        uint64_t frame_sent = getticks_us();

        if (ui_raw.pixel_format != PIXFMT_INVALID) {
            ui_capture->release_frame(ui_capture->state, &ui_raw);
        }

        if (video_raw.pixel_format != PIXFMT_INVALID) {
            video_capture->release_frame(video_capture->state, &video_raw);
        }

        uint64_t frame_released = getticks_us();

        if (got_frame) {
            framecounter += 1;

            if (framecounter % 60 == 0) {
                double fps = (60 * 1000000.0) / (getticks_us() - framecounter_start);
                this->metrics.framerate = fps;
                DBG("Framerate: %.6f FPS; timings - wait: %lldus, acquire: %lldus, convert: %lldus, process; %lldus, send: %lldus, release: %lldus",
                    fps, frame_wait - frame_start, frame_acquired - frame_wait, frame_converted - frame_acquired, frame_processed - frame_converted, frame_sent - frame_processed, frame_released - frame_sent);

                DBG("        UI: pixfmt: %d; %dx%d", ui_frame.pixel_format, ui_frame.width, ui_frame.height);
                DBG("     VIDEO: pixfmt: %d; %dx%d", video_frame.pixel_format, video_frame.width, video_frame.height);
                DBG("CONV    UI: pixfmt: %d; %dx%d", ui_frame_converted.pixel_format, ui_frame_converted.width, ui_frame_converted.height);
                DBG("CONV VIDEO: pixfmt: %d; %dx%d", video_frame_converted.pixel_format, video_frame_converted.width, video_frame_converted.height);

                framecounter_start = getticks_us();
            }
        }
    }

    INFO("Shutting down...");

    if (this->vsync_thread_running) {
        DBG("Waiting for vsync thread to finish...");
        pthread_mutex_lock(&this->vsync_lock);
        this->vsync_thread_running = false;
        pthread_mutex_unlock(&this->vsync_lock);
        pthread_join(this->vsync_thread, NULL);
    }

    if (this->ui_capture_running) {
        DBG("Terminating UI capture...");
        ui_capture->terminate(ui_capture->state);
        this->ui_capture_running = false;
    }

    if (this->video_capture_running) {
        DBG("Terminating Video capture...");
        video_capture->terminate(video_capture->state);
        this->video_capture_running = false;
    }
    this->video_capture_restart = false;

    for (int i = 0; i < MAX_PLANES; i++) {
        if (blended_frame.planes[i].buffer != NULL) {
            free(blended_frame.planes[i].buffer);
            blended_frame.planes[i].buffer = NULL;
            blended_frame_capacities[i] = 0;
        }
    }
    free(blend_alpha_y);
    if (ui_held.pixel_format != PIXFMT_INVALID) {
        ui_capture->release_frame(ui_capture->state, &ui_held);
    }
    free(ui_copy_buf);
    free(ui_small_buf);
    free(video_copy_buf);
    free(video_small_buf);

    converter_release(&ui_converter);
    converter_release(&video_converter);
    converter_release(&final_converter);
    DBG("Done!");

    return NULL;
}

void unicapture_init(unicapture_state_t* this)
{
    memset(this, 0, sizeof(unicapture_state_t));
    this->vsync = true;
}

int unicapture_start(unicapture_state_t* this)
{
    if (this->running) {
        return 1;
    }

    this->running = true;
    pthread_create(&this->main_thread, NULL, unicapture_run, this);

    return 0;
}

int unicapture_stop(unicapture_state_t* this)
{
    if (!this->running) {
        return 1;
    }

    this->running = false;
    pthread_join(this->main_thread, NULL);

    return 0;
}
