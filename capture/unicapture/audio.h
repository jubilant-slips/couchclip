#pragma once

/*
 * tv-replay audio: captures the TV's output mix from an ALSA loopback device
 * (hw:0,10 on RTD2885P TVs), encodes AAC with the TV's own libavcodec
 * (dlopen'd, so nothing is linked or shipped) and writes ADTS frames into
 * whatever output fd the replay encoder currently provides.
 *
 * The audio sample counter is also the replay clock: video frames are paced
 * against it, so picture and sound cannot drift apart over long sessions.
 */

#include <stdbool.h>
#include <stdint.h>

#define AUDIO_RATE 48000
#define AUDIO_CHANNELS 2

typedef struct _audio_config {
    const char* devices; // ALSA devices to try, separated by '|', e.g. "hw:0,10|hw:0,12"
    int bitrate; // AAC bits per second, e.g. 128000
} audio_config_t;

typedef struct _audio_state audio_state_t;

#ifdef __cplusplus
extern "C" {
#endif
// Returns NULL if no device or encoder is usable; replay then runs video-only.
audio_state_t* audio_start(const audio_config_t* config);
void audio_stop(audio_state_t* audio);

// Point output at a new fd (or -1 to discard) and reset the sample counter.
void audio_set_output(audio_state_t* audio, int fd);

// Samples per channel written to the current output since audio_set_output().
uint64_t audio_samples(audio_state_t* audio);

// True if the last write to the output failed (encoder gone).
bool audio_output_failed(audio_state_t* audio);
#ifdef __cplusplus
}
#endif
