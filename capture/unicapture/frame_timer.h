#pragma once

#include <stdint.h>

/*
 * How long to sleep before looking for the next picture, for captures that can only be
 * asked whether there is one. Asking every millisecond took 11% of a core on a B4.
 *
 * Sleeps through three quarters of the usual time between pictures, so the next one is
 * noticed as soon as before. When pictures start to come faster, each one shortens the
 * sleep again. In a header, because the capture backends are libraries of their own.
 */
typedef struct {
    uint64_t last; // us, when the last picture came
    uint64_t interval; // us between pictures; 0 = not known yet
} frame_timer_t;

#define FRAME_TIMER_MAX 50000 // us. Longer gaps are pauses, not a frame rate

static inline void frame_timer_arrived(frame_timer_t* timer, uint64_t now)
{
    const uint64_t gap = now - timer->last;
    if (timer->last != 0 && gap <= FRAME_TIMER_MAX) {
        // Down at once, up slowly: one late picture must not delay the next.
        timer->interval = timer->interval == 0 || gap < timer->interval ? gap : timer->interval + (gap - timer->interval) / 8;
    } else {
        timer->interval = 0;
    }
    timer->last = now;
}

static inline uint64_t frame_timer_sleep(const frame_timer_t* timer, uint64_t now)
{
    const uint64_t due = timer->last + timer->interval * 3 / 4;
    return due > now ? due - now : 0;
}
