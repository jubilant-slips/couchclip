#!/usr/bin/env python3
"""Remux an MPEG-TS file holding one H.264 stream (and optionally one ADTS AAC
stream) into a faststart MP4.

usage: ts2mp4.py IN.ts OUT.mp4

Runs on the TV (python3 standard library only), because the TV's tsdemux does
not link to h264parse ! mp4mux. Nothing is re-encoded. Handles what rvenc
writes: one PES packet per picture, no B-frames, SPS/PPS before every keyframe.
Frame timing comes from the PTS. Pictures before the first keyframe are dropped,
and so is the last one, which may be cut short by the freeze. Audio is aligned
to the first kept picture by PTS (an edit list covers any sub-frame offset),
and audio outside the video's time span is dropped.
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


def find_pids(data):
    """Returns (video_pid, audio_pid or None) from the first PMT."""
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
            video = audio = None
            i = 12 + ((s[10] & 0x0F) << 8 | s[11])
            while i + 5 <= end:
                kind, epid = s[i], (s[i + 1] & 0x1F) << 8 | s[i + 2]
                if kind == 0x1B and video is None:  # H.264
                    video = epid
                elif kind == 0x0F and audio is None:  # AAC (ADTS)
                    audio = epid
                i += 5 + ((s[i + 3] & 0x0F) << 8 | s[i + 4])
            if video is None:
                raise ValueError("no H.264 stream found")
            return video, audio
    raise ValueError("no H.264 stream found")


def pictures(data, video_pid):  # also used for audio PES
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


AUDIO_RATE = 48000
AAC_FRAME = 1024  # samples per AAC frame


def adts_frames(pes_list):
    """Returns [(pts, raw AAC frame)] from ADTS PES packets, 48 kHz stereo LC."""
    out = []
    for pts, es in pes_list:
        i, n = 0, 0
        while i + 7 <= len(es):
            if es[i] != 0xFF or es[i + 1] & 0xF6 != 0xF0:
                i += 1
                continue
            length = (es[i + 3] & 3) << 11 | es[i + 4] << 3 | es[i + 5] >> 5
            header = 7 if es[i + 1] & 1 else 9
            if length < header or i + length > len(es):
                break  # cut short by the freeze
            t = None if pts is None else pts + n * AAC_FRAME * CLOCK // AUDIO_RATE
            out.append((t, bytes(es[i + header:i + length])))
            i += length
            n += 1
    return out


def descriptor(tag, body):
    return bytes([tag, len(body)]) + body


def u32(*v):
    return struct.pack(">%dI" % len(v), *v)


def box(kind, *parts):
    body = b"".join(parts)
    return u32(len(body) + 8) + kind + body


def full(kind, flags, *parts):
    return box(kind, u32(flags), *parts)


def stbl_common(sizes, runs, offset):
    return (full(b"stts", 0, u32(len(runs)), *[u32(*r) for r in runs]),
            full(b"stsc", 0, u32(1, 1, len(sizes), 1)),
            full(b"stsz", 0, u32(0, len(sizes), *sizes)),
            full(b"stco", 0, u32(1, offset)))


def run_lengths(durs):
    runs = []
    for d in durs:
        if runs and runs[-1][1] == d:
            runs[-1][0] += 1
        else:
            runs.append([1, d])
    return runs


MATRIX = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def video_trak(sizes, keys, durs, sps, pps, width, height, offset):
    total = sum(durs)
    avcc = box(b"avcC", bytes([1]) + sps[1:4] + b"\xff\xe1",
               struct.pack(">H", len(sps)), sps,
               b"\1", struct.pack(">H", len(pps)), pps)
    avc1 = box(b"avc1", bytes(6), struct.pack(">H", 1), bytes(16),
               struct.pack(">HH", width, height), u32(0x480000, 0x480000, 0),
               struct.pack(">H", 1), bytes(32), struct.pack(">Hh", 24, -1), avcc)
    stts, stsc, stsz, stco = stbl_common(sizes, run_lengths(durs), offset)
    stbl = box(b"stbl", full(b"stsd", 0, u32(1), avc1), stts,
               full(b"stss", 0, u32(len(keys), *keys)), stsc, stsz, stco)
    minf = box(b"minf", full(b"vmhd", 1, bytes(8)),
               box(b"dinf", full(b"dref", 0, u32(1), full(b"url ", 1))), stbl)
    mdia = box(b"mdia", full(b"mdhd", 0, u32(0, 0, CLOCK, total, 0x55C40000)),
               full(b"hdlr", 0, u32(0), b"vide", bytes(12), b"video\0"), minf)
    return box(b"trak", full(b"tkhd", 3, u32(0, 0, 1, 0, total, 0, 0, 0, 0), MATRIX,
                             u32(width << 16, height << 16)), mdia)


def audio_trak(sizes, delay, offset):
    """AAC LC 48 kHz stereo; delay is in movie (90 kHz) units."""
    media = len(sizes) * AAC_FRAME
    shown = media * CLOCK // AUDIO_RATE
    asc = bytes([0x11, 0x90])  # AAC LC, 48 kHz, 2 channels
    dcd = descriptor(4, bytes([0x40, 0x15]) + bytes(3) + u32(0, 0) + descriptor(5, asc))
    esd = descriptor(3, bytes(3) + dcd + descriptor(6, b"\2"))
    mp4a = box(b"mp4a", bytes(6), struct.pack(">H", 1), bytes(8),
               struct.pack(">HHHH", 2, 16, 0, 0), u32(AUDIO_RATE << 16),
               full(b"esds", 0, esd))
    stts, stsc, stsz, stco = stbl_common(sizes, [[len(sizes), AAC_FRAME]], offset)
    stbl = box(b"stbl", full(b"stsd", 0, u32(1), mp4a), stts, stsc, stsz, stco)
    minf = box(b"minf", full(b"smhd", 0, bytes(4)),
               box(b"dinf", full(b"dref", 0, u32(1), full(b"url ", 1))), stbl)
    mdia = box(b"mdia", full(b"mdhd", 0, u32(0, 0, AUDIO_RATE, media, 0x55C40000)),
               full(b"hdlr", 0, u32(0), b"soun", bytes(12), b"sound\0"), minf)
    edits = []
    if delay > 0:
        edits.append(u32(delay, 0xFFFFFFFF, 0x10000))  # empty edit
    edits.append(u32(shown, 0, 0x10000))
    edts = box(b"edts", full(b"elst", 0, u32(len(edits)), *edits))
    tkhd = full(b"tkhd", 3, u32(0, 0, 2, 0, delay + shown, 0, 0, 0),
                struct.pack(">HH", 0x0100, 0), MATRIX, u32(0, 0))
    return box(b"trak", tkhd, edts, mdia), delay + shown


def build_moov(video, audio, offsets):
    vtrak = video_trak(*video, offsets[0])
    total = sum(video[2])
    traks = [vtrak]
    if audio:
        atrak, alen = audio_trak(*audio, offsets[1])
        traks.append(atrak)
        total = max(total, alen)
    mvhd = full(b"mvhd", 0, u32(0, 0, CLOCK, total, 0x10000, 0x01000000, 0, 0),
                MATRIX, bytes(24), u32(len(traks) + 1))
    return box(b"moov", mvhd, *traks)


def convert(src, dst):
    with open(src, "rb") as f:
        data = f.read()
    video_pid, audio_pid = find_pids(data)
    samples, times, keys = [], [], []
    sps = pps = None
    for pts, es in pictures(data, video_pid)[:-1]:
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

    # Audio inside the video's span, aligned by PTS.
    audio, asamples = None, []
    t0 = times[0]
    if audio_pid is not None and t0 is not None:
        end = t0 + sum(durs)
        frames = [(t, a) for t, a in adts_frames(pictures(data, audio_pid))
                  if t is not None and t0 <= t and t + AAC_FRAME * CLOCK // AUDIO_RATE <= end]
        if frames:
            asamples = [a for _, a in frames]
            audio = ([len(a) for a in asamples], frames[0][0] - t0)

    ftyp = box(b"ftyp", b"isom", u32(0x200), b"isomiso2avc1mp41")
    video = (sizes, keys, durs, sps, pps, width, height)

    def moov(offsets):
        return build_moov(video, audio, offsets)

    head = len(ftyp) + len(moov((0, 0))) + 8
    offsets = (head, head + sum(sizes))
    part = dst + ".part"
    try:
        with open(part, "wb") as f:
            f.write(ftyp + moov(offsets)
                    + u32(sum(sizes) + sum(len(a) for a in asamples) + 8) + b"mdat")
            f.writelines(samples)
            f.writelines(asamples)
        os.replace(part, dst)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    print("%s: %dx%d, %d frames, %.2f s, %s" % (
        dst, width, height, len(samples), sum(durs) / CLOCK,
        "%d AAC frames" % len(asamples) if asamples else "no audio"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: ts2mp4.py IN.ts OUT.mp4")
    try:
        convert(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, IndexError) as e:
        sys.exit("ts2mp4: %s" % e)
