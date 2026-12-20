#define _GNU_SOURCE
#include "replay_audio.h"
#include "log.h"
#include "replay_aac.h"
#include "sound_device.h"
#include "utils.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef F_SETPIPE_SZ
#define F_SETPIPE_SZ 1031 // missing from the TV toolchain's headers
#endif

#define RATE REPLAY_AUDIO_RATE
#define FRAME_BYTES (REPLAY_AUDIO_CHANNELS * 2)
#define CHUNK_FRAMES (RATE / 100) // 10 ms

#define MS(x) ((int64_t)(x) * RATE / 1000)
#define MAX_ERROR MS(100) // beyond this, jump back into place
#define MAX_DRIFT MS(5) // beyond this, nudge by one sample per chunk
#define MAX_GAP MS(200) // no sound for this long: fill with silence

#define RECORDER_RETRY_US 5000000
#define AAC_BITRATE 160000

// Finding the device ("auto").
#ifndef PCM_LIST
#define PCM_LIST "/proc/asound/pcm"
#endif
#define SPEED_US 2500000 // how long to count for its speed
#ifndef QUIET_US
#define QUIET_US 30000000 // nothing but silence for this long: try the next
#endif
#define QUIET_MAX_US 600000000 // the wait doubles up to this while nothing plays
#define QUIET_LEVEL 16 // of 32768

struct _replay_audio {
    char device[64];
    char log_path[512];
    bool automatic; // find the device
    int64_t delay_frames;
    bool use_aac;

    bool running;
    pthread_t thread;

    // Guards the fields below, which the replay thread changes.
    pthread_mutex_t lock;
    int out_fd;
    unsigned run; // goes up with every attach
    uint64_t epoch_us; // 0 = not known yet

    // Owned by the audio thread.
    pid_t recorder_pid;
    int in_fd;
    uint64_t recorder_next_try;
    bool recorder_failed;
    bool heard; // more than silence since the device was opened
    int found; // the device in use when finding it, or -1; the status reads it
    int choices[SOUND_DEVICES_MAX];
    int choice, choice_count;
    bool proven; // it runs at the right speed
    int wrong_speed; // checks in a row that failed
    uint64_t speed_since, quiet_since, quiet_wait;
    int64_t speed_frames; // what came since speed_since
    int speed_waiting; // what waited in the pipe then
    int named; // the last device that the log named
    replay_aac_t* aac; // a new one for every run
    int16_t aac_pcm[REPLAY_AAC_FRAMES * REPLAY_AUDIO_CHANNELS]; // not yet encoded
    size_t aac_held; // bytes of it
    uint8_t aac_out[REPLAY_AAC_MAX_BYTES];
};

