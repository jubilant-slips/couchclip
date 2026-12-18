#define _GNU_SOURCE
#include "audio.h"
#include "log.h"
#include "utils.h"

#include <alsa/asoundlib.h>
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/uio.h>
#include <unistd.h>

#include <libavcodec/avcodec.h>
#include <libavutil/channel_layout.h>
#include <libavutil/frame.h>

#define AUDIO_READ_FRAMES 1024
#define AUDIO_WAIT_MS 100

// libavcodec/libavutil are dlopen'd from the TV so we ship no FFmpeg code.
typedef struct _av_api {
    void* codec_lib;
    void* util_lib;
    const AVCodec* (*find_encoder)(enum AVCodecID);
    AVCodecContext* (*alloc_context3)(const AVCodec*);
    int (*open2)(AVCodecContext*, const AVCodec*, AVDictionary**);
    int (*send_frame)(AVCodecContext*, const AVFrame*);
    int (*receive_packet)(AVCodecContext*, AVPacket*);
    void (*free_context)(AVCodecContext**);
    AVPacket* (*packet_alloc)(void);
    void (*packet_free)(AVPacket**);
    void (*packet_unref)(AVPacket*);
    AVFrame* (*frame_alloc)(void);
    void (*frame_free)(AVFrame**);
    int (*frame_get_buffer)(AVFrame*, int);
    int (*frame_make_writable)(AVFrame*);
} av_api_t;

struct _audio_state {
    audio_config_t cfg;
    char device[64];
    snd_pcm_t* pcm;

    av_api_t av;
    AVCodecContext* ctx;
    AVFrame* frame;
    AVPacket* pkt;
    int frame_size;

    pthread_mutex_t lock;
    int out_fd;
    uint64_t samples;
    bool out_failed;

    bool running;
    pthread_t thread;
};

static int load_av(av_api_t* av)
{
    av->codec_lib = dlopen("libavcodec.so.59", RTLD_NOW | RTLD_LOCAL);
    av->util_lib = dlopen("libavutil.so.57", RTLD_NOW | RTLD_LOCAL);
    if (!av->codec_lib || !av->util_lib) {
        WARN("audio: libavcodec.so.59 / libavutil.so.57 not found: %s", dlerror());
        return -1;
    }
#define SYM(lib, field, name)                                  \
    if (!(*(void**)(&av->field) = dlsym(av->lib, name))) {      \
        WARN("audio: missing symbol %s", name);                \
        return -1;                                             \
    }
    SYM(codec_lib, find_encoder, "avcodec_find_encoder");
    SYM(codec_lib, alloc_context3, "avcodec_alloc_context3");
    SYM(codec_lib, open2, "avcodec_open2");
    SYM(codec_lib, send_frame, "avcodec_send_frame");
    SYM(codec_lib, receive_packet, "avcodec_receive_packet");
    SYM(codec_lib, free_context, "avcodec_free_context");
    SYM(codec_lib, packet_alloc, "av_packet_alloc");
    SYM(codec_lib, packet_free, "av_packet_free");
    SYM(codec_lib, packet_unref, "av_packet_unref");
    SYM(util_lib, frame_alloc, "av_frame_alloc");
    SYM(util_lib, frame_free, "av_frame_free");
    SYM(util_lib, frame_get_buffer, "av_frame_get_buffer");
    SYM(util_lib, frame_make_writable, "av_frame_make_writable");
#undef SYM
    return 0;
}

static int open_encoder(audio_state_t* this)
{
    const AVCodec* codec = this->av.find_encoder(AV_CODEC_ID_AAC);
    if (!codec) {
        WARN("audio: no AAC encoder in libavcodec");
        return -1;
    }
    this->ctx = this->av.alloc_context3(codec);
    if (!this->ctx) {
        return -1;
    }
    this->ctx->sample_fmt = AV_SAMPLE_FMT_FLTP;
    this->ctx->sample_rate = AUDIO_RATE;
    this->ctx->channels = AUDIO_CHANNELS;
    this->ctx->channel_layout = AV_CH_LAYOUT_STEREO;
    this->ctx->bit_rate = this->cfg.bitrate;
    this->ctx->time_base = (AVRational) { 1, AUDIO_RATE };
    if (this->av.open2(this->ctx, codec, NULL) < 0) {
        WARN("audio: could not open AAC encoder");
        return -1;
    }
    this->frame_size = this->ctx->frame_size > 0 ? this->ctx->frame_size : 1024;

    this->frame = this->av.frame_alloc();
    this->pkt = this->av.packet_alloc();
    if (!this->frame || !this->pkt) {
        return -1;
    }
    this->frame->nb_samples = this->frame_size;
    this->frame->format = AV_SAMPLE_FMT_FLTP;
    this->frame->channels = AUDIO_CHANNELS;
    this->frame->channel_layout = AV_CH_LAYOUT_STEREO;
    this->frame->sample_rate = AUDIO_RATE;
    if (this->av.frame_get_buffer(this->frame, 0) < 0) {
        return -1;
    }
    return 0;
}

