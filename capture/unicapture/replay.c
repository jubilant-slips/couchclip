#define _GNU_SOURCE
#include "replay.h"
#include "blend.h"
#include "hdr.h"
#include "log.h"
#include "replay_aac.h"
#include "replay_audio.h"
#include "utils.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <libyuv.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef F_SETPIPE_SZ
#define F_SETPIPE_SZ 1031 // missing from the TV toolchain's headers
#endif

#define REPLAY_ENCODER_RETRY_US 2000000
#define REPLAY_ENCODER_STALL_US 10000000 // longer than it takes to start
#define REPLAY_ENCODER_STOP_US 500000 // to take the last picture when the recording stops
#define REPLAY_STATS_INTERVAL_US 10000000
#define REPLAY_MAX_CATCHUP_FRAMES 5

struct _replay_state {
    replay_config_t cfg;
    char dir[256];
    char encoder_opts[256];
    char pipeline[2048];

    int width;
    int height;
    size_t y_size;
    size_t nv12_size;
    size_t argb_size;

    // Pictures change hands by swapping these, never by copying: the capture
    // thread fills one, the newest complete one waits in the mailbox, and the
    // replay thread reads the third.
    uint8_t* fill_video; // NV12, tight. Only the capture thread writes here
    uint8_t* fill_ui; // ARGB, tight
    uint8_t* argb_scratch; // only for ARGB video of another size

    // Mailbox, swapped under lock.
    pthread_mutex_t lock;
    pthread_cond_t cond;
    uint8_t* box_video;
    uint8_t* box_ui;
    bool box_has_video;
    bool box_ui_new;
    uint64_t box_seq;

    // Owned by the replay thread.
    uint8_t* work_video;
    uint8_t* work_ui;
    uint8_t* ui_nv12;
    uint8_t* ui_alpha;
    uint8_t* out;

    bool running;
    bool hdr; // set by replay_set_hdr()
    pthread_t thread;

    replay_audio_t* audio; // NULL without sound

    int encoder_fd;
    pid_t encoder_pid;
    uint64_t encoder_next_try;

    // Written by the replay thread, read for the status.
    int encoder_restarts;
    int encoder_exit; // see replay_status_t
    bool encoding;
    double encoded_fps;
};

static void copy_or_scale_nv12(const frame_info_t* src, uint8_t* dst, int w, int h)
{
    uint8_t* dst_y = dst;
    uint8_t* dst_uv = dst + (size_t)w * h;

    if (src->width == w && src->height == h) {
        CopyPlane(src->planes[0].buffer, src->planes[0].stride, dst_y, w, w, h);
        CopyPlane(src->planes[1].buffer, src->planes[1].stride, dst_uv, w, w, h / 2);
    } else {
        NV12Scale(src->planes[0].buffer, src->planes[0].stride,
            src->planes[1].buffer, src->planes[1].stride,
            src->width, src->height,
            dst_y, w, dst_uv, w, w, h, kFilterBilinear);
    }
}

static void copy_or_scale_argb(const frame_info_t* src, uint8_t* dst, int w, int h)
{
    if (src->width == w && src->height == h) {
        ARGBCopy(src->planes[0].buffer, src->planes[0].stride, dst, w * 4, w, h);
    } else {
        ARGBScale(src->planes[0].buffer, src->planes[0].stride, src->width, src->height,
            dst, w * 4, w, h, kFilterBilinear);
    }
}

static void swap_pictures(uint8_t** a, uint8_t** b)
{
    uint8_t* t = *a;
    *a = *b;
    *b = t;
}

static bool convert_argb_video(replay_state_t* this, const frame_info_t* video)
{
    const uint8_t* argb = video->planes[0].buffer;
    int stride = video->planes[0].stride;
    if (video->width != this->width || video->height != this->height) {
        if (this->argb_scratch == NULL && (this->argb_scratch = malloc(this->argb_size)) == NULL) {
            return false;
        }
        copy_or_scale_argb(video, this->argb_scratch, this->width, this->height);
        argb = this->argb_scratch;
        stride = this->width * 4;
    }
    ARGBToNV12(argb, stride, this->fill_video, this->width,
        this->fill_video + this->y_size, this->width, this->width, this->height);
    return true;
}

