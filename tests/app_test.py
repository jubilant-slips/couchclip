#!/usr/bin/env python3
"""The clip server against a recorded buffer: run in tests/Dockerfile."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time

T = tempfile.mkdtemp()
RING, CLIPS = T + "/ring", T + "/clips"
os.mkdir(RING)
os.mkdir(CLIPS)
PORT = 8095
env = dict(os.environ, TVREPLAY_DIR=RING, TVREPLAY_CLIPS=CLIPS, TVREPLAY_SAVE="tools/tvreplay-save.sh")


def call(method, path, body=None, headers=None, host="127.0.0.1"):
    c = http.client.HTTPConnection(host, PORT, timeout=30)
    h = {"Origin": "file://"} if method == "POST" else {}
    h.update(headers or {})
    c.request(method, path, None if body is None else json.dumps(body), h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


def api(name, body=None, want=200, **kw):
    r, data = call("POST", "/api/" + name, body or {}, **kw)
    assert r.status == want, (name, r.status, data)
    return json.loads(data)


def probe(path):
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]))


def clips():
    return sorted(n for n in os.listdir(CLIPS) if n.endswith(".mp4"))


# 70 s of picture and sound in 2 s segments, dated as the recorder would leave them.
subprocess.run("ffmpeg -v error -f lavfi -i testsrc2=s=320x180:r=30:d=70 -f lavfi -i sine=d=70:r=48000 "
               "-c:v libx264 -preset ultrafast -g 20 -bf 0 -pix_fmt yuv420p -c:a ac3 -ac 2 "
               "-f segment -segment_time 2 -segment_format mpegts %s/seg%%06d.ts" % RING, shell=True, check=True)
segs = sorted(os.listdir(RING))


def touch(age=0):
    now = time.time() - age
    for i, name in enumerate(reversed(segs)):
        os.utime(os.path.join(RING, name), (now - 2 * i,) * 2)


server = subprocess.Popen([sys.executable, "app/server.py"], env=env)
try:
    for _ in range(50):
        try:
            call("GET", "/")
            break
        except OSError:
            time.sleep(0.1)

    touch(age=60)
    assert api("press", want=409)["error"] == "off"

    touch()
    p = api("press")
    token = p["token"]
    assert p["url"].endswith(":8095/c/" + token) and len(p["url"]) < 78, p
    # A phone that is quicker than the clip waits for it.
    r, data = call("GET", "/c/%s/status" % token)
    assert json.loads(data) == {"ready": False, "saving": True}, data
    assert call("GET", "/c/%s/video.mp4" % token)[0].status == 404

    c = api("clip", {"token": token, "seconds": 30})
    assert c["ready"] and not c["opened"] and 29 <= c["duration"] <= 33, c
    first = clips()
    assert len(first) == 1 and abs(probe(CLIPS + "/" + first[0]) - c["duration"]) < 0.2

    # Another length replaces it, under the same link.
    c = api("clip", {"token": token, "seconds": 60})
    assert 59 <= c["duration"] <= 63 and len(clips()) == 1 and clips() != first, (c, clips())
    assert api("clip", {"token": token, "seconds": 7}, want=409)["error"] == "length"
    path = CLIPS + "/" + clips()[0]
    whole = open(path, "rb").read()

    assert b"<video" in call("GET", "/c/" + token)[1]
    assert json.loads(call("GET", "/c/%s/status" % token)[1])["ready"]
    assert api("status", {"token": token})["opened"]
    r, data = call("GET", "/c/%s/video.mp4?1" % token)
    assert r.status == 200 and data == whole and r.getheader("Accept-Ranges") == "bytes"
    for spec, want in (("0-1", whole[:2]), ("100-", whole[100:]), ("-50", whole[-50:])):
        r, data = call("GET", "/c/%s/video.mp4" % token, headers={"Range": "bytes=" + spec})
        assert r.status == 206 and data == want, spec
    assert call("GET", "/c/%s/video.mp4" % token, headers={"Range": "bytes=999999999-"})[0].status == 416
    r, data = call("GET", "/c/%s/download" % token)
    assert "attachment" in r.getheader("Content-Disposition") and data == whole

    # Only the app on the TV can save or delete.
    api("press", want=403, headers={"Origin": "http://example.com"})
    api("press", want=403, headers={"Host": "example.com:8095"})
    lan = subprocess.check_output(["hostname", "-I"], text=True).split()[0]
    api("delete", {"token": token}, want=403, host=lan, headers={"Host": "127.0.0.1:8095"})
    assert call("GET", "/c/%s/status" % token, host=lan)[0].status == 200
    for path_ in ("/", "/c/", "/c/AAAAAAAAAAAA", "/c/../server.py", "/c/%s/../.index.json" % token, "/api/status"):
        assert call("GET", path_)[0].status == 404, path_

    # A new press lets go of the last one; its clip stays.
    second = api("press")["token"]
    time.sleep(1)
    assert len([n for n in os.listdir(RING) if n.startswith("snap-")]) == 1
    assert api("clip", {"token": token, "seconds": 15}, want=409)["error"] == "gone"
    api("clip", {"token": second, "seconds": 15})
    assert len(clips()) == 2
    api("delete", {"token": second})
    assert clips() == [os.path.basename(path)] and not [n for n in os.listdir(RING) if n.startswith("snap-")]
    assert call("GET", "/c/" + second)[0].status == 404

    # Links outlive a restart.
    server.terminate()
    server.wait()
    server = subprocess.Popen([sys.executable, "app/server.py"], env=env)
    time.sleep(1)
    assert call("GET", "/c/%s/video.mp4" % token)[1] == whole
    print("ok   app server")
finally:
    server.terminate()
