#!/usr/bin/env python3
"""Remux MPEG-TS (H.264, optionally with AAC or AC-3 sound) into a faststart MP4.

usage: ts2mp4.py IN.ts [IN.ts ...] OUT.mp4

Several inputs are the parts of one recording, in order. Only one of them is in
memory at a time, next to the pictures and sound taken out of them.

Runs on the TV (python3 standard library only), because the TV's tsdemux does
not link to h264parse ! mp4mux. Nothing is re-encoded. Handles what rvenc
writes: one PES packet per picture, no B-frames, SPS/PPS before every keyframe.
Frame timing comes from the PTS. Pictures before the first keyframe are dropped,
and so is the last one, which may be cut short by the freeze. Sound is trimmed
to the pictures that are left and keeps its exact offset to them.
Exits non-zero on failure and leaves no partial output.
"""
import os
import re
import struct
import sys

CLOCK = 90000  # PTS units per second
AUDIO_RATE = 48000
AAC_SAMPLES = 1024  # per AAC frame
AC3_SAMPLES = 1536  # per AC-3 frame
AC3_KBPS = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320,
            384, 448, 512, 576, 640)


def packets(paths):
    """Yields (pid, payload_unit_start, payload) for each whole TS packet of these files."""
    for path in paths:
        with open(path, "rb") as f:
            data = f.read()
        yield from packets_in(data)


def packets_in(data):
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


def is_ac3(stream_type, descriptors):
    """AC-3 has its own stream type in ATSC; DVB marks it with a descriptor."""
    i = 0
    while stream_type == 0x06 and i + 2 <= len(descriptors):
        tag, size = descriptors[i], descriptors[i + 1]
        if tag == 0x6A or (tag == 0x05 and descriptors[i + 2:i + 6] == b"AC-3"):
            return True
        i += 2 + size
    return stream_type == 0x81


def find_pids(paths):
    """Returns (video pid, audio pid or None, whether it is AAC) from the program tables."""
    pmt_pid = None
    for pid, start, p in packets(paths):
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
            aac = False
            i = 12 + ((s[10] & 0x0F) << 8 | s[11])
            while i + 5 <= end:
                es_pid = (s[i + 1] & 0x1F) << 8 | s[i + 2]
                size = (s[i + 3] & 0x0F) << 8 | s[i + 4]
                if s[i] == 0x1B:  # H.264
                    video = video or es_pid
                elif not audio and (s[i] == 0x0F or is_ac3(s[i], s[i + 5:i + 5 + size])):
                    audio, aac = es_pid, s[i] == 0x0F
                i += 5 + size
            if video:
                return video, audio, aac
    raise ValueError("no H.264 stream found")


def pes_packets(paths, wanted):
    """Yields (pts or None, payload) for each PES packet. One may go on in the next file."""
    pts, cur = None, None
    for pid, start, p in packets(paths):
        if pid != wanted:
            continue
        if start:
            if cur is not None:
                yield pts, cur
            if p[:3] != b"\0\0\1":
                cur = None
                continue
            pts = None
            if p[7] & 0x80:
                b = p[9:14]
                pts = ((b[0] >> 1 & 7) << 30 | b[1] << 22 | (b[2] >> 1) << 15
                       | b[3] << 7 | b[4] >> 1)
            cur = bytearray(p[9 + p[8]:])
        elif cur is not None:
            cur += p
    if cur is not None:
        yield pts, cur


def all_but_last(items):
    held = None
    for item in items:
        if held is not None:
            yield held
        held = item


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


def ac3_frames(paths, pid):
    """Returns [(pts, frame)] for every complete AC-3 frame."""
    out = []
    for pts, es in pes_packets(paths, pid):
        i = 0
        while pts is not None and i + 8 <= len(es) and es[i:i + 2] == b"\x0b\x77":
            code = es[i + 4] & 0x3F
            if es[i + 4] >> 6 or code >> 1 >= len(AC3_KBPS):
                raise ValueError("only 48 kHz AC-3 sound is supported")
            size = AC3_KBPS[code >> 1] * 4
            if i + size > len(es):
                break  # cut short by the freeze
            out.append((pts, bytes(es[i:i + size])))
            pts += AC3_SAMPLES * CLOCK // AUDIO_RATE
            i += size
    return out


