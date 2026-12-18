#!/usr/bin/env python3
"""Remux an MPEG-TS file holding one H.264 stream into a faststart MP4.

usage: ts2mp4.py IN.ts OUT.mp4

Runs on the TV (python3 standard library only), because the TV's tsdemux does
not link to h264parse ! mp4mux. Nothing is re-encoded. Handles what rvenc
writes: one PES packet per picture, no B-frames, SPS/PPS before every keyframe.
Frame timing comes from the PTS. Pictures before the first keyframe are dropped,
and so is the last one, which may be cut short by the freeze.
Exits non-zero on failure and leaves no partial output.
"""
import os
import re
import struct
import sys

CLOCK = 90000  # PTS units per second


def packets(data):
    """Yields (pid, payload_unit_start, payload) for each whole TS packet."""
    i, end = 0, len(data) - 187
    while i < end:
        if data[i] != 0x47:
            i += 1  # lost sync: look for the next packet
            continue
        pid = (data[i + 1] & 0x1F) << 8 | data[i + 2]
        off = i + 4
        if data[i + 3] & 0x20:
            off += 1 + data[off]
        if data[i + 3] & 0x10 and off < i + 188:
            yield pid, bool(data[i + 1] & 0x40), data[off:i + 188]
        i += 188


def find_video_pid(data):
    pmt_pid = None
    for pid, start, p in packets(data):
        if not start or pid not in (0, pmt_pid):
            continue
        s = p[1 + p[0]:]  # skip the pointer field
        end = 3 + ((s[1] & 0x0F) << 8 | s[2]) - 4  # without the CRC
        if pid == 0 and s[0] == 0x00:
            for i in range(8, end, 4):
                if s[i] << 8 | s[i + 1]:  # program 0 is the network PID
                    pmt_pid = (s[i + 2] & 0x1F) << 8 | s[i + 3]
        elif s[0] == 0x02:
            i = 12 + ((s[10] & 0x0F) << 8 | s[11])
            while i + 5 <= end:
                if s[i] == 0x1B:  # H.264
                    return (s[i + 1] & 0x1F) << 8 | s[i + 2]
                i += 5 + ((s[i + 3] & 0x0F) << 8 | s[i + 4])
    raise ValueError("no H.264 stream found")


def pictures(data, video_pid):
    """Returns [(pts or None, Annex B bytes)], one entry per PES packet."""
    out, cur = [], None
    for pid, start, p in packets(data):
        if pid != video_pid:
            continue
        if start:
            if p[:3] != b"\0\0\1":
                cur = None
                continue
            pts = None
            if p[7] & 0x80:
                b = p[9:14]
                pts = ((b[0] >> 1 & 7) << 30 | b[1] << 22 | (b[2] >> 1) << 15
                       | b[3] << 7 | b[4] >> 1)
            cur = bytearray(p[9 + p[8]:])
            out.append((pts, cur))
        elif cur is not None:
            cur += p
    return out


def nals(es):
    starts = [m.end() for m in re.finditer(b"\0\0\1", es)]
    for a, b in zip(starts, [s - 3 for s in starts[1:]] + [len(es)]):
        nal = bytes(es[a:b]).rstrip(b"\0")
        if nal:
            yield nal


def picture_size(sps):
    """Width and height from a sequence parameter set."""
    raw = sps[1:].replace(b"\0\0\3", b"\0\0")
    bits = "".join(format(b, "08b") for b in raw)
    pos = 24  # profile, constraints, level

    def u(n):
        nonlocal pos
        pos += n
        return int(bits[pos - n:pos], 2)

    def ue():
        zeros = 0
        while u(1) == 0:
            zeros += 1
        return (1 << zeros) - 1 + (u(zeros) if zeros else 0)

    def se():
        ue()  # only skipped, so the sign does not matter

    ue()
    chroma = 1
    if sps[1] in (100, 110, 122, 244, 44, 83, 86, 118, 128):
        chroma = ue()
        if chroma != 1:
            raise ValueError("only 4:2:0 video is supported")
        ue(), ue(), u(1)
        if u(1):
            raise ValueError("SPS scaling lists are not supported")
    ue()
    poc = ue()
    if poc == 0:
        ue()
    elif poc == 1:
        u(1), se(), se()
        for _ in range(ue()):
            se()
    ue(), u(1)
    w = (ue() + 1) * 16
    h = (ue() + 1) * 16
    frame_only = u(1)
    if not frame_only:
        h *= 2
        u(1)
    u(1)
    if u(1):  # cropping
        left, right, top, bottom = ue(), ue(), ue(), ue()
        w -= 2 * (left + right)
        h -= 2 * (2 - frame_only) * (top + bottom)
    return w, h