uint8_t* replay_picture_buffer(replay_state_t* this, pixel_format_t format, int width, int height)
{
    if (this == NULL || width != this->width || height != this->height) {
        return NULL;
    }
    return format == PIXFMT_YUV420_SEMI_PLANAR ? this->fill_video : format == PIXFMT_ARGB ? this->fill_ui : NULL;
}

void replay_offer(replay_state_t* this, const frame_info_t* video, const frame_info_t* ui)
{
    if (this == NULL) {
        return;
    }

    bool want_ui = ui != NULL && ui->pixel_format == PIXFMT_ARGB;
    bool have_video = video != NULL && video->pixel_format != PIXFMT_INVALID;

    if (!want_ui && !have_video) {
        return;
    }

    // Outside the lock: nobody else touches the buffers to fill.
    if (have_video && video->planes[0].buffer != this->fill_video) {
        if (video->pixel_format == PIXFMT_YUV420_SEMI_PLANAR) {
            copy_or_scale_nv12(video, this->fill_video, this->width, this->height);
        } else {
            // Rare: backends that hand out ARGB video.
            have_video = video->pixel_format == PIXFMT_ARGB && convert_argb_video(this, video);
        }
    }
    if (want_ui && ui->planes[0].buffer != this->fill_ui) {
        copy_or_scale_argb(ui, this->fill_ui, this->width, this->height);
    }

    pthread_mutex_lock(&this->lock);
    if (have_video) {
        swap_pictures(&this->fill_video, &this->box_video);
        this->box_has_video = true;
    }
    if (want_ui) {
        swap_pictures(&this->fill_ui, &this->box_ui);
        this->box_ui_new = true;
    }
    this->box_seq++;
    pthread_cond_signal(&this->cond);
    pthread_mutex_unlock(&this->lock);
}

void replay_set_hdr(replay_state_t* this, bool hdr)
{
    if (this != NULL && __atomic_exchange_n(&this->hdr, hdr, __ATOMIC_RELAXED) != hdr) {
        INFO("replay: the video is %s", hdr ? "HDR, converting it" : "SDR");
    }
}

static bool has_audio(const replay_config_t* c)
{
    return c->audio_device != NULL && c->audio_device[0] != '\0';
}

int replay_build_pipeline(const replay_config_t* c, char* out, size_t out_size)
{
    if (c->pipeline != NULL && c->pipeline[0] != '\0') {
        int n = snprintf(out, out_size, "%s", c->pipeline);
        return (n < 0 || (size_t)n >= out_size) ? -1 : 0;
    }

    long long segment_ns = (long long)c->segment_seconds * 1000000000LL;
    int frame_size = c->width * c->height * 3 / 2;

    // Verified on a B4 (webOS 10.3.2): rvscale must output DMABuf for rvenc,
    // and takes only DMA memory, which it offers to the element before it. From
    // rawvideoparse it gets ordinary memory and encodes noise. So videoconvert is
    // here to copy, and the other transfer function (7 instead of 5) is only there
    // because it passes pictures on uncopied when nothing differs. It does not
    // convert for that, and rvenc writes no colour information. rvenc ignores
    // keyframe requests (GOP is 20 frames), so segment length varies and the
    // replay thread prunes old segments by age instead of max-files.
    // Sound arrives on fd 3: as AAC, or as raw PCM to encode to AC-3, because the
    // TV's GStreamer has no AAC encoder.
    char audio[512] = "";
    if (has_audio(c) && c->audio_aac) {
        snprintf(audio, sizeof(audio),
            " fdsrc fd=3 ! 'audio/mpeg,mpegversion=4,stream-format=adts' ! aacparse"
            " ! queue max-size-buffers=0 max-size-bytes=0 max-size-time=3000000000 ! mux.audio_0");
    } else if (has_audio(c)) {
        snprintf(audio, sizeof(audio),
            " fdsrc fd=3 ! rawaudioparse format=pcm pcm-format=s16le sample-rate=%d num-channels=%d"
            " ! queue max-size-buffers=0 max-size-bytes=0 max-size-time=3000000000"
            " ! audioconvert ! avenc_ac3 bitrate=192000 ! ac3parse ! mux.audio_0",
            REPLAY_AUDIO_RATE, REPLAY_AUDIO_CHANNELS);
    }

    int n = snprintf(out, out_size,
        "exec gst-launch-1.0 -q"
        " fdsrc fd=0 blocksize=%d"
        " ! rawvideoparse format=nv12 width=%d height=%d framerate=%d/1"
        " ! queue max-size-buffers=3"
        " ! videoconvert ! video/x-raw,format=NV12,colorimetry=2:3:7:1"
        " ! rvscale ! 'video/x-raw(memory:DMABuf),format=NV12,width=%d,height=%d'"
        " ! queue max-size-buffers=3"
        " ! rvenc target-bitrate=%d %s"
        " ! h264parse config-interval=-1"
        " ! splitmuxsink name=mux muxer=mpegtsmux location=%s/seg%%06d.ts"
        " max-size-time=%lld%s",
        frame_size, c->width, c->height, c->fps,
        c->width, c->height,
        c->bitrate, c->encoder_opts ? c->encoder_opts : "",
        c->dir, segment_ns, audio);
    return (n < 0 || (size_t)n >= out_size) ? -1 : 0;
}

