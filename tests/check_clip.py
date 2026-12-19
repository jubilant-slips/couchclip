#!/usr/bin/env python3
"""Measures flash-to-beep offsets in a clip from replay_av_test.

usage: check_clip.py CLIP MIN_SECONDS MAX_OFFSET_MS MIN_BEEPS [silent|notrack|ac3]
"""
import array
import json
import subprocess
import sys

clip, min_seconds, max_offset, min_beeps = sys.argv[1], *map(float, sys.argv[2:5])
mode = sys.argv[5] if len(sys.argv) > 5 else ""


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, check=True)
    if p.stderr.strip():
        sys.exit("FAIL decoder complained: " + p.stderr.decode()[:600])
    return p.stdout


def onsets(levels, times, threshold):
    return [t for a, b, t in zip(levels, levels[1:], times[1:]) if a < threshold <= b]


info = json.loads(run("ffprobe", "-v", "warning", "-show_streams", "-show_format", "-of", "json", clip))
codecs = [s["codec_name"] for s in info["streams"]]
assert codecs == (["h264"] if mode == "notrack" else ["h264", "ac3" if mode == "ac3" else "aac"]), codecs
seconds = float(info["format"]["duration"])
assert seconds >= min_seconds, "clip is only %.2f s" % seconds

pts = [float(x.strip(",")) for x in run("ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                             "frame=pts_time", "-of", "csv=p=0", clip).decode().split()]
gray = run("ffmpeg", "-v", "error", "-i", clip, "-map", "0:v", "-fps_mode", "passthrough",
           "-vf", "scale=2:2", "-pix_fmt", "gray", "-f", "rawvideo", "-")[::4]
assert len(gray) == len(pts), (len(gray), len(pts))
flashes = onsets(gray, pts, 128)
print("%s: %.2f s, %s, %d flashes" % (clip, seconds, "+".join(codecs), len(flashes)), end="")
if mode == "notrack":
    print("\nPASS")
    sys.exit()

pcm = array.array("h", run("ffmpeg", "-v", "error", "-i", clip, "-map", "0:a", "-ac", "1", "-ar", "48000",
                           "-af", "aresample=async=1:first_pts=0", "-f", "s16le", "-"))
step = 48  # 1 ms
loud = [max(map(abs, pcm[i:i + step])) for i in range(0, len(pcm), step)]
starts = [i / 1000 for i, v in enumerate(loud) if v > 3000 and max(loud[max(0, i - 200):i] or [0]) <= 3000]
if mode == "silent":
    assert not starts and abs(len(pcm) / 48000 - seconds) < 0.2
    print(", silent track\nPASS")
    sys.exit()

offsets = [1000 * (min(starts, key=lambda b: abs(b - f)) - f) for f in flashes[1:]]
offsets = [o for o in offsets if abs(o) < 900]
print(", %d beeps, sound minus picture (ms): %s" % (len(starts), " ".join("%+.0f" % o for o in offsets)))
assert len(offsets) >= min_beeps, "too few beeps"
assert max(map(abs, offsets)) <= max_offset, "out of sync"
print("PASS")
