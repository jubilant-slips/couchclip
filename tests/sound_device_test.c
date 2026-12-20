// Which capture devices are tried, with the lists of real TVs.
#define _GNU_SOURCE
#include "sound_device.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static void check(const char* tv, const char* list, int first, int second)
{
    char path[] = "/tmp/pcm-XXXXXX";
    const int fd = mkstemp(path);
    assert(fd >= 0 && dprintf(fd, "%s", list) >= 0);
    close(fd);
    int d[SOUND_DEVICES_MAX] = { -1, -1 };
    const int n = sound_devices_find(path, d);
    unlink(path);
    if (n != (first >= 0) + (second >= 0) || d[0] != first || d[1] != second) {
        printf("FAIL %s: %d devices, %d %d\n", tv, n, d[0], d[1]);
        _exit(1);
    }
}

int main(void)
{
    check("B4 (Realtek)", "00-00: MARS PCM : MARS PCM : playback 1\n00-10: MARS PCM : MARS PCM : capture 1\n"
                          "00-11: MARS ES : MARS ES : capture 1\n00-12: MARS DSNOOP : MARS DSNOOP : capture 1\n"
                          "00-13: MARS CAPTURE_TEST : MARS CAPTURE_TEST : capture 1\n"
                          "01-00: MARS2 FARFIELD : MARS PCM : capture 1\n", 13, 12);
    // Its 10 and 12 are static when read as stereo, and 1,1 crashed it.
    check("C6", "00-10: lg115x.10 : lg115x.10 : capture 1\n00-12: lg115x.12 : lg115x.12 : capture 1\n"
                "00-13: lg115x.13 : lg115x.13 : capture 1\n01-00: WoV PDM Mic : WoV PDM Mic : capture 1\n"
                "01-01: SpeakerFeedback : SpeakerFeedback : capture 1\n", 13, -1);
    check("C1", "00-12: Capture for dsnoop : Capture for dsnoop : capture 1\n", 12, -1);
    check("microphones", "00-12: dsnoop mic : x : capture 1\n00-13: Mic Capture : Mic Capture : capture 1\n", -1, -1);
    check("another card", "01-13: USB : USB : capture 1\n", -1, -1);
    check("playback only", "00-13: PCM : PCM : playback 1\n", -1, -1);
    check("nothing", "", -1, -1);
    int d[SOUND_DEVICES_MAX];
    assert(sound_devices_find("/nonexistent", d) == 0);
    puts("ok   sound devices");
    return 0;
}