static void clear_segments(const char* dir)
{
    DIR* d = opendir(dir);
    if (d == NULL) {
        return;
    }
    struct dirent* e;
    char path[512];
    while ((e = readdir(d)) != NULL) {
        size_t len = strlen(e->d_name);
        if (strncmp(e->d_name, "seg", 3) == 0 && len > 3 && strcmp(e->d_name + len - 3, ".ts") == 0) {
            snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
            unlink(path);
        }
    }
    closedir(d);
}

// Delete segments last written more than max_age_s ago. Segment length
// depends on the encoder's GOP, so the ring is bounded by age, not count.
static void prune_segments(const char* dir, int max_age_s)
{
    DIR* d = opendir(dir);
    if (d == NULL) {
        return;
    }
    time_t limit = time(NULL) - max_age_s;
    struct dirent* e;
    struct stat st;
    char path[512];
    while ((e = readdir(d)) != NULL) {
        size_t len = strlen(e->d_name);
        if (strncmp(e->d_name, "seg", 3) != 0 || len <= 3 || strcmp(e->d_name + len - 3, ".ts") != 0) {
            continue;
        }
        snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
        if (stat(path, &st) == 0 && st.st_mtime < limit) {
            unlink(path);
        }
    }
    closedir(d);
}

// How the encoder ended: its exit status, or 128 + the signal, as in a shell.
static int exit_code(int status)
{
    return WIFSIGNALED(status) ? 128 + WTERMSIG(status) : WEXITSTATUS(status);
}

// Waits up to this many tenths of a second. Returns whether the encoder ended.
static bool encoder_ended(replay_state_t* this, int tenths, int* status)
{
    for (int i = 0; i < tenths; i++) {
        if (waitpid(this->encoder_pid, status, WNOHANG) == this->encoder_pid) {
            return true;
        }
        usleep(100000);
    }
    return false;
}

// Returns how the encoder ended, or -1 if there was none or it cannot be ended.
// Never waits for it without a limit: the service stops when this thread does.
static int encoder_close(replay_state_t* this)
{
    int status = 0;
    __atomic_store_n(&this->encoding, false, __ATOMIC_RELAXED);
    if (this->encoder_fd >= 0) {
        close(this->encoder_fd);
        this->encoder_fd = -1;
    }
    if (this->audio != NULL) {
        replay_audio_detach(this->audio);
    }
    if (this->encoder_pid > 0) {
        // Closing stdin sends EOS through the pipeline; give it a moment to
        // finalize the current segment before forcing it down.
        bool ended = encoder_ended(this, 20, &status);
        if (!ended) {
            kill(this->encoder_pid, SIGTERM);
            ended = encoder_ended(this, 10, &status);
        }
        if (!ended) {
            kill(this->encoder_pid, SIGKILL);
            ended = encoder_ended(this, 10, &status);
        }
        if (!ended) {
            WARN("replay: encoder (pid %d) does not end, leaving it", (int)this->encoder_pid);
        }
        this->encoder_pid = -1;
        return ended ? exit_code(status) : -1;
    }
    return -1;
}

