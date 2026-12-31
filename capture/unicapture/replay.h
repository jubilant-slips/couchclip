#pragma once

/*
 * couchclip: rolling "save the last N seconds" buffer.
 *
 * The capture thread offers every raw video/UI frame it acquires. The replay
 * thread blends them at the replay resolution on its own core and pipes NV12
 * into a GStreamer child process that encodes with the TV's hardware encoder,
 * optionally together with the TV's sound (replay_audio.h),
 * and writes short MPEG-TS segments to a RAM-backed directory. Saving a clip
 * is done out of process (see tools/couchclip-save.sh).
 *
 * The capture thread never waits for the replay thread: offers go into a
 * single-slot mailbox and replace whatever was not picked up yet, so the
 * ambient-light path keeps its frame rate even if replay falls behind.
 */

#include "unicapture.h"
#include <stdbool.h>
#include <stdint.h>

typedef struct _replay_config {
    int width; // replay resolution, e.g. 1280
    int height; // e.g. 720
    int fps; // constant output frame rate, e.g. 30
    int bitrate; // bits per second, e.g. 4000000
    int seconds; // how many seconds to keep, e.g. 60
    int segment_seconds; // segment length, e.g. 2
    const char* dir; // segment directory, e.g. /tmp/couchclip
    const char* encoder_opts; // extra rvenc properties, may be empty
    const char* pipeline; // full gst-launch pipeline override, may be empty
    const char* audio_device; // ALSA capture device, e.g. hw:0,13, or "auto"; NULL or empty = no sound
    bool audio_aac; // AAC sound where the TV can encode it, else AC-3
    int audio_delay_ms; // moves the sound later (> 0) or earlier (< 0) in the clip
} replay_config_t;

typedef struct _replay_state replay_state_t;

typedef struct _replay_status {
    bool encoding; // the encoder runs
    double fps; // pictures per second it got lately; 0 in the first 10 s
    int restarts; // how often it ended by itself
    int last_exit; // how it did the last time: exit status, 128 + signal, or -1 for never
    const char* sound; // "aac", "ac3", or NULL for none
    bool sound_lost; // the sound device does not work now: silence is recorded
    char sound_device[64]; // in use; empty for none
    bool sound_heard; // more than silence came from it
} replay_status_t;

#ifdef __cplusplus
extern "C" {
#endif
// Returns NULL on failure. Starts the replay thread and the encoder child.
replay_state_t* replay_start(const replay_config_t* config);
void replay_stop(replay_state_t* replay);

// Where the capture thread can put the next video (NV12) or UI (ARGB) picture of this
// size, tightly packed, so that offering it needs no copy. NULL if it has to be scaled.
// Once offered, it may still be read until the next offer of its kind, but no longer
// written: ask again for the next picture.
uint8_t* replay_picture_buffer(replay_state_t* replay, pixel_format_t format, int width, int height);

// Called from the capture thread with the frames it just acquired. Either may
// be NULL or have PIXFMT_INVALID. Never blocks on the encoder.
void replay_offer(replay_state_t* replay, const frame_info_t* video, const frame_info_t* ui);

// Whether the TV shows video in HDR now. Its pictures are then made to look right on an
// ordinary screen. Off at the start; may be called from any thread.
void replay_set_hdr(replay_state_t* replay, bool hdr);

void replay_get_status(replay_state_t* replay, replay_status_t* status);

// Builds the default gst-launch command line into out. Exposed for tests.
int replay_build_pipeline(const replay_config_t* config, char* out, size_t out_size);
#ifdef __cplusplus
}
#endif