static int open_device(audio_state_t* this, const char* name)
{
    int err;
    if ((err = snd_pcm_open(&this->pcm, name, SND_PCM_STREAM_CAPTURE, 0)) < 0) {
        WARN("audio: cannot open %s: %s", name, snd_strerror(err));
        this->pcm = NULL;
        return -1;
    }
    if ((err = snd_pcm_set_params(this->pcm, SND_PCM_FORMAT_S16_LE, SND_PCM_ACCESS_RW_INTERLEAVED,
             AUDIO_CHANNELS, AUDIO_RATE, 0, 100000)) < 0) {
        WARN("audio: cannot configure %s: %s", name, snd_strerror(err));
        snd_pcm_close(this->pcm);
        this->pcm = NULL;
        return -1;
    }
    // snd_pcm_wait() does not start a capture stream; without this the PCM
    // stays PREPARED and delivers nothing (seen on a B4, hw:0,10).
    if ((err = snd_pcm_start(this->pcm)) < 0) {
        WARN("audio: cannot start %s: %s", name, snd_strerror(err));
        snd_pcm_close(this->pcm);
        this->pcm = NULL;
        return -1;
    }
    snprintf(this->device, sizeof(this->device), "%s", name);
    return 0;
}

static void adts_header(uint8_t* h, int payload)
{
    const int len = payload + 7;
    const int profile = 1; // AAC LC
    const int freq_index = 3; // 48000 Hz
    const int chan = AUDIO_CHANNELS;
    h[0] = 0xFF;
    h[1] = 0xF1;
    h[2] = (uint8_t)((profile << 6) | (freq_index << 2) | (chan >> 2));
    h[3] = (uint8_t)(((chan & 3) << 6) | ((len >> 11) & 3));
    h[4] = (uint8_t)((len >> 3) & 0xFF);
    h[5] = (uint8_t)(((len & 7) << 5) | 0x1F);
    h[6] = 0xFC;
}

static void write_out(audio_state_t* this, const uint8_t* data, int size, int samples)
{
    pthread_mutex_lock(&this->lock);
    if (this->out_fd >= 0 && !this->out_failed) {
        uint8_t hdr[7];
        adts_header(hdr, size);
        struct iovec iov[2] = { { hdr, sizeof(hdr) }, { (void*)data, (size_t)size } };
        size_t want = sizeof(hdr) + (size_t)size;
        ssize_t n = writev(this->out_fd, iov, 2);
        // A short write on a pipe of <PIPE_BUF bytes does not happen; treat
        // anything else as the encoder having gone away.
        if (n != (ssize_t)want) {
            this->out_failed = true;
        }
    }
    this->samples += (uint64_t)samples;
    pthread_mutex_unlock(&this->lock);
}

static void encode(audio_state_t* this, const AVFrame* frame)
{
    if (this->av.send_frame(this->ctx, frame) < 0) {
        return;
    }
    while (this->av.receive_packet(this->ctx, this->pkt) == 0) {
        write_out(this, this->pkt->data, this->pkt->size,
            this->pkt->duration > 0 ? (int)this->pkt->duration : this->frame_size);
        this->av.packet_unref(this->pkt);
    }
}

