#!/usr/bin/env python3
"""The clip server against a recorded buffer: run in tests/Dockerfile."""
import contextlib
import http.client
import json
import os
import re
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

T = tempfile.mkdtemp()
RING, CLIPS = T + "/ring", T + "/clips"
os.mkdir(RING)
os.mkdir(CLIPS)
PORT = 8095
env = dict(os.environ, COUCHCLIP_DIR=RING, COUCHCLIP_CLIPS=CLIPS, COUCHCLIP_SAVE="tools/couchclip-save.sh",
           COUCHCLIP_MAX_MB="50")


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
               "-c:v libx264 -preset ultrafast -g 20 -bf 0 -pix_fmt yuv420p -c:a aac -ac 2 "
               "-f segment -segment_time 2 -segment_format mpegts %s/seg%%06d.ts" % RING, shell=True, check=True)
segs = sorted(os.listdir(RING))


def touch(age=0):
    now = time.time() - age
    for i, name in enumerate(reversed(segs)):
        os.utime(os.path.join(RING, name), (now - 2 * i,) * 2)


def packets(path, stream):
    """[(time, hash)] of every packet: the cut may only leave some out, not change them."""
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", stream, "-show_packets",
                                   "-show_data_hash", "md5", "-show_entries", "packet=pts_time,data_hash",
                                   "-of", "csv=p=0", path], text=True)
    return [(float(a), b) for a, b in (line.split(",")[:2] for line in out.split())]


def save():
    touch()
    pressed = api("press")
    with open("app/appinfo.json") as f:  # by this the app knows that it is not an older server
        assert pressed["app"] == json.load(f)["id"]
    token = pressed["token"]
    for _ in range(100):
        state = api("status", {"token": token})
        if state["ready"] or state["error"]:
            return token, state
        time.sleep(0.1)
    raise AssertionError("not saved")


def fake(name, mb, age):
    with open(os.path.join(CLIPS, name), "wb") as f:
        f.write(b"\0\0\0\x08ftyp\0\0\0\x08moov" + struct.pack(">I", (mb << 20) - 16) + b"mdat")
        f.truncate(mb << 20)
    os.utime(os.path.join(CLIPS, name), (time.time() - age,) * 2)


def start():
    with open(T + "/server.err", "a") as err:
        server = subprocess.Popen([sys.executable, "app/server.py"], env=env, stderr=err)
    for _ in range(50):
        try:
            call("GET", "/")
            return server
        except OSError:
            time.sleep(0.1)
    raise AssertionError("no server")


# The limit follows the size of the TV's storage.
def tv_limit(disk_mb, apps_mb, count, mb=32):
    """Clips left, MB free after one more press on a TV with this storage."""
    import server as s
    from collections import namedtuple
    s.CLIPS, s.index, s.MAX_CLIPS = tempfile.mkdtemp(), {}, 0
    s.INDEX = s.CLIPS + "/.index.json"
    size = lambda: sum(e.stat().st_size for e in os.scandir(s.CLIPS) if e.name.endswith(".mp4")) >> 20
    free = lambda: disk_mb - apps_mb - size()
    real, s.shutil = s.shutil, namedtuple("shutil", "disk_usage")(
        lambda p: namedtuple("usage", "free")(max(0, free()) << 20))
    for i in range(count):
        name = "%s/replay-%04d.mp4" % (s.CLIPS, i)
        with open(name, "wb") as f:
            f.truncate(mb << 20)
        os.utime(name, (1000 + i,) * 2)
        s.make_room("replay-%04d.mp4" % i)
    left = sorted(n for n in os.listdir(s.CLIPS) if n.endswith(".mp4"))
    assert left and left[-1] == "replay-%04d.mp4" % (count - 1), "the newest must stay"
    assert len(left) == count or free() >= size() - mb, (free(), size())
    s.shutil = real
    return len(left), free()


sys.path.insert(0, "app")
from mp4cut import silent  # noqa: E402
for source, codec, want in (("anullsrc=r=48000:cl=stereo", "aac", True), ("anoisesrc=a=0.0005:r=48000", "aac", False),
                            ("anullsrc=r=48000:cl=stereo", "ac3", False), (None, None, False)):
    quiet = T + "/sound.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=5"]
                   + (["-f", "lavfi", "-i", source, "-c:a", codec] if source else [])
                   + ["-t", "5", "-c:v", "libx264", "-preset", "ultrafast", quiet], check=True)
    assert silent(quiet) is want, (source, codec)
