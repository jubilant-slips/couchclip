#pragma once

#include <stddef.h>
#include <stdint.h>

// Blends `top` over `bottom`: the same arguments and the same result as libyuv's
// BlendPlane(), which has no NEON version and so takes the TV one pixel at a time.
// `bottom` and `dst` may be the same.
void blend_plane(const uint8_t* top, int top_stride, const uint8_t* bottom, int bottom_stride,
    const uint8_t* alpha, int alpha_stride, uint8_t* dst, int dst_stride, int width, int height);

enum ui_coverage { UI_TRANSPARENT, UI_OPAQUE, UI_MIXED };

// Whether an ARGB picture is empty (video only), covers everything (a full-screen
// app), or needs blending.
enum ui_coverage argb_coverage(const uint8_t* argb, size_t pixels);
