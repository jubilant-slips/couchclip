// Host stand-in for audio.c (no ALSA or libavcodec on the build host).
// By default audio is unavailable and replay runs video-only. Setting
// audio_stub_rate makes a fake device whose sample clock advances at that
// many samples per second of wall time, to exercise audio-clock pacing.
#include "audio.h"
#include "utils.h"
#include <stdlib.h>

int audio_stub_rate = 0;

struct _audio_state {
    uint64_t epoch_us;
    int fd;
};

audio_state_t* audio_start(const audio_config_t* config)
{
    (void)config;
    if (audio_stub_rate <= 0) {
        return NULL;
    }
    audio_state_t* a = calloc(1, sizeof(*a));
    a->fd = -1;
    a->epoch_us = getticks_us();
    return a;
}
void audio_stop(audio_state_t* audio) { free(audio); }
void audio_set_output(audio_state_t* audio, int fd)
{
    audio->fd = fd;
    audio->epoch_us = getticks_us();
}
uint64_t audio_samples(audio_state_t* audio)
{
    return (getticks_us() - audio->epoch_us) * (uint64_t)audio_stub_rate / 1000000ULL;
}
bool audio_output_failed(audio_state_t* audio) { (void)audio; return false; }
