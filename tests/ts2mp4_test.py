#!/usr/bin/env python3
"""ts2mp4.py on the parts of a recording: run in tests/Dockerfile (tests/run.sh does)."""
import os
import subprocess
import sys
import tempfile

T = tempfile.mkdtemp()
CODECS = {"aac": "-c:a aac -ac 2", "ac3": "-c:a ac3 -b:a 192k -ac 2", "silent": "-an"}


def record(name, sound):
    """12 s in short segments, with noise so that they have the size of real ones."""
    d = os.path.join(T, name)
    os.mkdir(d)
    subprocess.run("ffmpeg -v error -f lavfi -i testsrc2=s=640x360:r=30:d=12,noise=alls=40:allf=t "
                   "-f lavfi -i sine=d=12:r=48000 -c:v libx264 -preset ultrafast -g 20 -bf 0 -pix_fmt yuv420p "
                   "-b:v 16M -minrate 16M -maxrate 16M -bufsize 4M %s "
                   "-f segment -segment_time 1 -segment_format mpegts %s/seg%%03d.ts" % (sound, d), shell=True, check=True)
    return [os.path.join(d, n) for n in sorted(os.listdir(d))]


def peak_of(*args):
    """The most memory that Python took to run this, in bytes."""
    # Started from a small process: a child's peak begins at the size of its parent.
    code = ("import resource, subprocess, sys; subprocess.run(sys.argv[1:], check=True, stdout=subprocess.DEVNULL); "
            "print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)")
    return int(subprocess.check_output([sys.executable, "-c", code, sys.executable, *args])) * 1024


def remux(*paths):
    """The MP4, and the most memory it took."""
    out = os.path.join(T, "out.mp4")
    peak = peak_of("tools/ts2mp4.py", *paths, out)
    with open(out, "rb") as f:
        return f.read(), peak


def write(name, data):
    path = os.path.join(T, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


python = peak_of("-c", "import os, re, struct")
for name, sound in CODECS.items():
    parts = record(name, sound)
    data = [open(p, "rb").read() for p in parts]
    # The newest segment is cut wherever the recorder was, also inside a packet.
    data[-1] = data[-1][:len(data[-1]) // 2 + 77]
    last = write("last.ts", data[-1])
    whole = write("whole.ts", b"".join(data))

    want, _ = remux(whole)
    got, peak = remux(*parts[:-1], last)
    assert len(want) > 10 << 20, len(want)
    assert got == want, name

    # Pictures that go on in the next file.
    size = os.path.getsize(whole)
    at = [0, 188 * (size // 188 // 3), 188 * (size // 188 // 3 * 2 + 1), size]
    joined = b"".join(data)
    assert remux(*[write("cut%d.ts" % i, joined[a:b]) for i, (a, b) in enumerate(zip(at, at[1:]))])[0] == want, name

    # The buffer is in memory too, so a save must not hold the recording several times.
    assert peak - python < 2 * size, (name, peak - python, size)

bad = subprocess.run([sys.executable, "tools/ts2mp4.py", write("empty.ts", b""), os.path.join(T, "bad.mp4")],
                     stderr=subprocess.PIPE)
assert bad.returncode and b"no H.264 stream" in bad.stderr and not os.path.exists(os.path.join(T, "bad.mp4"))
print("ok   ts2mp4: parts give the same clip as one file, in less memory")
