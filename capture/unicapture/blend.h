#pragma once

#include <stdint.h>

// Blends `top` over `bottom`: the same arguments and the same result as libyuv's
// BlendPlane(), which has no NEON version and so takes the TV one pixel at a time.
void blend_plane(const uint8_t* top, int top_stride, const uint8_t* bottom, int bottom_stride,
    const uint8_t* alpha, int alpha_stride, uint8_t* dst, int dst_stride, int width, int height);
