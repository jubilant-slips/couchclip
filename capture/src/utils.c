#include "utils.h"
#include <stdio.h>
#include <sys/stat.h>
#include <time.h>

uint64_t getticks_us()
{
    struct timespec tp;
    clock_gettime(CLOCK_MONOTONIC, &tp);
    // tv_sec has 32 bits on the TV: without the cast this wraps every 72 minutes.
    return (uint64_t)tp.tv_sec * 1000000 + tp.tv_nsec / 1000;
}

void keep_old_log(const char* path)
{
    struct stat st;
    char old[520];
    if (stat(path, &st) == 0 && st.st_size > 0 && snprintf(old, sizeof(old), "%s.1", path) < (int)sizeof(old)) {
        rename(path, old);
    }
}
