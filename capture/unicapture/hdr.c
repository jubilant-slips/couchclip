#include "hdr.h"

// Both follow from the curve in tests/hdr_test.c, which checks them.
//
// Brightness for Y = 0, 8, 16 ... 256, in a straight line between two of them.
static const uint8_t luma_table[33] = { 16, 16, 16, 33, 50, 67, 83, 98, 112, 125, 137, 148, 158, 166, 174, 181, 188,
    193, 198, 203, 208, 212, 215, 219, 222, 225, 229, 231, 234, 235, 235, 235, 235 };
// How much further from grey, in 64ths, for Y = 0-7, 8-15 ...
static const uint8_t chroma_table[32] = { 111, 111, 111, 111, 110, 108, 106, 104, 101, 98, 95, 92, 89, 86, 83, 80, 77, 74, 72, 69, 67, 65, 63, 61, 59, 57, 56, 54, 53, 51, 49, 48 };

static uint8_t luma(uint8_t y)
{
    const int i = y >> 3;
    return (uint8_t)(luma_table[i] + (((luma_table[i + 1] - luma_table[i]) * (y & 7) + 4) >> 3));
}

static uint8_t chroma(uint8_t c, uint8_t y)
{
    const int v = 128 + (((c - 128) * chroma_table[y >> 3] + 32) >> 6);
    return (uint8_t)(v < 0 ? 0 : v > 255 ? 255 : v);
}

#ifdef __ARM_NEON
#include <arm_neon.h>

static uint8x8x4_t load_table(const uint8_t* t)
{
    const uint8x8x4_t r = { { vld1_u8(t), vld1_u8(t + 8), vld1_u8(t + 16), vld1_u8(t + 24) } };
    return r;
}

static uint8x16_t look_up(uint8x8x4_t table, uint8x16_t index)
{
    return vcombine_u8(vtbl4_u8(table, vget_low_u8(index)), vtbl4_u8(table, vget_high_u8(index)));
}

static int luma_row_neon(const uint8_t* src, uint8_t* dst, int width)
{
    uint8_t steps[32];
    for (int i = 0; i < 32; i++) {
        steps[i] = (uint8_t)(luma_table[i + 1] - luma_table[i]);
    }
    const uint8x8x4_t bases = load_table(luma_table), rises = load_table(steps);
    const uint8x16_t seven = vdupq_n_u8(7), half = vdupq_n_u8(4);
    int x = 0;
    for (; x + 16 <= width; x += 16) {
        const uint8x16_t y = vld1q_u8(src + x);
        const uint8x16_t i = vshrq_n_u8(y, 3);
        // At most 17 * 7 + 4, which fits 8 bits.
        const uint8x16_t rise = vshrq_n_u8(vmlaq_u8(half, look_up(rises, i), vandq_u8(y, seven)), 3);
        vst1q_u8(dst + x, vaddq_u8(look_up(bases, i), rise));
    }
    return x;
}

static int chroma_row_neon(const uint8_t* y0, const uint8_t* y1, const uint8_t* src, uint8_t* dst, int width)
{
    const uint8x8x4_t gains = load_table(chroma_table);
    const uint8x16_t middle = vdupq_n_u8(128);
    int x = 0;
    for (; x + 16 <= width; x += 16) {
        const uint8x16_t rows = vhaddq_u8(vld1q_u8(y0 + x), vld1q_u8(y1 + x));
        // One Y for each U and V: half of the sum of two, then the index into the table.
        const uint8x8_t gain = vtbl4_u8(gains, vshrn_n_u16(vpaddlq_u8(rows), 4));
        const int8x8x2_t g = vzip_s8(vreinterpret_s8_u8(gain), vreinterpret_s8_u8(gain));
        const int8x16_t c = vreinterpretq_s8_u8(veorq_u8(vld1q_u8(src + x), middle));
        const int8x8_t low = vqrshrn_n_s16(vmull_s8(vget_low_s8(c), g.val[0]), 6);
        const int8x8_t high = vqrshrn_n_s16(vmull_s8(vget_high_s8(c), g.val[1]), 6);
        vst1q_u8(dst + x, veorq_u8(vreinterpretq_u8_s8(vcombine_s8(low, high)), middle));
    }
    return x;
}
#endif

static void luma_row(const uint8_t* src, uint8_t* dst, int width)
{
    int x = 0;
#ifdef __ARM_NEON
    x = luma_row_neon(src, dst, width);
#endif
    for (; x < width; x++) {
        dst[x] = luma(src[x]);
    }
}

static void chroma_row(const uint8_t* y0, const uint8_t* y1, const uint8_t* src, uint8_t* dst, int width)
{
    int x = 0;
#ifdef __ARM_NEON
    x = chroma_row_neon(y0, y1, src, dst, width);
#endif
    for (; x + 1 < width; x += 2) {
        const uint8_t y = (uint8_t)((((y0[x] + y1[x]) >> 1) + ((y0[x + 1] + y1[x + 1]) >> 1)) >> 1);
        dst[x] = chroma(src[x], y);
        dst[x + 1] = chroma(src[x + 1], y);
    }
}

void hdr_to_sdr(const uint8_t* src_y, int src_y_stride, const uint8_t* src_uv, int src_uv_stride,
    uint8_t* dst_y, int dst_y_stride, uint8_t* dst_uv, int dst_uv_stride, int width, int height)
{
    for (int y = 0; y + 1 < height; y += 2) {
        const uint8_t* below = src_y + src_y_stride;
        luma_row(src_y, dst_y, width);
        luma_row(below, dst_y + dst_y_stride, width);
        chroma_row(src_y, below, src_uv, dst_uv, width);
        src_y += 2 * src_y_stride;
        dst_y += 2 * dst_y_stride;
        src_uv += src_uv_stride;
        dst_uv += dst_uv_stride;
    }
}