def aac_frames(paths, pid):
    """Returns [(pts, frame)] for every complete AAC frame, and the decoder's settings."""
    out, config = [], None
    for pts, es in pes_packets(paths, pid):
        i = 0
        while pts is not None and i + 7 <= len(es) and es[i] == 0xFF and es[i + 1] & 0xF6 == 0xF0:
            size = (es[i + 3] & 3) << 11 | es[i + 4] << 3 | es[i + 5] >> 5
            header = 7 if es[i + 1] & 1 else 9
            if size <= header or i + size > len(es):
                break  # cut short by the freeze
            kind, rate = (es[i + 2] >> 6) + 1, es[i + 2] >> 2 & 15
            if rate != 3:
                raise ValueError("only 48 kHz AAC sound is supported")
            channels = (es[i + 2] & 1) << 2 | es[i + 3] >> 6
            config = config or (channels, struct.pack(">H", kind << 11 | rate << 7 | channels << 3))
            out.append((pts, bytes(es[i + header:i + size])))
            pts += AAC_SAMPLES * CLOCK // AUDIO_RATE
            i += size
    return out, config


def u32(*v):
    return struct.pack(">%dI" % len(v), *v)


def box(kind, *parts):
    body = b"".join(parts)
    return u32(len(body) + 8) + kind + body


def full(kind, flags, *parts):
    return box(kind, u32(flags), *parts)


def sample_tables(stsd, sizes, durs, keys, chunks):
    """The stbl box. chunks is [(file offset, number of samples)]."""
    runs = []
    for d in durs:
        if runs and runs[-1][1] == d:
            runs[-1][0] += 1
        else:
            runs.append([1, d])
    per_chunk = []
    for i, (_, n) in enumerate(chunks):
        if not per_chunk or per_chunk[-1][1] != n:
            per_chunk.append((i + 1, n, 1))
    return box(b"stbl",
               full(b"stsd", 0, u32(1), stsd),
               full(b"stts", 0, u32(len(runs)), *[u32(*r) for r in runs]),
               full(b"stss", 0, u32(len(keys), *keys)) if keys else b"",
               full(b"stsc", 0, u32(len(per_chunk)), *[u32(*c) for c in per_chunk]),
               full(b"stsz", 0, u32(0, len(sizes), *sizes)),
               full(b"stco", 0, u32(len(chunks), *[c[0] for c in chunks])))


def track(number, handler, header, stbl, rate, length, total, volume=0, size=(0, 0), edits=b""):
    """length is in units of rate, total in units of CLOCK."""
    matrix = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    minf = box(b"minf", header,
               box(b"dinf", full(b"dref", 0, u32(1), full(b"url ", 1))), stbl)
    mdia = box(b"mdia", full(b"mdhd", 0, u32(0, 0, rate, length, 0x55C40000)),
               full(b"hdlr", 0, u32(0), handler, bytes(12), b"couchclip\0"), minf)
    tkhd = full(b"tkhd", 3, u32(0, 0, number, 0, total, 0, 0, 0, volume << 16), matrix,
                u32(size[0] << 16, size[1] << 16))
    return box(b"trak", tkhd, edits, mdia)


def video_track(sizes, durs, keys, chunks, sps, pps):
    width, height = picture_size(sps)
    avcc = box(b"avcC", bytes([1]) + sps[1:4] + b"\xff\xe1",
               struct.pack(">H", len(sps)), sps,
               b"\1", struct.pack(">H", len(pps)), pps)
    avc1 = box(b"avc1", bytes(6), struct.pack(">H", 1), bytes(16),
               struct.pack(">HH", width, height), u32(0x480000, 0x480000, 0),
               struct.pack(">H", 1), bytes(32), struct.pack(">Hh", 24, -1), avcc)
    total = sum(durs)
    return track(1, b"vide", full(b"vmhd", 1, bytes(8)),
                 sample_tables(avc1, sizes, durs, keys, chunks),
                 CLOCK, total, total, size=(width, height))


def aac_entry(config):
    channels, settings = config

    def descriptor(tag, body):
        return bytes([tag, len(body)]) + body
    decoder = descriptor(4, b"\x40\x15" + bytes(11) + descriptor(5, settings))
    return box(b"mp4a", bytes(6), struct.pack(">H", 1), bytes(8),
               struct.pack(">HHI", channels, 16, 0), u32(AUDIO_RATE << 16),
               full(b"esds", 0, descriptor(3, bytes(3) + decoder + descriptor(6, b"\2"))))


def ac3_entry(frame):
    bits = int.from_bytes(frame[4:8], "big")
    bsid, bsmod, acmod = bits >> 19 & 0x1F, bits >> 16 & 7, bits >> 13 & 7
    skip = 2 * ((acmod & 1 and acmod != 1) + bool(acmod & 4) + (acmod == 2))
    lfe = bits >> (12 - skip) & 1
    dac3 = bsid << 17 | bsmod << 14 | acmod << 11 | lfe << 10 | (frame[4] & 0x3F) >> 1 << 5
    channels = (2, 1, 2, 3, 3, 4, 4, 5)[acmod] + lfe
    return box(b"ac-3", bytes(6), struct.pack(">H", 1), bytes(8),
               struct.pack(">HHI", channels, 16, 0), u32(AUDIO_RATE << 16),
               box(b"dac3", dac3.to_bytes(3, "big")))


