#pragma once

/*
 * tv-replay: rolling "save the last N seconds" buffer.
 *
 * The capture thread offers every raw video/UI frame it acquires. The replay
 * thread blends them at the replay resolution on its own core and pipes NV12
 * into a GStreamer child process that encodes with the TV's hardware encoder
 * and writes short MPEG-TS segments to a RAM-backed directory. Saving a clip
 * is done out of process (see tools/tvreplay-save.sh).
 *
 * The capture thread never waits for the replay thread: offers only copy into
 * a single-slot mailbox and overwrite whatever was not picked up yet, so the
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
    int ui_interval; // refresh the UI layer every N offered frames (1 = every frame)
    const char* dir; // segment directory, e.g. /tmp/tvreplay
    const char* encoder_opts; // extra rvenc properties, may be empty
    const char* pipeline; // full gst-launch pipeline override, may be empty
    bool audio; // capture the TV's sound and mux AAC into the segments
    const char* audio_devices; // ALSA devices to try, '|'-separated; empty = default
    int audio_bitrate; // AAC bits per second
} replay_config_t;

typedef struct _replay_state replay_state_t;

#ifdef __cplusplus
extern "C" {
#endif
// Returns NULL on failure. Starts the replay thread and the encoder child.
replay_state_t* replay_start(const replay_config_t* config);
void replay_stop(replay_state_t* replay);

// Called from the capture thread with the frames it just acquired. Either may
// be NULL or have PIXFMT_INVALID. Never blocks on the encoder.
void replay_offer(replay_state_t* replay, const frame_info_t* video, const frame_info_t* ui);

// Builds the default gst-launch command line into out. Exposed for tests.
// When with_audio is set, the pipeline also reads ADTS AAC from fd 3.
int replay_build_pipeline(const replay_config_t* config, bool with_audio, char* out, size_t out_size);
#ifdef __cplusplus
}
#endif