static void* audio_run(void* data)
{
    audio_state_t* this = (audio_state_t*)data;
    int16_t* pcm = calloc((size_t)this->frame_size * AUDIO_CHANNELS, sizeof(int16_t));
    int filled = 0;
    int64_t pts = 0;
    uint64_t last_data = getticks_us();
    uint64_t silence_debt_us = 0;

    while (this->running && pcm) {
        int ready = snd_pcm_wait(this->pcm, AUDIO_WAIT_MS);
        snd_pcm_sframes_t got = 0;
        if (ready > 0) {
            got = snd_pcm_readi(this->pcm, pcm + (size_t)filled * AUDIO_CHANNELS,
                (snd_pcm_uframes_t)(this->frame_size - filled));
        }
        if (got < 0 || ready < 0) {
            int err = got < 0 ? (int)got : ready;
            if (snd_pcm_recover(this->pcm, err, 1) < 0) {
                WARN("audio: %s failed: %s", this->device, snd_strerror(err));
                usleep(100000);
            }
            // recover() only prepares the stream; capture must be restarted.
            if (snd_pcm_state(this->pcm) != SND_PCM_STATE_RUNNING) {
                snd_pcm_start(this->pcm);
            }
            continue;
        }

        uint64_t now = getticks_us();
        if (got == 0) {
            // No data from the device: keep the replay clock moving in real
            // time with silence so video pacing never stalls.
            const uint64_t frame_us = 1000000ULL * (uint64_t)this->frame_size / AUDIO_RATE;
            silence_debt_us += now - last_data;
            last_data = now;
            if (snd_pcm_state(this->pcm) == SND_PCM_STATE_PREPARED) {
                snd_pcm_start(this->pcm);
            }
            memset(pcm, 0, (size_t)this->frame_size * AUDIO_CHANNELS * sizeof(int16_t));
            while (silence_debt_us >= frame_us && this->running) {
                silence_debt_us -= frame_us;
                if (this->av.frame_make_writable(this->frame) < 0) {
                    break;
                }
                memset(this->frame->data[0], 0, (size_t)this->frame_size * sizeof(float));
                memset(this->frame->data[1], 0, (size_t)this->frame_size * sizeof(float));
                this->frame->pts = pts;
                pts += this->frame_size;
                encode(this, this->frame);
            }
            filled = 0;
            continue;
        } else {
            last_data = now;
            silence_debt_us = 0;
            filled += (int)got;
            if (filled < this->frame_size) {
                continue;
            }
        }

        if (this->av.frame_make_writable(this->frame) < 0) {
            filled = 0;
            continue;
        }
        float* left = (float*)this->frame->data[0];
        float* right = (float*)this->frame->data[1];
        for (int i = 0; i < this->frame_size; i++) {
            left[i] = pcm[2 * i] / 32768.0f;
            right[i] = pcm[2 * i + 1] / 32768.0f;
        }
        this->frame->pts = pts;
        pts += this->frame_size;
        encode(this, this->frame);
        filled = 0;
    }

    free(pcm);
    return NULL;
}

audio_state_t* audio_start(const audio_config_t* cfg)
{
    audio_state_t* this = calloc(1, sizeof(audio_state_t));
    if (!this) {
        return NULL;
    }
    this->cfg = *cfg;
    this->out_fd = -1;
    pthread_mutex_init(&this->lock, NULL);

    if (load_av(&this->av) != 0 || open_encoder(this) != 0) {
        audio_stop(this);
        return NULL;
    }

    // Devices are separated by '|' because ALSA names contain commas ("hw:0,10").
    char list[256];
    snprintf(list, sizeof(list), "%s", cfg->devices && cfg->devices[0] ? cfg->devices : "hw:0,10|hw:0,12");
    char* names[8];
    int count = 0;
    char* save = NULL;
    for (char* tok = strtok_r(list, "|", &save); tok && count < 8; tok = strtok_r(NULL, "|", &save)) {
        names[count++] = tok;
    }
    for (int i = 0; i < count && !this->pcm; i++) {
        open_device(this, names[i]);
    }
    if (!this->pcm) {
        WARN("audio: no capture device available; replay will be video-only");
        audio_stop(this);
        return NULL;
    }

    this->running = true;
    if (pthread_create(&this->thread, NULL, audio_run, this) != 0) {
        this->running = false;
        audio_stop(this);
        return NULL;
    }
    INFO("audio: capturing %s, AAC %d bps", this->device, cfg->bitrate);
    return this;
}

void audio_stop(audio_state_t* this)
{
    if (!this) {
        return;
    }
    if (this->running) {
        this->running = false;
        pthread_join(this->thread, NULL);
    }
    if (this->pcm) {
        snd_pcm_close(this->pcm);
    }
    if (this->frame) {
        this->av.frame_free(&this->frame);
    }
    if (this->pkt) {
        this->av.packet_free(&this->pkt);
    }
    if (this->ctx) {
        this->av.free_context(&this->ctx);
    }
    pthread_mutex_destroy(&this->lock);
    free(this);
}

void audio_set_output(audio_state_t* this, int fd)
{
    pthread_mutex_lock(&this->lock);
    this->out_fd = fd;
    this->samples = 0;
    this->out_failed = false;
    pthread_mutex_unlock(&this->lock);
}

uint64_t audio_samples(audio_state_t* this)
{
    pthread_mutex_lock(&this->lock);
    uint64_t s = this->samples;
    pthread_mutex_unlock(&this->lock);
    return s;
}

bool audio_output_failed(audio_state_t* this)
{
    pthread_mutex_lock(&this->lock);
    bool f = this->out_failed;
    pthread_mutex_unlock(&this->lock);
    return f;
}