with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
    sizes = {name: tv_limit(*a) for name, a in {
        "tiny": (600, 300, 40), "this TV": (5800, 2500, 120), "big": (16000, 4000, 300)}.items()}
print("     clips kept, MB free:", sizes)
assert sizes["tiny"][0] >= 4 and sizes["tiny"][1] >= 140 and sizes["this TV"][0] > 45 and sizes["big"][0] > 180, sizes

# Turning the TV off: the state counts, because some TVs say that it failed and go off.
import server as s
real = s.luna, s.shutil.which, s.time.sleep
s.shutil.which, s.time.sleep = lambda n: n, lambda t: None
for answer, state, want, calls in (
        ('{ "returnValue": true }', None, True, ["remoteKey"]),
        ('{"returnValue":false,"errorText":"no"}', "Active Standby", True, ["remoteKey", None]),
        ('{"returnValue":false,"errorText":"power is busy"}', None, True, ["remoteKey"]),
        ('{"returnValue":false,"errorText":"no"}', "Active", False, ["remoteKey", None, "localKey", None]),
        ("", "", False, ["remoteKey", None, "localKey", None])):
    asked = []

    def luna(uri, params, until):
        asked.append(params.get("reason"))
        return answer if uri.endswith("/powerOff") else '{ "state": "%s" }' % state if state else ""
    s.luna = luna
    with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
        assert s.turn_off() is want and asked == calls, (answer, state, asked)
s.luna, s.shutil.which, s.time.sleep = real

# Keeping the app loaded: again soon when the TV ended it, but not over and over.
def loads(lives, until, state="Active", closed_at=None):
    """When the app is loaded, in seconds, if the TV ends it lives(n) seconds after load n."""
    clock, at, ends = [1000.0], [], []
    there = lambda: bool(ends) and clock[0] < ends[-1]

    class Closed:
        shut = False

        def wait(self, seconds):
            before, clock[0] = clock[0], clock[0] + seconds
            if closed_at and before < 1000 + closed_at <= clock[0]:
                self.shut, ends[-1] = True, clock[0]
            return self.shut

        def clear(self):
            self.shut = False

    def luna(uri, params, until):
        clock[0] += 0.1
        if uri.endswith("/getPowerState"):
            answer = '{"state":"%s","returnValue":true}' % state
        elif uri.endswith("/running"):
            answer = json.dumps({"running": [{"id": "other", "webprocessid": ""}] + (
                [{"id": s.APP, "webprocessid": "77"}] if there() else []), "returnValue": True})
        else:
            assert params == {"id": s.APP, "preload": "full"} and not there(), "loaded twice"
            at.append(round(clock[0] - 1000))
            ends.append(clock[0] + lives(len(at)))
            answer = '{"returnValue":true}'
        assert not until(answer[:-1]) and until("\r\n" + answer + "\r\n")
        return "\r\n" + answer + "\r\n"

    from collections import namedtuple
    real = s.luna, s.time, s.card_closed, s.os.path.exists
    s.luna, s.card_closed = luna, Closed()
    s.time = namedtuple("time", "monotonic sleep")(lambda: clock[0], lambda t: clock.__setitem__(0, clock[0] + t))
    s.os.path.exists = lambda p: there() if p == "/proc/77" else real[3](p)
    try:
        app = s.Loaded()
        while clock[0] < 1000 + until:
            app.rest(app.look())
    finally:
        s.luna, s.time, s.card_closed, s.os.path.exists = real
    return at


assert loads(lambda n: 99999, 3600) == [0]
again = loads(lambda n: 300, 1500)  # now and then: back within seconds
assert len(again) == 5 and all(300 <= b - a <= 307 for a, b in zip(again, again[1:])), again
again = loads(lambda n: 15, 1800)  # all the time: at once, then after 10 s, 20 s and so on
gaps = [b - a - 15 for a, b in zip(again, again[1:])]
wanted = [0, 10, 20, 40, 80] + [120] * (len(gaps) - 5)
assert len(gaps) > 10 and all(0 <= gap - want < 8 for gap, want in zip(gaps, wanted)), gaps
again = loads(lambda n: 1, 1800)  # before it has even loaded
assert len(again) < 20, again
again = loads(lambda n: 99999, 600, closed_at=60)  # the card was used
assert len(again) == 2 and 60 <= again[1] <= 67, again
assert loads(lambda n: 1, 3600, state="Active Standby") == []

