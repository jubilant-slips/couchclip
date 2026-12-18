// Host stand-in for audio.c (no ALSA or libavcodec on the build host):
// audio is never available, so replay runs video-only.
#include "audio.h"
#include <stddef.h>

audio_state_t* audio_start(const audio_config_t* config) { (void)config; return NULL; }
void audio_stop(audio_state_t* audio) { (void)audio; }
void audio_set_output(audio_state_t* audio, int fd) { (void)audio; (void)fd; }
uint64_t audio_samples(audio_state_t* audio) { (void)audio; return 0; }
bool audio_output_failed(audio_state_t* audio) { (void)audio; return false; }
