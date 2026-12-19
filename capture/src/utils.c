#include "utils.h"
#include <time.h>

uint64_t getticks_us()
{
    struct timespec tp;
    clock_gettime(CLOCK_MONOTONIC, &tp);
    // tv_sec has 32 bits on the TV: without the cast this wraps every 72 minutes.
    return (uint64_t)tp.tv_sec * 1000000 + tp.tv_nsec / 1000;
}