static int encoder_open(replay_state_t* this)
{
    int fds[2];
    int audio_fds[2] = { -1, -1 };
    if (pipe2(fds, O_CLOEXEC) != 0) {
        ERR("replay: pipe failed: %s", strerror(errno));
        return -1;
    }
    // Room for a whole picture (1.4 MB, which the kernel rounds up to 2). Through
    // less, the encoder reads it in parts and copies them together again. Over 1 MB
    // takes root, and without a larger pipe it still works.
    if (fcntl(fds[1], F_SETPIPE_SZ, (int)this->nv12_size) < 0) {
        fcntl(fds[1], F_SETPIPE_SZ, 1 << 20);
    }
    // Only our end: an encoder that stops reading must not hold this thread.
    fcntl(fds[1], F_SETFL, fcntl(fds[1], F_GETFL) | O_NONBLOCK);
    if (this->audio != NULL && pipe2(audio_fds, O_CLOEXEC) != 0) {
        ERR("replay: audio pipe failed: %s", strerror(errno));
        close(fds[0]);
        close(fds[1]);
        return -1;
    }

    // Segment names and timestamps start over with every encoder, so a clip
    // can only be cut from one encoder's segments.
    clear_segments(this->dir);

    char log_path[512];
    snprintf(log_path, sizeof(log_path), "%s/encoder.log", this->dir);
    keep_old_log(log_path);

    pid_t pid = fork();
    if (pid < 0) {
        ERR("replay: fork failed: %s", strerror(errno));
        close(fds[0]);
        close(fds[1]);
        if (this->audio != NULL) {
            close(audio_fds[0]);
            close(audio_fds[1]);
        }
        return -1;
    }

    if (pid == 0) {
        dup2(fds[0], STDIN_FILENO);
        int first_unused = 3;
        if (this->audio != NULL) {
            // dup2 to the same number would leave close-on-exec set.
            if (audio_fds[0] == 3) {
                fcntl(3, F_SETFD, 0);
            } else {
                dup2(audio_fds[0], 3);
            }
            first_unused = 4;
        }
        int log_fd = open(log_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (log_fd >= 0) {
            dup2(log_fd, STDOUT_FILENO);
            dup2(log_fd, STDERR_FILENO);
        }
        // Close everything else we inherited (capture device fds, sockets).
        for (int fd = first_unused; fd < 1024; fd++) {
            close(fd);
        }
        signal(SIGPIPE, SIG_DFL);
        // GStreamer allocates every picture anew. In a 32-bit program glibc gets
        // anything over 512 kB from the kernel and gives it back each time: 1,400 page
        // faults per picture on a B4. This makes it keep that memory.
        setenv("MALLOC_MMAP_MAX_", "0", 1);
        setenv("MALLOC_TRIM_THRESHOLD_", "67108864", 1);
        setenv("MALLOC_ARENA_MAX", "1", 1); // the others cannot hold a picture
        execl("/bin/sh", "sh", "-c", this->pipeline, (char*)NULL);
        _exit(127);
    }

    close(fds[0]);
    this->encoder_fd = fds[1];
    if (this->audio != NULL) {
        close(audio_fds[0]);
        replay_audio_attach(this->audio, audio_fds[1]);
    }
    this->encoder_pid = pid;
    __atomic_store_n(&this->encoding, true, __ATOMIC_RELAXED);
    INFO("replay: encoder started (pid %d)", (int)pid);
    return 0;
}

// Sends one picture. Fails when the encoder is gone, or takes nothing for too long:
// ETIMEDOUT, or ECANCELED when the recording is stopping anyway.
static int write_picture(replay_state_t* this, const uint8_t* buf, size_t len)
{
    uint64_t progress = getticks_us();
    while (len > 0) {
        ssize_t n = write(this->encoder_fd, buf, len);
        if (n > 0) {
            buf += n;
            len -= (size_t)n;
            progress = getticks_us();
            continue;
        }
        if (n < 0 && errno == EINTR) {
            continue;
        }
        if (n < 0 && errno != EAGAIN) {
            return -1;
        }
        const bool stopping = !__atomic_load_n(&this->running, __ATOMIC_RELAXED);
        if (getticks_us() - progress > (stopping ? REPLAY_ENCODER_STOP_US : REPLAY_ENCODER_STALL_US)) {
            errno = stopping ? ECANCELED : ETIMEDOUT;
            return -1;
        }
        struct pollfd p = { .fd = this->encoder_fd, .events = POLLOUT };
        poll(&p, 1, 100);
    }
    return 0;
}

static void* replay_run(void* data)
{
    replay_state_t* this = (replay_state_t*)data;

    // Lower priority than the capture/ambient thread: replay may drop frames,
    // the lights may not.
    setpriority(PRIO_PROCESS, (id_t)syscall(SYS_gettid), 5);

    const uint64_t fps = (uint64_t)this->cfg.fps;
    const uint64_t period_us = 1000000ULL / fps;
    const int w = this->width;
    const int h = this->height;

    uint64_t last_seq = 0;
    bool have_video = false;
    bool have_ui = false;
    bool ui_dirty = false;
    const uint8_t* picture = NULL; // what the encoder gets: one of our buffers
    enum ui_coverage coverage = UI_MIXED;

    // Frame n of an encoder run belongs to real time clock_start + n / fps.
    uint64_t clock_start = 0;
    uint64_t written = 0;
    uint64_t stats_start = getticks_us();
    uint64_t last_prune = 0;
    uint64_t stat_composed = 0, stat_written = 0, stat_dups = 0, stat_compose_us = 0;

    while (__atomic_load_n(&this->running, __ATOMIC_RELAXED)) {
        uint64_t now = getticks_us();

        if (this->encoder_fd < 0 && now >= this->encoder_next_try) {
            if (encoder_open(this) != 0) {
                this->encoder_next_try = now + REPLAY_ENCODER_RETRY_US;
            }
            clock_start = 0;
        }

        // Pick up the newest offered frames.
        bool new_video = false;
        pthread_mutex_lock(&this->lock);
        if (this->box_seq != last_seq) {
            last_seq = this->box_seq;
            if (this->box_has_video) {
                swap_pictures(&this->work_video, &this->box_video);
                this->box_has_video = false;
                have_video = true;
                new_video = true;
            }
            if (this->box_ui_new) {
                swap_pictures(&this->work_ui, &this->box_ui);
                this->box_ui_new = false;
                ui_dirty = true;
            }
        }
        pthread_mutex_unlock(&this->lock);

        // Nothing to prepare when only something invisible changed: the video under
        // a full-screen app, or a UI that was and stays empty.
        const uint64_t t0 = getticks_us();
        bool changed = new_video && !(have_ui && coverage == UI_OPAQUE);
        if (ui_dirty) {
            const bool was_empty = have_ui && coverage == UI_TRANSPARENT;
            coverage = argb_coverage(this->work_ui, this->y_size);
            if (coverage != UI_TRANSPARENT || !have_video) {
                ARGBToNV12(this->work_ui, w * 4, this->ui_nv12, w, this->ui_nv12 + this->y_size, w, w, h);
            }
            if (coverage == UI_MIXED) {
                ARGBExtractAlpha(this->work_ui, w * 4, this->ui_alpha, w, w, h);
            }
            changed = changed || !(was_empty && coverage == UI_TRANSPARENT && have_video);
            ui_dirty = false;
            have_ui = true;
        }
        if (changed) {
            if (have_ui && (coverage == UI_OPAQUE || !have_video)) {
                picture = this->ui_nv12;
            } else {
                picture = this->work_video;
                if (__atomic_load_n(&this->hdr, __ATOMIC_RELAXED)) {
                    // Before the UI goes over it, which is SDR. Not in place: the capture
                    // thread may still be scaling this picture down for the lights.
                    hdr_to_sdr(picture, w, picture + this->y_size, w, this->out, w, this->out + this->y_size, w, w, h);
                    picture = this->out;
                }
            }
            if (picture != this->ui_nv12 && have_ui && coverage == UI_MIXED) {
                blend_plane(this->ui_nv12, w, picture, w, this->ui_alpha, w, this->out, w, w, h);
                blend_plane(this->ui_nv12 + this->y_size, w, picture + this->y_size, w,
                    this->ui_alpha, w * 2, this->out + this->y_size, w, w, h / 2);
                picture = this->out;
            }
            stat_composed++;
            stat_compose_us += getticks_us() - t0;
        }

        // Emit at a constant frame rate, repeating the last picture when the
        // capture side is slower, so clip timing matches real time.
        if (picture != NULL && this->encoder_fd >= 0) {
            now = getticks_us();
            if (clock_start == 0) {
                clock_start = now;
                written = 0;
                if (this->audio != NULL) {
                    replay_audio_set_epoch(this->audio, clock_start);
                }
            }
            uint64_t due = (now - clock_start) * fps / 1000000 + 1;
            if (due > written + fps * 2) {
                // Long stall (slow encoder start, suspend): leave the gap out of
                // the clip instead of bursting. The sound skips the same gap.
                clock_start = now - written * 1000000 / fps;
                due = written + 1;
                if (this->audio != NULL) {
                    replay_audio_set_epoch(this->audio, clock_start);
                }
            }
            int n = 0;
            while (written < due && n < REPLAY_MAX_CATCHUP_FRAMES) {
                if (write_picture(this, picture, this->nv12_size) != 0) {
                    if (errno == ECANCELED) {
                        break; // closed below, when the loop ends
                    }
                    const char* why = errno == ETIMEDOUT ? "it takes no more pictures" : strerror(errno);
                    const int code = encoder_close(this);
                    WARN("replay: encoder failed (%s), exit status %d, restarting", why, code);
                    __atomic_store_n(&this->encoder_exit, code, __ATOMIC_RELAXED);
                    __atomic_fetch_add(&this->encoder_restarts, 1, __ATOMIC_RELAXED);
                    this->encoder_next_try = getticks_us() + REPLAY_ENCODER_RETRY_US;
                    break;
                }
                if (n > 0) {
                    stat_dups++;
                }
                written++;
                stat_written++;
                n++;
            }
        }

        now = getticks_us();
        if (now - last_prune >= 1000000) {
            prune_segments(this->dir, this->cfg.seconds + 5);
            last_prune = now;
        }
        if (now - stats_start >= REPLAY_STATS_INTERVAL_US) {
            double secs = (now - stats_start) / 1e6;
            double encoded = stat_written / secs;
            __atomic_store(&this->encoded_fps, &encoded, __ATOMIC_RELAXED);
            INFO("replay: composed %.1f fps (avg %llu us), encoded %.1f fps, repeats %llu, encoder restarts %d",
                stat_composed / secs,
                (unsigned long long)(stat_composed ? stat_compose_us / stat_composed : 0),
                encoded, (unsigned long long)stat_dups, this->encoder_restarts);
            stats_start = now;
            stat_composed = stat_written = stat_dups = stat_compose_us = 0;
        }

        // Sleep until the next output tick or a new offer, whichever is first.
        uint64_t next_tick = clock_start ? clock_start + written * 1000000 / fps : now + period_us;
        uint64_t wait_us = next_tick > now ? next_tick - now : 0;
        if (wait_us > 0) {
            struct timespec ts;
            clock_gettime(CLOCK_REALTIME, &ts);
            uint64_t ns = (uint64_t)ts.tv_nsec + wait_us * 1000ULL;
            ts.tv_sec += (time_t)(ns / 1000000000ULL);
            ts.tv_nsec = (long)(ns % 1000000000ULL);
            pthread_mutex_lock(&this->lock);
            if (this->box_seq == last_seq && this->running) {
                pthread_cond_timedwait(&this->cond, &this->lock, &ts);
            }
            pthread_mutex_unlock(&this->lock);
        }
    }

    encoder_close(this);
    return NULL;
}

static void* xmalloc(size_t n)
{
    void* p = calloc(1, n);
    if (p == NULL) {
        ERR("replay: out of memory (%zu bytes)", n);
    }
    return p;
}

replay_state_t* replay_start(const replay_config_t* cfg)
{
    if (cfg->width <= 0 || cfg->height <= 0 || (cfg->width % 2) || (cfg->height % 2)
        || cfg->fps <= 0 || cfg->seconds <= 0 || cfg->segment_seconds <= 0 || cfg->dir == NULL) {
        ERR("replay: invalid configuration");
        return NULL;
    }

    replay_state_t* this = xmalloc(sizeof(replay_state_t));
    if (this == NULL) {
        return NULL;
    }

    this->cfg = *cfg;
    this->cfg.audio_aac = has_audio(cfg) && cfg->audio_aac && replay_aac_available();
    snprintf(this->dir, sizeof(this->dir), "%s", cfg->dir);
    snprintf(this->encoder_opts, sizeof(this->encoder_opts), "%s", cfg->encoder_opts ? cfg->encoder_opts : "");
    this->cfg.dir = this->dir;
    this->cfg.encoder_opts = this->encoder_opts;
    this->cfg.pipeline = NULL;

    replay_config_t build = this->cfg;
    build.pipeline = cfg->pipeline;
    if (replay_build_pipeline(&build, this->pipeline, sizeof(this->pipeline)) != 0) {
        ERR("replay: pipeline too long");
        free(this);
        return NULL;
    }

    this->width = cfg->width;
    this->height = cfg->height;
    this->y_size = (size_t)cfg->width * cfg->height;
    this->nv12_size = this->y_size * 3 / 2;
    this->argb_size = this->y_size * 4;

    this->fill_video = xmalloc(this->nv12_size);
    this->fill_ui = xmalloc(this->argb_size);
    this->box_video = xmalloc(this->nv12_size);
    this->work_video = xmalloc(this->nv12_size);
    this->box_ui = xmalloc(this->argb_size);
    this->work_ui = xmalloc(this->argb_size);
    this->ui_nv12 = xmalloc(this->nv12_size);
    this->ui_alpha = xmalloc(this->y_size);
    this->out = xmalloc(this->nv12_size);
    if (!this->fill_video || !this->fill_ui || !this->box_video || !this->work_video || !this->box_ui || !this->work_ui
        || !this->ui_nv12 || !this->ui_alpha || !this->out) {
        replay_stop(this);
        return NULL;
    }

    mkdir(this->dir, 0755);

    // A dead encoder must surface as EPIPE on write, not kill the service.
    signal(SIGPIPE, SIG_IGN);

    pthread_mutex_init(&this->lock, NULL);
    pthread_cond_init(&this->cond, NULL);
    this->encoder_fd = -1;
    this->encoder_pid = -1;
    this->encoder_exit = -1;
    if (has_audio(cfg)) {
        this->audio = replay_audio_start(cfg->audio_device, cfg->audio_delay_ms, this->cfg.audio_aac, this->dir);
        if (this->audio == NULL) {
            replay_stop(this);
            return NULL;
        }
    }
    this->running = true;

    INFO("replay: %dx%d@%d, %d bps, %d s in %s",
        cfg->width, cfg->height, cfg->fps, cfg->bitrate, cfg->seconds, this->dir);
    DBG("replay: pipeline: %s", this->pipeline);

    if (pthread_create(&this->thread, NULL, replay_run, this) != 0) {
        ERR("replay: thread start failed");
        this->running = false;
        replay_stop(this);
        return NULL;
    }

    return this;
}

void replay_get_status(replay_state_t* this, replay_status_t* status)
{
    status->encoding = __atomic_load_n(&this->encoding, __ATOMIC_RELAXED);
    __atomic_load(&this->encoded_fps, &status->fps, __ATOMIC_RELAXED);
    status->restarts = __atomic_load_n(&this->encoder_restarts, __ATOMIC_RELAXED);
    status->last_exit = __atomic_load_n(&this->encoder_exit, __ATOMIC_RELAXED);
    status->sound = this->audio == NULL ? NULL : this->cfg.audio_aac ? "aac" : "ac3";
    status->sound_lost = this->audio != NULL && replay_audio_lost(this->audio);
    status->sound_heard = this->audio != NULL && replay_audio_heard(this->audio);
    status->sound_device[0] = '\0';
    if (this->audio != NULL) {
        replay_audio_device(this->audio, status->sound_device, sizeof(status->sound_device));
    }
}

void replay_stop(replay_state_t* this)
{
    if (this == NULL) {
        return;
    }
    if (this->running) {
        pthread_mutex_lock(&this->lock);
        __atomic_store_n(&this->running, false, __ATOMIC_RELAXED);
        pthread_cond_signal(&this->cond);
        pthread_mutex_unlock(&this->lock);
        pthread_join(this->thread, NULL);
        pthread_mutex_destroy(&this->lock);
        pthread_cond_destroy(&this->cond);
    }
    replay_audio_stop(this->audio);
    free(this->fill_video);
    free(this->fill_ui);
    free(this->argb_scratch);
    free(this->box_video);
    free(this->work_video);
    free(this->box_ui);
    free(this->work_ui);
    free(this->ui_nv12);
    free(this->ui_alpha);
    free(this->out);
    free(this);
}