static void recorder_open(replay_audio_t* this)
{
    int fds[2];
    if (pipe2(fds, O_CLOEXEC) != 0) {
        ERR("replay audio: pipe failed: %s", strerror(errno));
        return;
    }
    // Room for about 5 s, so that a slow encoder start loses no sound.
    fcntl(fds[1], F_SETPIPE_SZ, 1 << 20);
    keep_old_log(this->log_path);

    pid_t pid = fork();
    if (pid < 0) {
        ERR("replay audio: fork failed: %s", strerror(errno));
        close(fds[0]);
        close(fds[1]);
        return;
    }
    if (pid == 0) {
        dup2(fds[1], STDOUT_FILENO);
        int log_fd = open(this->log_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (log_fd >= 0) {
            dup2(log_fd, STDERR_FILENO);
        }
        for (int fd = 3; fd < 1024; fd++) {
            close(fd);
        }
        signal(SIGPIPE, SIG_DFL);
        execlp("arecord", "arecord", "-q", "-D", this->device, "-t", "raw", "-f", "S16_LE",
            "-r", "48000", "-c", "2", "--period-time=10000", "--buffer-time=500000", (char*)NULL);
        _exit(127);
    }

    close(fds[1]);
    this->in_fd = fds[0];
    this->recorder_pid = pid;
}

static void recorder_close(replay_audio_t* this)
{
    if (this->in_fd >= 0) {
        close(this->in_fd);
        this->in_fd = -1;
    }
    if (this->recorder_pid > 0) {
        kill(this->recorder_pid, SIGTERM);
        for (int i = 0; i < 20; i++) {
            if (waitpid(this->recorder_pid, NULL, WNOHANG) == this->recorder_pid) {
                this->recorder_pid = -1;
                return;
            }
            usleep(50000);
        }
        kill(this->recorder_pid, SIGKILL);
        waitpid(this->recorder_pid, NULL, 0);
        this->recorder_pid = -1;
    }
}

// Sets the device to open next. Returns false when this TV lists none that is known.
static bool choose_device(replay_audio_t* this)
{
    if (this->choice >= this->choice_count) {
        this->choice = 0;
        this->choice_count = sound_devices_find(PCM_LIST, this->choices);
    }
    if (this->choice_count == 0) {
        if (!this->recorder_failed) {
            WARN("replay audio: no device that is known to carry the TV's sound; recording silence");
            __atomic_store_n(&this->recorder_failed, true, __ATOMIC_RELAXED);
        }
        return false;
    }
    // plughw converts where the device has another format.
    snprintf(this->device, sizeof(this->device), "plughw:0,%d", this->choices[this->choice]);
    return true;
}

// Goes on to the next device: at once, or after a pause when none of them worked.
static void next_device(replay_audio_t* this, bool failed)
{
    recorder_close(this);
    __atomic_store_n(&this->found, -1, __ATOMIC_RELAXED);
    if (failed) {
        __atomic_store_n(&this->recorder_failed, true, __ATOMIC_RELAXED);
    }
    this->choice++;
    const bool pause = failed && this->choice >= this->choice_count;
    this->recorder_next_try = getticks_us() + (pause ? RECORDER_RETRY_US : 0);
}

static void device_opened(replay_audio_t* this)
{
    const uint64_t now = getticks_us();
    __atomic_store_n(&this->heard, false, __ATOMIC_RELAXED);
    this->proven = !this->automatic;
    this->wrong_speed = 0;
    this->speed_since = now;
    this->speed_frames = 0;
    this->speed_waiting = 0;
    this->quiet_since = now;
}

// Some devices run at twice the speed, or give a trickle, while the TV does not use
// them itself. Returns false when this one has to go.
static bool speed_fits(replay_audio_t* this, uint64_t now)
{
    const uint64_t elapsed = now - this->speed_since;
    if (elapsed < SPEED_US) {
        return true;
    }
    int waiting = 0;
    ioctl(this->in_fd, FIONREAD, &waiting);
    const int64_t frames = this->speed_frames + (waiting - this->speed_waiting) / FRAME_BYTES;
    const double speed = (double)frames * 1e6 / (double)elapsed / RATE;
    this->speed_since = now;
    this->speed_frames = 0;
    this->speed_waiting = waiting;

    if (speed > 0.5 && speed < 1.5) {
        this->wrong_speed = 0;
        if (!this->proven) {
            this->proven = true;
            __atomic_store_n(&this->found, this->choices[this->choice], __ATOMIC_RELAXED);
            __atomic_store_n(&this->recorder_failed, false, __ATOMIC_RELAXED);
        }
        return true;
    }
    // Once it has worked, one bad moment of a busy TV does not count.
    if (this->proven && ++this->wrong_speed < 2) {
        return true;
    }
    if (!this->recorder_failed) {
        WARN("replay audio: %s runs at %.2f times the right speed; trying another", this->device, speed);
    }
    return false;
}

static bool is_silent(const uint8_t* buf, int frames)
{
    for (int i = 0; i < frames * REPLAY_AUDIO_CHANNELS; i++) {
        int16_t v;
        memcpy(&v, buf + i * 2, 2);
        if (v > QUIET_LEVEL || v < -QUIET_LEVEL) {
            return false;
        }
    }
    return true;
}

// Looks at what the device gave. Returns false when another one has to be tried.
static bool check_device(replay_audio_t* this, const uint8_t* buf, int frames)
{
    const uint64_t now = getticks_us();
    this->speed_frames += frames;
    if (!this->heard && !is_silent(buf, frames)) {
        __atomic_store_n(&this->heard, true, __ATOMIC_RELAXED);
        this->quiet_wait = QUIET_US;
        if (this->automatic && this->named != this->choices[this->choice]) {
            this->named = this->choices[this->choice];
            INFO("replay audio: there is sound on %s", this->device);
        }
    }
    if (!this->automatic) {
        return true;
    }
    if (!speed_fits(this, now)) {
        next_device(this, true);
        return false;
    }
    // Silent all along: nothing plays, or this is the wrong one.
    if (!this->heard && this->choice_count > 1 && now - this->quiet_since > this->quiet_wait) {
        this->quiet_wait = this->quiet_wait * 2 < QUIET_MAX_US ? this->quiet_wait * 2 : QUIET_MAX_US;
        next_device(this, false);
        return false;
    }
    return true;
}

// Writes whole buffers to the encoder of the given run. Holds the lock only for
// non-blocking writes, so detaching never waits on a stuck encoder. Returns
// false if that encoder is gone.
static bool write_out(replay_audio_t* this, unsigned run, const uint8_t* buf, size_t len)
{
    while (len > 0 && this->running) {
        pthread_mutex_lock(&this->lock);
        if (this->out_fd < 0 || this->run != run) {
            pthread_mutex_unlock(&this->lock);
            return false;
        }
        ssize_t n = write(this->out_fd, buf, len);
        const int error = errno;
        if (n < 0 && error != EAGAIN && error != EINTR) {
            // The replay thread notices the dead encoder and restarts it.
            close(this->out_fd);
            this->out_fd = -1;
        }
        pthread_mutex_unlock(&this->lock);

        if (n > 0) {
            buf += n;
            len -= (size_t)n;
        } else if (n < 0 && error == EAGAIN) {
            usleep(5000);
        }
    }
    return len == 0;
}

// Sends sound to the encoder of the given run, encoded first when using AAC.
// Sample N of the run stays sample N either way. Returns false if that encoder is
// gone.
static bool send_sound(replay_audio_t* this, unsigned run, const uint8_t* buf, size_t len)
{
    if (!this->use_aac) {
        return write_out(this, run, buf, len);
    }
    while (len > 0) {
        size_t n = sizeof(this->aac_pcm) - this->aac_held;
        n = len < n ? len : n;
        memcpy((uint8_t*)this->aac_pcm + this->aac_held, buf, n);
        this->aac_held += n;
        buf += n;
        len -= n;
        if (this->aac_held < sizeof(this->aac_pcm)) {
            break;
        }
        this->aac_held = 0;
        const int size = this->aac != NULL ? replay_aac_encode(this->aac, this->aac_pcm, this->aac_out) : -1;
        if (size < 0) {
            // End the sound rather than leave the encoder waiting for it.
            ERR("replay audio: AAC encoding failed; no sound until the encoder restarts");
            replay_audio_detach(this);
            return false;
        }
        if (!write_out(this, run, this->aac_out, (size_t)size)) {
            return false;
        }
    }
    return true;
}

static bool write_silence(replay_audio_t* this, unsigned run, int64_t frames)
{
    static const uint8_t zeros[CHUNK_FRAMES * FRAME_BYTES];
    while (frames > 0) {
        const int64_t n = frames < CHUNK_FRAMES ? frames : CHUNK_FRAMES;
        if (!send_sound(this, run, zeros, (size_t)n * FRAME_BYTES)) {
            return false;
        }
        frames -= n;
    }
    return true;
}

// Reads what is there, up to one chunk of whole frames. Returns the number of
// frames, or -1 when the recorder has ended. `held` carries a partial frame.
static int read_chunk(int fd, uint8_t* buf, size_t* held)
{
    ssize_t n = read(fd, buf + *held, CHUNK_FRAMES * FRAME_BYTES - *held);
    if (n < 0 && errno == EINTR) {
        return 0;
    }
    if (n <= 0) {
        return -1;
    }
    const size_t total = *held + (size_t)n;
    *held = total % FRAME_BYTES;
    return (int)(total / FRAME_BYTES);
}

static void* audio_run(void* data)
{
    replay_audio_t* this = data;
    uint8_t buf[CHUNK_FRAMES * FRAME_BYTES];
    size_t held = 0;

    unsigned run = 0;
    int64_t written = 0; // frames sent to this run's encoder
    double drift = 0; // smoothed position error, in frames
    bool realign = true; // put the next sound exactly where it belongs

    // Like the replay thread: the pipes hold seconds of sound, the lights do not wait.
    setpriority(PRIO_PROCESS, (id_t)syscall(SYS_gettid), 5);

    while (this->running) {
        if (this->in_fd < 0 && getticks_us() >= this->recorder_next_try) {
            if (!this->automatic || choose_device(this)) {
                recorder_open(this);
                device_opened(this);
            }
            held = 0;
            realign = true;
            this->recorder_next_try = getticks_us() + RECORDER_RETRY_US;
        }

        int frames = 0;
        struct pollfd p = { .fd = this->in_fd, .events = POLLIN };
        if (this->in_fd < 0) {
            usleep(20000);
        } else if (poll(&p, 1, 20) > 0) {
            frames = read_chunk(this->in_fd, buf, &held);
            if (frames < 0) {
                if (!this->recorder_failed) {
                    WARN("replay audio: no sound from %s (see %s); recording silence and retrying",
                        this->device, this->log_path);
                    __atomic_store_n(&this->recorder_failed, true, __ATOMIC_RELAXED);
                }
                if (this->automatic) {
                    next_device(this, true);
                } else {
                    recorder_close(this);
                }
                frames = 0;
            } else if (frames > 0 && this->recorder_failed && !this->automatic) {
                INFO("replay audio: sound from %s is back", this->device);
                __atomic_store_n(&this->recorder_failed, false, __ATOMIC_RELAXED);
            }
        }

        const size_t got = (size_t)frames * FRAME_BYTES;
        if (this->in_fd >= 0 && !check_device(this, buf, frames)) {
            held = 0;
            frames = 0;
        } else if (!this->proven) {
            frames = 0; // it may be at the wrong speed
            realign = true;
        }

        pthread_mutex_lock(&this->lock);
        const bool ready = this->out_fd >= 0 && this->epoch_us != 0;
        const uint64_t epoch = this->epoch_us;
        const bool new_run = this->run != run;
        run = this->run;
        pthread_mutex_unlock(&this->lock);
        if (new_run) {
            written = 0;
            realign = true;
            if (this->use_aac) {
                replay_aac_close(this->aac);
                this->aac = replay_aac_open(AAC_BITRATE);
                this->aac_held = 0;
            }
        }

        uint8_t* sound = buf;
        if (ready) {
            // Where the stream should be by now, and how far off this chunk is
            // once what still waits in the pipe is counted.
            int waiting = 0;
            if (this->in_fd >= 0) {
                ioctl(this->in_fd, FIONREAD, &waiting);
            }
            const int64_t now = (int64_t)(getticks_us() - epoch) * RATE / 1000000 + this->delay_frames;
            int64_t error = written + frames + waiting / FRAME_BYTES - now;

            bool ok = true;
            if (frames == 0) {
                if (error < -MAX_GAP) {
                    ok = write_silence(this, run, -error - MAX_ERROR);
                    written += -error - MAX_ERROR;
                    realign = true;
                }
            } else {
                if (realign || error > MAX_ERROR || error < -MAX_ERROR) {
                    if (error < 0) {
                        ok = write_silence(this, run, -error);
                        written += -error;
                        error = 0;
                    } else {
                        const int drop = error < frames ? (int)error : frames;
                        sound += drop * FRAME_BYTES;
                        frames -= drop;
                        error -= drop;
                    }
                    realign = error != 0;
                    drift = 0;
                } else {
                    drift += ((double)error - drift) / 64;
                }
                if (drift > MAX_DRIFT && frames > 1) {
                    frames--;
                }
                ok = ok && send_sound(this, run, sound, (size_t)frames * FRAME_BYTES);
                written += frames;
                if (drift < -MAX_DRIFT && frames > 0) {
                    ok = ok && send_sound(this, run, sound + (frames - 1) * FRAME_BYTES, FRAME_BYTES);
                    written++;
                }
            }
            if (!ok) {
                realign = true;
            }
        }

        // Keep a partial frame for the next read.
        if (held > 0) {
            memmove(buf, buf + got, held);
        }
    }

    recorder_close(this);
    replay_aac_close(this->aac);
    return NULL;
}

replay_audio_t* replay_audio_start(const char* device, int delay_ms, bool aac, const char* log_dir)
{
    replay_audio_t* this = calloc(1, sizeof(replay_audio_t));
    if (this == NULL) {
        return NULL;
    }
    snprintf(this->device, sizeof(this->device), "%s", device);
    this->automatic = strcmp(device, "auto") == 0;
    this->found = this->named = -1;
    this->quiet_wait = QUIET_US;
    snprintf(this->log_path, sizeof(this->log_path), "%s/arecord.log", log_dir);
    this->delay_frames = MS(delay_ms);
    this->use_aac = aac;
    this->out_fd = -1;
    this->in_fd = -1;
    this->recorder_pid = -1;
    this->running = true;
    pthread_mutex_init(&this->lock, NULL);

    if (pthread_create(&this->thread, NULL, audio_run, this) != 0) {
        ERR("replay audio: thread start failed");
        pthread_mutex_destroy(&this->lock);
        free(this);
        return NULL;
    }
    INFO("replay audio: recording %s as %s, delay %d ms", this->device, aac ? "AAC" : "AC-3", delay_ms);
    return this;
}

bool replay_audio_lost(replay_audio_t* this)
{
    return __atomic_load_n(&this->recorder_failed, __ATOMIC_RELAXED);
}

bool replay_audio_heard(replay_audio_t* this)
{
    return __atomic_load_n(&this->heard, __ATOMIC_RELAXED);
}

void replay_audio_device(replay_audio_t* this, char* out, size_t out_size)
{
    const int found = __atomic_load_n(&this->found, __ATOMIC_RELAXED);
    if (!this->automatic) {
        snprintf(out, out_size, "%s", this->device);
    } else if (found >= 0) {
        snprintf(out, out_size, "plughw:0,%d", found);
    } else {
        out[0] = '\0';
    }
}

void replay_audio_stop(replay_audio_t* this)
{
    if (this == NULL) {
        return;
    }
    this->running = false;
    pthread_join(this->thread, NULL);
    replay_audio_detach(this);
    pthread_mutex_destroy(&this->lock);
    free(this);
}

void replay_audio_attach(replay_audio_t* this, int fd)
{
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
    pthread_mutex_lock(&this->lock);
    this->out_fd = fd;
    this->epoch_us = 0;
    this->run++;
    pthread_mutex_unlock(&this->lock);
}

void replay_audio_detach(replay_audio_t* this)
{
    pthread_mutex_lock(&this->lock);
    if (this->out_fd >= 0) {
        close(this->out_fd);
        this->out_fd = -1;
    }
    pthread_mutex_unlock(&this->lock);
}

void replay_audio_set_epoch(replay_audio_t* this, uint64_t epoch_us)
{
    pthread_mutex_lock(&this->lock);
    this->epoch_us = epoch_us;
    pthread_mutex_unlock(&this->lock);
}
