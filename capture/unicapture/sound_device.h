#pragma once

#define SOUND_DEVICES_MAX 2

#ifdef __cplusplus
extern "C" {
#endif
// Finds the capture devices that may carry what the TV plays, the likeliest first.
// list is /proc/asound/pcm. Writes device numbers of card 0 and returns how many.
//
// Only devices that were seen to carry the TV's sound on real TVs are named here
// (docs/findings.md). Trying everything is not safe: some devices are microphones,
// and opening the wrong one has crashed a TV.
int sound_devices_find(const char* list, int devices[SOUND_DEVICES_MAX]);
#ifdef __cplusplus
}
#endif
