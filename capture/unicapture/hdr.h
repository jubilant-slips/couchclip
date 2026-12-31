#pragma once

#include <stdint.h>

// Makes a video picture (NV12) of an HDR source look right on an ordinary screen.
//
// The TV hands out pictures as its panel shows them, already without PQ: gamma 2.2, full
// scale about 1000 nits, BT.709 matrix (docs/findings.md). So ordinary white, 200 nits, is
// just over half, and players show it dark. This brightens it to 81%, and rolls off to full
// scale at 1000 nits. Colours get a gain that goes with the brightness.
//
// src and dst must not be the same: the lights still read the captured picture.
void hdr_to_sdr(const uint8_t* src_y, int src_y_stride, const uint8_t* src_uv, int src_uv_stride,
    uint8_t* dst_y, int dst_y_stride, uint8_t* dst_uv, int dst_uv_stride, int width, int height);
