#pragma once

/*
 * AAC encoding with the TV's own libavcodec.
 *
 * The TV's GStreamer has no AAC encoder, but the libavcodec it ships does. It is
 * opened at run time, so nothing of FFmpeg is linked or shipped; on a TV with
 * another version of it there is no AAC, and the replay uses AC-3.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define REPLAY_AAC_FRAMES 1024 // samples per channel in one AAC frame
#define REPLAY_AAC_MAX_BYTES 8191 // the most an ADTS frame can hold

typedef struct _replay_aac replay_aac_t;

// Whether this TV can encode AAC. Logs why not.
bool replay_aac_available(void);

// 48 kHz stereo. Returns NULL on failure.
replay_aac_t* replay_aac_open(int bitrate);
void replay_aac_close(replay_aac_t* aac);

// Encodes REPLAY_AAC_FRAMES frames of interleaved sound into out, which holds
// REPLAY_AAC_MAX_BYTES. Returns the size of the ADTS frame, 0 when the encoder
// wants more sound first, or -1 on failure. The first frame that comes out holds
// the first sound that went in: the encoder's own lead-in is left out.
int replay_aac_encode(replay_aac_t* aac, const int16_t* pcm, uint8_t* out);
