// hdr_to_sdr(): its tables follow from the curve below, every pixel gets what the tables say
// (also with NEON, and at widths that are no multiple of 16), and greys that were measured on a
// TV come out as bright as they should.
#include "../capture/unicapture/hdr.c"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WHITE 226 // what 1000 nits and more are captured as
#define BRIGHTER 5.0 // for dark pictures; less and less towards white, which stays white
#define COLOUR 0.8 // of the brightness gain: with all of it, bright colours get too strong

// Signal in, signal out: extended Reinhard, on light instead of on the signal.
static double curve(double v)
{
    const double light = BRIGHTER * pow(fmin(fmax(v, 0) * 219 / (WHITE - 16), 1), 2.2);
    return pow(light * (1 + light / (BRIGHTER * BRIGHTER)) / (1 + light), 1 / 2.2);
}

static void check_tables(void)
{
    for (int i = 0; i <= 32; i++) {
        assert(luma_table[i] == (int)lround(16 + 219 * curve((i * 8 - 16) / 219.0)));
        assert(i == 0 || (luma_table[i] >= luma_table[i - 1] && luma_table[i] - luma_table[i - 1] <= 35)); // see luma_row_neon()
    }
    for (int i = 0; i < 32; i++) {
        const double v = fmax((i * 8 + 4 - 16) / 219.0, 0.02);
        assert(chroma_table[i] == (int)lround(64 * COLOUR * curve(v) / v));
    }
}

static void check_pixels(void)
{
    enum { STRIDE = 300, H = 256 };
    static uint8_t y[STRIDE * H], uv[STRIDE * H / 2], out_y[STRIDE * H], out_uv[STRIDE * H / 2];
    // Every brightness with every colour, and then noise.
    for (int round = 0; round < 40; round++) {
        const int width = round == 0 ? 256 : 2 * (1 + rand() % 150);
        for (int i = 0; i < STRIDE * H; i++) {
            y[i] = (uint8_t)(round == 0 ? i % STRIDE : rand());
        }
        for (int i = 0; i < STRIDE * H / 2; i++) {
            uv[i] = (uint8_t)(round == 0 ? i / STRIDE * 2 : rand());
        }
        memset(out_y, 0x55, sizeof(out_y));
        memset(out_uv, 0x55, sizeof(out_uv));
        hdr_to_sdr(y, STRIDE, uv, STRIDE, out_y, STRIDE, out_uv, STRIDE, width, H);
        for (int i = 0; i < STRIDE * H; i++) {
            assert(out_y[i] == (i % STRIDE < width ? luma(y[i]) : 0x55));
        }
        for (int row = 0; row < H / 2; row++) {
            const uint8_t *a = y + row * 2 * STRIDE, *b = a + STRIDE;
            for (int x = 0; x < STRIDE; x++) {
                const int l = x & ~1;
                const int mean = x < width ? (((a[l] + b[l]) / 2) + ((a[l + 1] + b[l + 1]) / 2)) / 2 : 0;
                assert(out_uv[row * STRIDE + x] == (x < width ? chroma(uv[row * STRIDE + x], (uint8_t)mean) : 0x55));
            }
        }
    }
}

static void check_measured(void)
{
    // Captured from a B4 that played greys in HDR10: nits, Y, and Y as it should be for an
    // ordinary screen by the same curve, from the nits that were sent.
    const struct {
        int nits, captured;
    } grey[] = { { 0, 16 }, { 2, 29 }, { 6, 35 }, { 22, 55 }, { 72, 88 }, { 124, 111 }, { 210, 137 }, { 353, 165 },
        { 588, 195 }, { 973, 220 }, { 1608, 226 }, { 10000, 226 } };
    for (size_t i = 0; i < sizeof(grey) / sizeof(grey[0]); i++) {
        const double sent = pow(fmin(grey[i].nits / 1000.0, 1), 1 / 2.2) * (WHITE - 16) / 219;
        const double wanted = 16 + 219 * curve(sent);
        assert(fabs(luma((uint8_t)grey[i].captured) - wanted) <= 14);
        assert(chroma(128, (uint8_t)grey[i].captured) == 128); // grey stays grey
    }
    // Ordinary white in HDR, 203 nits, was captured at 55%. It becomes 81%, which leaves room for highlights.
    assert(luma(136) == 193);
    assert(luma(16) == 16 && luma(226) >= 234 && luma(255) == 235);
}

int main(void)
{
    check_tables();
    check_pixels();
    check_measured();
#ifdef __ARM_NEON
    printf("ok   hdr (NEON)\n");
#else
    printf("ok   hdr (the NEON one needs an ARM computer)\n");
#endif
    return 0;
}