def audio_track(sizes, durs, chunks, entry, delay):
    """delay is how long after the first picture the sound starts, in CLOCK."""
    length = sum(durs)
    total = length * CLOCK // AUDIO_RATE
    edits = box(b"edts", full(b"elst", 0, u32(2), u32(delay, 0xFFFFFFFF, 0x10000),
                              u32(total, 0, 0x10000))) if delay else b""
    return track(2, b"soun", full(b"smhd", 0, u32(0)),
                 sample_tables(entry, sizes, durs, [], chunks),
                 AUDIO_RATE, length, delay + total, volume=0x100, edits=edits)


def build_moov(total, tracks):
    matrix = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    mvhd = full(b"mvhd", 0, u32(0, 0, CLOCK, total, 0x10000, 0x01000000, 0, 0),
                matrix, bytes(24), u32(len(tracks) + 1))
    return box(b"moov", mvhd, *tracks)


def interleave(tracks):
    """Orders samples in the file so that a player never has to seek.

    tracks is [(samples, start times)]. Returns the samples in file order and,
    per track, its chunks as [(offset from the first sample, number of samples)].
    """
    out, chunks, pos, next_up = [], [[] for _ in tracks], 0, [0] * len(tracks)
    until = CLOCK
    while any(i < len(t[0]) for i, t in zip(next_up, tracks)):
        for k, (samples, starts) in enumerate(tracks):
            first = i = next_up[k]
            while i < len(samples) and starts[i] < until:
                i += 1
            if i > first:
                chunks[k].append((pos, i - first))
                out += samples[first:i]
                pos += sum(map(len, samples[first:i]))
                next_up[k] = i
        until += CLOCK
    return out, chunks


def starts_of(durs):
    out, t = [], 0
    for d in durs:
        out.append(t)
        t += d
    return out


def convert(paths, dst):
    video_pid, audio_pid, aac = find_pids(paths)
    samples, times, keys = [], [], []
    sps = pps = None
    for pts, es in all_but_last(pes_packets(paths, video_pid)):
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

    durs = durations(times)
    total = sum(durs)
    tracks = [(samples, starts_of(durs))]

    sound, sound_durs, delay, entry = [], [], 0, b""
    if audio_pid is not None and times[0] is not None:
        frames, config = aac_frames(paths, audio_pid) if aac else (ac3_frames(paths, audio_pid), None)
        per_frame = AAC_SAMPLES if aac else AC3_SAMPLES
        kept = [(pts - times[0], frame) for pts, frame in frames
                if 0 <= pts - times[0] < total]
        if kept:
            at = [t for t, _ in kept]
            sound = [frame for _, frame in kept]
            delay = at[0]
            entry = aac_entry(config) if aac else ac3_entry(sound[0])
            # Back-to-back frames, unless the timestamps show a real gap.
            for a, b in zip(at, at[1:]):
                step = round((b - a) * AUDIO_RATE / CLOCK)
                sound_durs.append(step if step > per_frame + 8 else per_frame)
            sound_durs.append(per_frame)
            tracks.append((sound, at))

    ordered, chunks = interleave(tracks)
    ftyp = box(b"ftyp", b"isom", u32(0x200), b"isomiso2avc1mp41")

    def moov(offset):
        at = [[(offset + pos, n) for pos, n in c] for c in chunks]
        boxes = [video_track([len(x) for x in samples], durs, keys, at[0], sps, pps)]
        if sound:
            boxes.append(audio_track([len(x) for x in sound], sound_durs, at[1], entry, delay))
        return build_moov(total, boxes)

    offset = len(ftyp) + len(moov(0)) + 8
    part = dst + ".part"
    try:
        with open(part, "wb") as f:
            f.write(ftyp + moov(offset) + u32(sum(map(len, ordered)) + 8) + b"mdat")
            f.writelines(ordered)
            # Or a power cut soon after could leave an empty file under the final name.
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, dst)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    print("%s: %dx%d, %d frames, %.2f s, %s" % (
        (dst,) + picture_size(sps) + (len(samples), total / CLOCK,
        "%.2f s of %s sound" % (sum(sound_durs) / AUDIO_RATE, "AAC" if aac else "AC-3") if sound else "no sound")))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: ts2mp4.py IN.ts [IN.ts ...] OUT.mp4")
    try:
        convert(sys.argv[1:-1], sys.argv[-1])
    except (OSError, ValueError, IndexError) as e:
        sys.exit("ts2mp4: %s" % e)
