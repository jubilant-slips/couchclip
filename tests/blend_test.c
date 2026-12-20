// blend_plane() must give exactly what libyuv's BlendPlane() gives: for every
// combination of two pixels and an alpha, and for widths that are no multiple of 16.
#include "blend.h"
#include <assert.h>
#include <libyuv.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(void)
{
    enum { W = 256, H = 256, STRIDE = 300 };
    static uint8_t top[W * H], bottom[W * H], alpha[W * H], ours[W * H], theirs[W * H];
    for (int i = 0; i < W * H; i++) {
        top[i] = (uint8_t)(i % W);
        bottom[i] = (uint8_t)(i / W);
    }
    for (int a = 0; a < 256; a++) {
        memset(alpha, a, sizeof(alpha));
        blend_plane(top, W, bottom, W, alpha, W, ours, W, W, H);
        BlendPlane(top, W, bottom, W, alpha, W, theirs, W, W, H);
        assert(memcmp(ours, theirs, sizeof(ours)) == 0);
    }

    // Padded rows, and every other row of alpha as for the colour plane.
    enum { ROWS = 6 };
    static uint8_t t[STRIDE * ROWS], b[STRIDE * ROWS], f[STRIDE * 2 * ROWS], x[STRIDE * ROWS], y[STRIDE * ROWS];
    for (int i = 0; i < STRIDE * ROWS; i++) {
        t[i] = (uint8_t)rand();
        b[i] = (uint8_t)rand();
    }
    for (int i = 0; i < STRIDE * 2 * ROWS; i++) {
        f[i] = (uint8_t)rand();
    }
    for (int width = 1; width <= 70; width++) {
        memset(x, 0x55, sizeof(x));
        memset(y, 0x55, sizeof(y));
        blend_plane(t, STRIDE, b, STRIDE, f, STRIDE * 2, x, STRIDE, width, ROWS);
        BlendPlane(t, STRIDE, b, STRIDE, f, STRIDE * 2, y, STRIDE, width, ROWS);
        assert(memcmp(x, y, sizeof(x)) == 0); // also nothing written past the width
    }
#ifdef __ARM_NEON
    printf("ok   blend (NEON)\n");
#else
    printf("ok   blend (libyuv's own; the NEON one needs an ARM computer)\n");
#endif
    return 0;
}