def durations(times):
    """Per-picture durations; gaps and jumps fall back to the usual spacing."""
    steps = [b - a if a is not None and b is not None else 0
             for a, b in zip(times, times[1:])]
    good = sorted(s for s in steps if 0 < s <= CLOCK)
    usual = good[len(good) // 2] if good else CLOCK // 30
    return [s if 0 < s <= CLOCK else usual for s in steps] + [usual]


def u32(*v):
    return struct.pack(">%dI" % len(v), *v)


def box(kind, *parts):
    body = b"".join(parts)
    return u32(len(body) + 8) + kind + body


def full(kind, flags, *parts):
    return box(kind, u32(flags), *parts)


def build_moov(sizes, keys, durs, sps, pps, width, height, offset):
    total = sum(durs)
    matrix = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    runs = []
    for d in durs:
        if runs and runs[-1][1] == d:
            runs[-1][0] += 1
        else:
            runs.append([1, d])
    avcc = box(b"avcC", bytes([1]) + sps[1:4] + b"\xff\xe1",
               struct.pack(">H", len(sps)), sps,
               b"\1", struct.pack(">H", len(pps)), pps)
    avc1 = box(b"avc1", bytes(6), struct.pack(">H", 1), bytes(16),
               struct.pack(">HH", width, height), u32(0x480000, 0x480000, 0),
               struct.pack(">H", 1), bytes(32), struct.pack(">Hh", 24, -1), avcc)
    stbl = box(b"stbl",
               full(b"stsd", 0, u32(1), avc1),
               full(b"stts", 0, u32(len(runs)), *[u32(*r) for r in runs]),
               full(b"stss", 0, u32(len(keys), *keys)),
               full(b"stsc", 0, u32(1, 1, len(sizes), 1)),
               full(b"stsz", 0, u32(0, len(sizes), *sizes)),
               full(b"stco", 0, u32(1, offset)))
    minf = box(b"minf", full(b"vmhd", 1, bytes(8)),
               box(b"dinf", full(b"dref", 0, u32(1), full(b"url ", 1))), stbl)
    mdia = box(b"mdia", full(b"mdhd", 0, u32(0, 0, CLOCK, total, 0x55C40000)),
               full(b"hdlr", 0, u32(0), b"vide", bytes(12), b"video\0"), minf)
    trak = box(b"trak", full(b"tkhd", 3, u32(0, 0, 1, 0, total, 0, 0, 0, 0), matrix,
                             u32(width << 16, height << 16)), mdia)
    mvhd = full(b"mvhd", 0, u32(0, 0, CLOCK, total, 0x10000, 0x01000000, 0, 0),
                matrix, bytes(24), u32(2))
    return box(b"moov", mvhd, trak)


def convert(src, dst):
    with open(src, "rb") as f:
        data = f.read()
    samples, times, keys = [], [], []
    sps = pps = None
    for pts, es in pictures(data, find_video_pid(data))[:-1]:
        units, key = [], False
        for nal in nals(es):
            kind = nal[0] & 0x1F
            if kind == 7:
                sps = sps or nal
            elif kind == 8:
                pps = pps or nal
            elif kind in (1, 5, 6):
                units.append(u32(len(nal)) + nal)
                key = key or kind == 5
        if not units or not (samples or (key and sps and pps)):
            continue
        samples.append(b"".join(units))
        times.append(pts)
        if key:
            keys.append(len(samples))
    if not samples:
        raise ValueError("no keyframe found")

    width, height = picture_size(sps)
    durs = durations(times)
    sizes = [len(s) for s in samples]
    ftyp = box(b"ftyp", b"isom", u32(0x200), b"isomiso2avc1mp41")

    def moov(offset):
        return build_moov(sizes, keys, durs, sps, pps, width, height, offset)

    offset = len(ftyp) + len(moov(0)) + 8
    part = dst + ".part"
    try:
        with open(part, "wb") as f:
            f.write(ftyp + moov(offset) + u32(sum(sizes) + 8) + b"mdat")
            f.writelines(samples)
        os.replace(part, dst)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    print("%s: %dx%d, %d frames, %.2f s" % (dst, width, height, len(samples), sum(durs) / CLOCK))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: ts2mp4.py IN.ts OUT.mp4")
    try:
        convert(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, IndexError) as e:
        sys.exit("ts2mp4: %s" % e)
