#define _GNU_SOURCE
#include "sound_device.h"

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

static bool listens(const char* line)
{
    static const char* const words[] = { "mic", "farfield", "voice", "kws", "wov", "pdm", "feedback" };
    for (size_t i = 0; i < sizeof(words) / sizeof(words[0]); i++) {
        if (strcasestr(line, words[i]) != NULL) {
            return true;
        }
    }
    return false;
}

int sound_devices_find(const char* list, int devices[SOUND_DEVICES_MAX])
{
    FILE* f = list != NULL ? fopen(list, "re") : NULL;
    if (f == NULL) {
        return 0;
    }
    bool mix = false, dsnoop = false;
    char line[256];
    while (fgets(line, sizeof(line), f) != NULL) {
        // "00-13: MARS CAPTURE_TEST : MARS CAPTURE_TEST : capture 1"
        int card, device;
        if (sscanf(line, "%d-%d:", &card, &device) != 2 || card != 0
            || strstr(line, ": capture ") == NULL || listens(line)) {
            continue;
        }
        mix = mix || device == 13;
        // Without this name, it is static on some TVs.
        dsnoop = dsnoop || (device == 12 && strcasestr(line, "dsnoop") != NULL);
    }
    fclose(f);

    int n = 0;
    if (mix) {
        devices[n++] = 13;
    }
    if (dsnoop) {
        devices[n++] = 12;
    }
    return n;
}
