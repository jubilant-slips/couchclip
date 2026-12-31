#define _GNU_SOURCE
#include "replay_aac.h"
#include "log.h"
#include "replay_audio.h"

#include <dlfcn.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#include <libavcodec/avcodec.h>
#include <libavutil/channel_layout.h>
#include <libavutil/frame.h>

#define STR2(x) #x
#define STR(x) STR2(x)
#define CODEC_LIB "libavcodec.so." STR(LIBAVCODEC_VERSION_MAJOR)
#define UTIL_LIB "libavutil.so." STR(LIBAVUTIL_VERSION_MAJOR)
#define ADTS_HEADER 7

static struct {
    bool loaded;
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
    int (*opt_set)(void*, const char*, const char*, int);
} av;
static pthread_once_t av_once = PTHREAD_ONCE_INIT;

struct _replay_aac {
    AVCodecContext* ctx;
    AVFrame* frame;
    AVPacket* packet;
    int64_t pts;
};

static void load_av(void)
{
    // Stay loaded: cheap, and unloading codec libraries is not always safe.
    void* util = dlopen(UTIL_LIB, RTLD_NOW | RTLD_LOCAL);
    void* codec = util ? dlopen(CODEC_LIB, RTLD_NOW | RTLD_LOCAL) : NULL;
    if (codec == NULL) {
        WARN("replay audio: no AAC: %s", dlerror());
        return;
    }
#define SYM(lib, field, name)                                  \
    if ((*(void**)(&av.field) = dlsym(lib, name)) == NULL) {   \
        WARN("replay audio: no AAC: %s is missing", name);     \
        return;                                                \
    }
    SYM(codec, find_encoder, "avcodec_find_encoder");
    SYM(codec, alloc_context3, "avcodec_alloc_context3");
    SYM(codec, open2, "avcodec_open2");
    SYM(codec, send_frame, "avcodec_send_frame");
    SYM(codec, receive_packet, "avcodec_receive_packet");
    SYM(codec, free_context, "avcodec_free_context");
    SYM(codec, packet_alloc, "av_packet_alloc");
    SYM(codec, packet_free, "av_packet_free");
    SYM(codec, packet_unref, "av_packet_unref");
    SYM(util, frame_alloc, "av_frame_alloc");
    SYM(util, frame_free, "av_frame_free");
    SYM(util, frame_get_buffer, "av_frame_get_buffer");
    SYM(util, frame_make_writable, "av_frame_make_writable");
    SYM(util, opt_set, "av_opt_set");
#undef SYM
    av.loaded = true;
}

replay_aac_t* replay_aac_open(int bitrate)
{
    pthread_once(&av_once, load_av);
    if (!av.loaded) {
        return NULL;
    }
    const AVCodec* codec = av.find_encoder(AV_CODEC_ID_AAC);
    replay_aac_t* this = calloc(1, sizeof(replay_aac_t));
    if (codec == NULL || this == NULL) {
        WARN("replay audio: no AAC encoder in %s", CODEC_LIB);
        free(this);
        return NULL;
    }
    this->ctx = av.alloc_context3(codec);
    this->frame = av.frame_alloc();
    this->packet = av.packet_alloc();
    if (this->ctx == NULL || this->frame == NULL || this->packet == NULL) {
        replay_aac_close(this);
        return NULL;
    }

    this->ctx->sample_fmt = AV_SAMPLE_FMT_FLTP;
    this->ctx->sample_rate = REPLAY_AUDIO_RATE;
    this->ctx->bit_rate = bitrate;
    this->ctx->time_base = (AVRational) { 1, REPLAY_AUDIO_RATE };
    this->frame->nb_samples = REPLAY_AAC_FRAMES;
    this->frame->format = AV_SAMPLE_FMT_FLTP;
    this->frame->sample_rate = REPLAY_AUDIO_RATE;
#if LIBAVCODEC_VERSION_MAJOR >= 60
    this->ctx->ch_layout = (AVChannelLayout)AV_CHANNEL_LAYOUT_STEREO;
    this->frame->ch_layout = (AVChannelLayout)AV_CHANNEL_LAYOUT_STEREO;
#else
    this->ctx->channels = REPLAY_AUDIO_CHANNELS;
    this->ctx->channel_layout = AV_CH_LAYOUT_STEREO;
    this->frame->channels = REPLAY_AUDIO_CHANNELS;
    this->frame->channel_layout = AV_CH_LAYOUT_STEREO;
#endif
    // The default, twoloop, takes about 1.6 times the CPU, and is meant for low bitrates.
    // Without this option, the default still works.
    av.opt_set(this->ctx->priv_data, "aac_coder", "fast", 0);
    if (av.open2(this->ctx, codec, NULL) < 0 || this->ctx->frame_size != REPLAY_AAC_FRAMES
        || av.frame_get_buffer(this->frame, 0) < 0) {
        WARN("replay audio: the AAC encoder did not open");
        replay_aac_close(this);
        return NULL;
    }
    return this;
}

void replay_aac_close(replay_aac_t* this)
{
    if (this == NULL) {
        return;
    }
    av.packet_free(&this->packet);
    av.frame_free(&this->frame);
    av.free_context(&this->ctx);
    free(this);
}

bool replay_aac_available(void)
{
    replay_aac_t* aac = replay_aac_open(128000);
    replay_aac_close(aac);
    return aac != NULL;
}

static void adts_header(uint8_t* h, int payload)
{
    const int len = payload + ADTS_HEADER;
    const int profile = 1; // AAC LC
    const int rate_index = 3; // 48 kHz
    h[0] = 0xff;
    h[1] = 0xf1;
    h[2] = (uint8_t)(profile << 6 | rate_index << 2 | REPLAY_AUDIO_CHANNELS >> 2);
    h[3] = (uint8_t)((REPLAY_AUDIO_CHANNELS & 3) << 6 | len >> 11);
    h[4] = (uint8_t)(len >> 3);
    h[5] = (uint8_t)((len & 7) << 5 | 0x1f);
    h[6] = 0xfc;
}

int replay_aac_encode(replay_aac_t* this, const int16_t* pcm, uint8_t* out)
{
    if (av.frame_make_writable(this->frame) < 0) {
        return -1;
    }
    float* left = (float*)this->frame->data[0];
    float* right = (float*)this->frame->data[1];
    for (int i = 0; i < REPLAY_AAC_FRAMES; i++) {
        left[i] = pcm[2 * i] / 32768.0f;
        right[i] = pcm[2 * i + 1] / 32768.0f;
    }
    this->frame->pts = this->pts;
    this->pts += REPLAY_AAC_FRAMES;
    if (av.send_frame(this->ctx, this->frame) < 0) {
        return -1;
    }

    // One frame in gives at most one out.
    const int got = av.receive_packet(this->ctx, this->packet);
    if (got == AVERROR(EAGAIN)) {
        return 0;
    }
    if (got < 0) {
        return -1;
    }
    int size = 0;
    if (this->packet->pts >= 0) { // negative: the lead-in
        size = this->packet->size + ADTS_HEADER;
        if (size <= REPLAY_AAC_MAX_BYTES) {
            adts_header(out, this->packet->size);
            memcpy(out + ADTS_HEADER, this->packet->data, (size_t)this->packet->size);
        } else {
            size = -1;
        }
    }
    av.packet_unref(this->packet);
    return size;
}
