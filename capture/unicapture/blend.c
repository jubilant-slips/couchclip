#include "blend.h"
#include <string.h>

enum ui_coverage argb_coverage(const uint8_t* argb, size_t pixels)
{
    uint32_t all = 0xffffffffu, any = 0;
    while (pixels > 0) {
        // Blocks without a way out, so that the compiler can use NEON.
        const size_t n = pixels < 1024 ? pixels : 1024;
        for (size_t i = 0; i < n; i++) {
            uint32_t v;
            memcpy(&v, argb + i * 4, 4);
            all &= v;
            any |= v;
        }
        if ((any >> 24) != 0 && (all >> 24) != 0xff) {
            return UI_MIXED;
        }
        argb += n * 4;
        pixels -= n;
    }
    return (any >> 24) != 0 ? UI_OPAQUE : UI_TRANSPARENT;
}

#ifdef __ARM_NEON
#include <arm_neon.h>

static void blend_row(const uint8_t* top, const uint8_t* bottom, const uint8_t* alpha, uint8_t* dst, int width)
{
    const uint16x8_t round = vdupq_n_u16(255);
    int x = 0;
    for (; x + 16 <= width; x += 16) {
        const uint8x16_t t = vld1q_u8(top + x);
        const uint8x16_t b = vld1q_u8(bottom + x);
        const uint8x16_t a = vld1q_u8(alpha + x);
        const uint8x16_t rest = vmvnq_u8(a); // 255 - a
        uint16x8_t low = vmull_u8(vget_low_u8(t), vget_low_u8(a));
        uint16x8_t high = vmull_u8(vget_high_u8(t), vget_high_u8(a));
        low = vmlal_u8(low, vget_low_u8(b), vget_low_u8(rest));
        high = vmlal_u8(high, vget_high_u8(b), vget_high_u8(rest));
        // At most 255 * 255 + 255, which fits 16 bits.
        vst1q_u8(dst + x, vcombine_u8(vshrn_n_u16(vaddq_u16(low, round), 8), vshrn_n_u16(vaddq_u16(high, round), 8)));
    }
    for (; x < width; x++) {
        dst[x] = (uint8_t)((top[x] * alpha[x] + bottom[x] * (255 - alpha[x]) + 255) >> 8);
    }
}

void blend_plane(const uint8_t* top, int top_stride, const uint8_t* bottom, int bottom_stride,
    const uint8_t* alpha, int alpha_stride, uint8_t* dst, int dst_stride, int width, int height)
{
    for (int y = 0; y < height; y++) {
        blend_row(top, bottom, alpha, dst, width);
        top += top_stride;
        bottom += bottom_stride;
        alpha += alpha_stride;
        dst += dst_stride;
    }
}

#else // libyuv has a fast one for x86, where the tests also run
#include <libyuv.h>

void blend_plane(const uint8_t* top, int top_stride, const uint8_t* bottom, int bottom_stride,
    const uint8_t* alpha, int alpha_stride, uint8_t* dst, int dst_stride, int width, int height)
{
    BlendPlane(top, top_stride, bottom, bottom_stride, alpha, alpha_stride, dst, dst_stride, width, height);
}
#endif
