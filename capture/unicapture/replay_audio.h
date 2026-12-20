#pragma once

/*
 * Audio for the replay buffer.
 *
 * A thread reads the TV's sound from an `arecord` child process and writes it into
 * the encoder's audio pipe, as AAC (replay_aac.h) or as raw PCM. The stream it writes is continuous by
 * construction: sample N always belongs to real time epoch + N / rate, the same
 * rule the video frames follow, so the two stay in sync for as long as the
 * encoder runs. The sound card's clock drift is absorbed one sample at a time,
 * and silence fills in whenever the device is missing or busy, so audio
 * problems never hold up the video.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define REPLAY_AUDIO_RATE 48000
#define REPLAY_AUDIO_CHANNELS 2

typedef struct _replay_audio replay_audio_t;

#ifdef __cplusplus
extern "C" {
#endif
// device is an ALSA capture device, or "auto" to find the one with the TV's sound:
// it has to run at the right speed, and while it only gives silence others are tried.
// delay_ms > 0 makes the sound later in the clip. With aac the pipe gets ADTS AAC
// instead of PCM. Returns NULL on failure.
replay_audio_t* replay_audio_start(const char* device, int delay_ms, bool aac, const char* log_dir);
void replay_audio_stop(replay_audio_t* audio);
// The device does not work now, and silence is recorded.
bool replay_audio_lost(replay_audio_t* audio);
// Something other than silence came from the device since it was opened.
bool replay_audio_heard(replay_audio_t* audio);
// The device in use; empty while none was found.
void replay_audio_device(replay_audio_t* audio, char* out, size_t out_size);

// Gives the thread the write end of a new encoder's audio pipe (it takes
// ownership). Nothing is written until the epoch is set.
void replay_audio_attach(replay_audio_t* audio, int fd);
// Closes the pipe, which ends the audio stream.
void replay_audio_detach(replay_audio_t* audio);
// The real time (getticks_us) of the start of the stream.
void replay_audio_set_epoch(replay_audio_t* audio, uint64_t epoch_us);
#ifdef __cplusplus
}
#endif