fake("replay-found.mp4", 1, 99999)  # saved without the server
# What a power cut can leave: clips that are empty, cut off or only zeros, in the index or
# not, and an empty key, which must not become a link that anyone can guess.
fake("replay-cut.mp4", 1, 99999)
os.truncate(CLIPS + "/replay-cut.mp4", 500000)
for name, data in (("replay-empty.mp4", b""), ("replay-short.mp4", b"\0\0"), ("replay-zeros.mp4", bytes(99999)), (".key", b"")):
    with open(os.path.join(CLIPS, name), "wb") as f:
        f.write(data)
fake("replay-stopped.mp4.part", 1, 99999)  # a save that did not end
with open(CLIPS + "/.index.json", "w") as f:
    json.dump({"A" * 14: {"file": "replay-empty.mp4", "saved": 1, "duration": 60, "size": 9, "sound": None}}, f)
server = start()
try:
    assert call("GET", "/r/")[0].status == 404 and call("GET", "/r//clips")[0].status == 404
    with open(CLIPS + "/.key") as f:
        assert re.match(r"[\w-]{16}$", f.read())
    assert stat.S_IMODE(os.stat(CLIPS + "/.key").st_mode) == 0o600
    assert call("GET", "/c/" + "A" * 14)[0].status == 404
    assert not os.path.exists(CLIPS + "/replay-stopped.mp4.part")
    for name in ("cut", "empty", "short", "zeros"):
        os.remove(CLIPS + "/replay-%s.mp4" % name)  # left alone by the server; the rest counts clips
    touch(60)
    assert api("press", want=409)["error"] == "off"
    touch()
    r = api("press")
    token = r["token"]
    # What the QR code can hold (app/qr.js).
    assert re.match(r"HTTP://[\d.]+:8095/C/[0-9A-Z]{14}$", r["url"]) and len(r["url"]) <= 47, r
    link = r["url"].split(":8095")[1]
    assert not api("status", {"token": token})["opened"]
    assert b"<video" in call("GET", link)[1]
    r = json.loads(call("GET", link + "/status")[1])  # the phone may be quicker than the TV
    key = r["key"]
    s = api("status", {"token": token})
    assert s["opened"] and s["error"] is None, s
    while not json.loads(call("GET", link + "/status")[1])["ready"]:
        time.sleep(0.1)
    assert not [n for n in os.listdir(RING) if n.startswith("snap-")], "the buffer is still held"

    def library():
        return json.loads(call("GET", "/r/%s/clips" % key)[1])

    def erase(tokens, key=key, want=200, **kw):
        r, data = call("POST", "/r/%s/delete" % key, {"tokens": tokens}, **kw)
        assert r.status == want, (r.status, data)

    both = library()["clips"]
    assert [c["sound"] for c in both] == ["aac", None]
    assert [c["silent"] for c in both] == [False, False]
    assert [c["token"] for c in both][0] == token and len(both) == 2 and 59 <= both[0]["duration"] <= 63, both
    path = os.path.join(CLIPS, [n for n in clips() if n != "replay-found.mp4"][0])
    whole = open(path, "rb").read()
    erase([both[1]["token"]])
    assert clips() == [os.path.basename(path)]

    # Shorter lengths: the same last pictures and sound, untouched and in step.
    full = {s: packets(path, s) for s in ("v", "a")}
    for seconds in (15, 30):
        r, data = call("GET", "/c/%s/video.mp4?s=%d" % (token, seconds))
        cut = T + "/cut.mp4"
        open(cut, "wb").write(data)
        assert r.status == 200 and seconds <= probe(cut) <= seconds + 2.5, probe(cut)
        shift = []
        for s in ("v", "a"):
            part = packets(cut, s)
            same = full[s][-len(part):]
            assert len(part) > seconds * 25 and [h for _, h in part] == [h for _, h in same], s
            shift += [b[0] - a[0] for a, b in zip(part, same)]
        assert max(shift) - min(shift) < 0.002, (min(shift), max(shift))
        assert not subprocess.run(["ffmpeg", "-v", "error", "-i", cut, "-f", "null", "-"],
                                  capture_output=True, check=True).stderr
        for spec, want in (("0-1", data[:2]), ("100-", data[100:]), ("-50", data[-50:]), ("9000-900000", data[9000:900001])):
            r, got = call("GET", "/c/%s/video.mp4?s=%d" % (token, seconds), headers={"Range": "bytes=" + spec})
            assert r.status == 206 and got == want, spec
    assert call("GET", "/c/%s/video.mp4?s=60" % token)[1] == whole
    assert call("GET", "/c/%s/video.mp4?s=7" % token)[1] == whole
    assert call("GET", "/c/%s/video.mp4" % token, headers={"Range": "bytes=999999999-"})[0].status == 416
    assert library()["clips"][0]["downloaded"] is None
    r, data = call("GET", "/c/%s/download?s=15" % token)
    assert re.search(r'attachment; filename="replay-\d+-\d+-15s.mp4"', r.getheader("Content-Disposition"))
    time.sleep(0.2)
    assert library()["clips"][0]["downloaded"] == 15

    lan = subprocess.check_output(["hostname", "-I"], text=True).split()[0]
    # What is on now, as a live stream: whole segments only, and every one plays on from the last.
    touch()
    room = "/r/%s/" % key
    assert b"live.m3u8" in call("GET", room + "live")[1]
    r, data = call("GET", room + "live.m3u8")
    data_before = data
    stream = data.decode().split("\n")
    listed = [l for l in stream if l.endswith(".ts")]
    lengths = [float(l[8:-1]) for l in stream if l.startswith("#EXTINF:")]
    assert r.getheader("Content-Type") == "application/vnd.apple.mpegurl" and listed == segs[2:-1], listed
    assert "#EXT-X-MEDIA-SEQUENCE:2" in stream and "#EXT-X-ENDLIST" not in stream, stream
    assert len(lengths) == len(listed) and all(1.9 < t < 2.8 for t in lengths), lengths
    r, data = call("GET", room + listed[0])
    assert r.getheader("Content-Type") == "video/mp2t" and data == open(os.path.join(RING, listed[0]), "rb").read()
    live = T + "/live.mp4"
    seen = subprocess.run(["ffmpeg", "-v", "error", "-live_start_index", "0", "-t", "50", "-i",
                           "http://127.0.0.1:%d%slive.m3u8" % (PORT, room), "-c", "copy", live], capture_output=True, text=True, timeout=60)
    assert not seen.stderr and 49 < probe(live) < 52, (seen.stderr, probe(live))
    steps = [b[0] - a[0] for a, b in zip(packets(live, "v"), packets(live, "v")[1:])]
    assert max(steps) < 0.04 and min(steps) > 0.03, (min(steps), max(steps))
    new = os.path.join(RING, "seg%06d.ts" % len(segs))
    open(new, "w").close()  # the next one has begun, but has nothing in it yet
    assert call("GET", room + "live.m3u8")[1] == data_before, "the stream must not shrink"
    os.remove(new)
    touch(60)  # the TV is off
    assert call("GET", room + "live.m3u8")[0].status == 404
    touch()
    for path_ in ("seg999999.ts", "seg000003.ts.mp4", "encoder.log", "../.key", ""):
        assert call("GET", room + path_)[0].status == 404, path_
    assert call("POST", "/r/%s/off" % ("x" * 16), host=lan)[0].status == 403
    assert call("GET", room + "off")[0].status == 404, "only a tap may turn it off, not a link"
    assert call("POST", room + "off", host=lan)[0].status == 500  # there is no TV here
    for path_ in ("live", "live.m3u8", listed[0]):
        assert call("GET", "/r/%s/%s" % ("x" * 16, path_))[0].status == 404, path_

    # Only the app on the TV can save, and only a phone with the key can list or delete.
    api("press", want=403, headers={"Origin": "http://example.com"})
    api("press", want=403, headers={"Host": "example.com:8095"})
    api("press", want=403, host=lan, headers={"Host": "127.0.0.1:8095"})
    erase([token], key="x" * 16, want=403, host=lan)
    assert call("GET", "/c/%s/status" % token, host=lan)[0].status == 200
    for path_ in ("/", "/c/", "/c/AAAAAAAAAAAA", "/c/../server.py", "/c/%s/../.key" % token, "/api/status",
                  "/r/", "/r/clips", "/r/%s/clips" % ("x" * 16), "/r/%s/../.key" % key):
        r, data = call("GET", path_)
        assert r.status == 404 and key.encode() not in data, path_
    for bad in (b"", b"[]", b"{}", b'{"tokens": 3}'):
        c = http.client.HTTPConnection("127.0.0.1", PORT)
        c.request("POST", "/r/%s/delete" % key, bad)
        assert c.getresponse().status == 400, bad

    # The same pages over HTTPS, for the share sheet, with a certificate that fits the address.
    for _ in range(50):
        secure = library()["secure"]
        if secure:
            break
        time.sleep(0.1)
    assert secure == "https://%s:8096" % lan, secure
    r, authority = call("GET", "/couchclip.crt", host=lan)
    assert r.status == 200 and authority.count(b"BEGIN CERTIFICATE") == 1 and b"PRIVATE" not in authority
    trusting = ssl.create_default_context(cadata=authority.decode())

    def tls(method, path, body=None, headers=None, context=trusting):
        c = http.client.HTTPSConnection(lan, 8096, timeout=30, context=context)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        return r, r.read()

    stuck = socket.create_connection((lan, 8096))  # says nothing: must not hold up the others
    assert tls("GET", "/r/" + key)[0].status == 200 and tls("GET", "/r/" + "x" * 16)[0].status == 404
    assert tls("GET", "/c/%s/video.mp4" % token)[1] == whole
    r, part = tls("GET", "/c/%s/video.mp4" % token, headers={"Range": "bytes=100-999"})
    assert r.status == 206 and part == whole[100:1000]
    for host in (lan + ":8096", "127.0.0.1:8095", "127.0.0.1:8096"):
        assert tls("POST", "/api/press", "{}", {"Origin": "file://", "Host": host})[0].status == 403
    stuck.close()
    try:
        tls("GET", "/", context=ssl.create_default_context())
        raise AssertionError("trusted by everyone")
    except ssl.SSLCertVerificationError:
        pass
    pem = os.path.join(CLIPS, ".tls-%s.pem" % lan)
    made = open(pem).read()
    assert made.count("PRIVATE KEY-----") == 2 and stat.S_IMODE(os.stat(pem).st_mode) == 0o600
    # Phones that trust the authority must not trust anything else it could have signed.
    text = subprocess.check_output(["openssl", "x509", "-noout", "-text"], input=authority.decode(), text=True)
    assert "Name Constraints: critical" in text and "IP:%s/255.255.255.255" % lan in text, text

    # Two presses in a row are two clips. Within two seconds they are one.
    time.sleep(2.1)
    touch()
    with ThreadPoolExecutor(3) as pool:
        one, *again = [p["token"] for p in pool.map(api, ["press"] * 3)]
    assert again == [one, one], (one, again)
    time.sleep(2.1)
    touch()
    two = api("press")["token"]
    while library()["saving"]:
        time.sleep(0.1)
    assert {one, two, token} == {c["token"] for c in library()["clips"]} and len(clips()) == 3
    erase([one, two, "gone"])
    assert clips() == [os.path.basename(path)] and call("GET", "/c/" + one)[0].status == 404

    # Over the limit the oldest clips go; nothing else does.
    fake("holiday.mp4", 60, 9999)
    os.utime(path, (1, 1))
    fake("replay-newer.mp4", 49, 5000)
    token, state = save()
    assert state["ready"] and len(clips()) == 2 and "holiday.mp4" in clips(), (state, clips())
    link = "/c/" + token

    # Links outlive a restart.
    whole = call("GET", link + "/video.mp4")[1]
    server.terminate()
    server.wait()
    server = start()
    assert call("GET", link + "/video.mp4")[1] == whole and library()["clips"][0]["token"] == token
    assert open(pem).read() == made, "phones would have to trust a new certificate"

    # A clip that cannot be written says so, and lets go of the buffer.
    server.terminate()
    server.wait()
    env["COUCHCLIP_SAVE"] = T + "/broken.sh"
    with open(env["COUCHCLIP_SAVE"], "w") as f:
        f.write('[ "$1" = export ] && exit 1; exec sh tools/couchclip-save.sh "$@"')
    server = start()
    assert save()[1]["error"] == "failed" and not [n for n in os.listdir(RING) if n.startswith("snap-")]

    # A phone that drops its connection leaves nothing in the log.
    for _ in range(3):
        with socket.create_connection(("127.0.0.1", PORT)) as s:
            s.sendall(b"GET / HTTP/1.1\r\n")
            time.sleep(0.2)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close with a reset
    time.sleep(0.5)
    with open(T + "/server.err") as f:
        err = f.read()
    assert "Traceback" not in err, err
    print("ok   app server")
finally:
    server.terminate()
