"""Cut the last seconds out of a clip written by ts2mp4.py, without copying it.

The sound and pictures of the last N seconds are one stretch at the end of the
file, so a shorter clip is a new header followed by that stretch. A cut starts at
a keyframe, so it can be a little longer than asked.
"""
import os
import struct
from functools import lru_cache


def u32(*v):
    return struct.pack(">%dI" % len(v), *v)


def ints(body, at, n):
    return struct.unpack_from(">%dI" % n, body, at)


def box(kind, body):
    return u32(len(body) + 8) + kind + body


def children(body):
    at = 0
    while at + 8 <= len(body):
        size = ints(body, at, 1)[0]
        if size < 8:
            raise ValueError("unexpected box")
        yield body[at + 4:at + 8], body[at + 8:at + size]
        at += size


def child(body, *path):
    for kind in path:
        body = next((b for k, b in children(body) if k == kind), None)
        if body is None:
            return None
    return body


def rebuild(body, change):
    """The same boxes, with change = {kind: new body, or a function of the old one}."""
    return b"".join(box(k, (change[k](b) if callable(change[k]) else change[k]) if k in change else b)
                    for k, b in children(body))


def patch(at, value):
    return lambda body: body[:at] + u32(value) + body[at + 4:]


def rows(body, width):
    n = ints(body, 4, 1)[0]
    v = ints(body, 8, n * width)
    return [v[i:i + width] for i in range(0, len(v), width)]


def runs(values):
    out = []
    for v in values:
        if out and out[-1][1] == v:
            out[-1][0] += 1
        else:
            out.append([1, v])
    return out


class Track:
    def __init__(self, trak):
        self.trak = trak
        stbl = child(trak, b"mdia", b"minf", b"stbl")
        self.rate = ints(child(trak, b"mdia", b"mdhd"), 12, 1)[0]
        self.durs = [d for n, d in rows(child(stbl, b"stts"), 2) for _ in range(n)]
        sizes = child(stbl, b"stsz")
        self.sizes = list(ints(sizes, 12, ints(sizes, 8, 1)[0]))
        keys = child(stbl, b"stss")
        self.keys = [k - 1 for k, in rows(keys, 1)] if keys else None
        offsets = [o for o, in rows(child(stbl, b"stco"), 1)]
        counts = []
        per = rows(child(stbl, b"stsc"), 3)
        for i, (first, n, _) in enumerate(per):
            until = per[i + 1][0] if i + 1 < len(per) else len(offsets) + 1
            counts += [n] * (until - first)
        self.chunks = list(zip(offsets, counts))
        elst = child(trak, b"edts", b"elst")
        edits = rows(elst, 3) if elst else []
        self.delay = edits[0][0] if edits and edits[0][1] == 0xFFFFFFFF else 0

    def starts(self):
        out, t = [], 0
        for d in self.durs:
            out.append(t)
            t += d
        return out

    def drop(self, n):
        """Leave out the first n samples."""
        chunks, left, i = [], n, 0
        for offset, count in self.chunks:
            skip = min(left, count)
            left -= skip
            if count > skip:
                chunks.append((offset + sum(self.sizes[i:i + skip]), count - skip))
            i += count
        self.chunks = chunks
        self.sizes, self.durs = self.sizes[n:], self.durs[n:]
        if self.keys is not None:
            self.keys = [k - n for k in self.keys if k >= n]

    def build(self, move, movie_rate):
        length = sum(self.durs)
        total = length * movie_rate // self.rate
        per = []
        for i, (_, n) in enumerate(self.chunks):
            if not per or per[-1][1] != n:
                per.append((i + 1, n, 1))
        stts = runs(self.durs)
        tables = {
            b"stts": u32(0, len(stts), *[v for r in stts for v in r]),
            b"stsc": u32(0, len(per), *[v for p in per for v in p]),
            b"stsz": u32(0, 0, len(self.sizes), *self.sizes),
            b"stco": u32(0, len(self.chunks), *[o + move for o, _ in self.chunks]),
        }
        if self.keys is not None:
            tables[b"stss"] = u32(0, len(self.keys), *[k + 1 for k in self.keys])
        out = b""
        for kind, body in children(self.trak):
            if kind == b"tkhd":
                out += box(kind, patch(20, self.delay + total)(body))
                if self.delay:
                    out += box(b"edts", box(b"elst", u32(0, 2, self.delay, 0xFFFFFFFF, 0x10000,
                                                         total, 0, 0x10000)))
            elif kind == b"mdia":
                out += box(kind, rebuild(body, {
                    b"mdhd": patch(16, length),
                    b"minf": lambda b: rebuild(b, {b"stbl": lambda s: rebuild(s, tables)})}))
            elif kind != b"edts":
                out += box(kind, body)
        return out


def silent(path):
    """Whether the sound of a clip is only silence, which takes AAC a few bytes per packet.

    AC-3 packets all have the same size, so there it cannot tell, and says no."""
    with open(path, "rb") as f:
        size, kind = struct.unpack(">I4s", f.read(8))
        while kind != b"moov":
            if size < 8:
                raise ValueError("unexpected box")
            f.seek(size - 8, os.SEEK_CUR)
            size, kind = struct.unpack(">I4s", f.read(8))
        moov = f.read(size - 8)
    for kind, body in children(moov):
        if kind == b"trak" and b"mp4a" in child(body, b"mdia", b"minf", b"stbl", b"stsd"):
            sizes = Track(body).sizes
            return sum(s > 64 for s in sizes) * 100 <= len(sizes)
    return False


@lru_cache(maxsize=8)
def cut(path, seconds):
    """(header, offset): the clip is header, then the file from offset on."""
    boxes, at = {}, 0
    with open(path, "rb") as f:
        while b"mdat" not in boxes:
            size, kind = struct.unpack(">I4s", f.read(8))
            boxes[kind] = b"" if kind == b"mdat" else f.read(size - 8)
    moov = boxes[b"moov"]
    rate = ints(child(moov, b"mvhd"), 12, 1)[0]
    tracks = [Track(b) for k, b in children(moov) if k == b"trak"]
    video = tracks[0]
    starts = video.starts()
    latest = sum(video.durs) - seconds * video.rate
    first = max([k for k in video.keys if starts[k] <= latest], default=0)
    if not first:
        return b"", 0  # all of it
    begin = starts[first] * rate // video.rate
    video.drop(first)
    for t in tracks[1:]:
        at = [t.delay + s * rate // t.rate for s in t.starts()]
        kept = next((i for i, s in enumerate(at) if s >= begin), None)
        if kept is None:
            tracks.remove(t)
            continue
        t.drop(kept)
        t.delay = at[kept] - begin
    offset = min(t.chunks[0][0] for t in tracks)
    total = sum(video.durs) * rate // video.rate

    def header(move):
        new = box(b"mvhd", patch(16, total)(child(moov, b"mvhd")))
        new += b"".join(box(b"trak", t.build(move, rate)) for t in tracks)
        return (box(b"ftyp", boxes[b"ftyp"]) + box(b"moov", new)
                + u32(os.path.getsize(path) - offset + 8) + b"mdat")
    return header(len(header(0)) - offset), offset
