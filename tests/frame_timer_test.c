// The sleep before looking for a picture, with pictures that come at made-up times.
#include "frame_timer.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

// Asks every millisecond like the backend, for 10 s, with pictures `every` us apart that come
// up to `jitter` us late. From half way they come `later` us apart, if that is not 0.
static int run(const char* name, uint64_t every, uint64_t later, uint64_t jitter, int most_asks)
{
    frame_timer_t timer = { 0 };
    uint64_t now = 1000000, next = now + 500, seen = 0, shown = 0;
    int asks = 0, pictures = 0, missed = 0;
    uint64_t worst = 0;
    srand(1);
    const uint64_t half = now + 5000000, end = now + 10000000;
    while (now < end) {
        now += frame_timer_sleep(&timer, now);
        while (true) {
            while (next <= now) {
                shown++;
                seen = next;
                pictures++;
                next += (later != 0 && now > half ? later : every) + (jitter ? (uint64_t)rand() % jitter : 0);
            }
            asks++;
            if (shown > 0) {
                break;
            }
            now += 1000;
        }
        missed += (int)shown - 1;
        shown = 0;
        // The first few after a change of rate may be late.
        if (now < half || now > half + 500000) {
            worst = now - seen > worst ? now - seen : worst;
        }
        frame_timer_arrived(&timer, now);
        now += 200; // copying
    }
    const double per_second = asks / 10.0;
    const bool pass = missed <= (later ? 3 : 0) && worst <= 1200 && per_second <= most_asks;
    printf("%s %s: asked %.0f times a second for %d pictures, noticed within %.1f ms, %d missed\n",
        pass ? "ok  " : "FAIL", name, per_second, pictures, worst / 1000.0, missed);
    return !pass;
}

int main(void)
{
    int failed = run("30 fps", 33333, 0, 0, 330);
    failed += run("24 fps", 41708, 0, 0, 330);
    failed += run("60 fps", 16667, 0, 0, 400);
    failed += run("30 fps, uneven", 30000, 0, 6000, 420);
    failed += run("30 fps, then 60", 33333, 16667, 0, 400);
    failed += run("60 fps, then 24", 16667, 41708, 0, 400);
    failed += run("15 fps, not timed", 66667, 0, 0, 1050);
    return failed;
}
