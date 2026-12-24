#!/usr/bin/env python3
"""Clip server for CouchClip.

The TV app (index.html) asks it to save the last minute, and a phone on the same
network opens the clip from the link in the QR code. The phone picks the length,
which is cut as it is sent (mp4cut.py), and can see and delete the other clips.

Only the TV itself can save (/api/). From the network everything needs a link that
holds a random token: /C/TOKEN for one clip, and /r/KEY for all of them, which a
phone is given once it has opened a clip that exists. With that key a phone can also
watch what is on now: the recorder's segments, as an HTTP Live Stream (live.html).

Phones only let a page open their share sheet over HTTPS, so the same pages are
also served on the next port, with a certificate the TV makes for itself.
"""
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import setup
from mp4cut import cut, silent
from setup import luna, piccap_capturing

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("COUCHCLIP_PORT", "8095"))
RING = os.environ.get("COUCHCLIP_DIR", "/tmp/couchclip")
CLIPS = os.environ.get("COUCHCLIP_CLIPS", "/media/developer/couchclip/clips")
SAVE = os.environ.get("COUCHCLIP_SAVE", os.path.join(HERE, "couchclip-save.sh"))
INDEX = os.path.join(CLIPS, ".index.json")
KEY = os.path.join(CLIPS, ".key")
TLS = os.path.join(CLIPS, ".tls-%s.pem")  # for one address: private key, certificate, then its authority
TLS_DAYS = 820  # iPhones refuse more than 825
APP = setup.ID
LENGTH = 60  # s saved on each press
CUTS = ("15", "30", "60")
# Capitals and digits only: the QR code stays small (see qr.js).
LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
SEGMENT = re.compile(r"seg(\d+)\.ts$")
STALE = 10  # s without a new segment: nothing is being recorded
MIN_FREE = 200 << 20
MAX_CLIPS = int(os.environ.get("COUCHCLIP_MAX_MB", "0")) << 20  # 0: depends on the TV, see limit()
SAME_PRESS = 2  # s in which another press is the same one: one opening of the app was seen to send two
LOAD_CHECK = 120  # s between checks that the recorder runs and the app is loaded
GONE_CHECK = 5  # s between looks at whether the app's process is still there, which cost next to nothing
LOADING = 10  # s that the app gets to load
DROPPED_WITHIN = 120  # s: ended by the TV this soon after loading, the TV is short of memory
DROPPED_WAIT = 10  # s before loading it again then. Doubles each time, up to LOAD_CHECK
PACKAGE_CHECK = 5  # s between looks at whether the package is still the one that runs
PACKAGE_GONE = 30  # s without a package: not being updated, but removed

lock = threading.Lock()  # guards index
exporting = threading.Lock()  # one remux at a time, it is heavy for the TV
pressing = threading.Lock()  # guards last_press: the second press may come during the first
last_press = {"at": 0, "answer": {"token": None}}
saving = set()  # tokens of clips being written
failed = {}  # token -> why it was not saved
opened = set()  # tokens a phone has opened since the press
card_closed = threading.Event()
secure = {"url": None, "authority": None}  # the HTTPS server, once it runs


class Problem(Exception):
    """Something to tell the person holding the remote."""


def load_index():
    try:
        with open(INDEX) as f:
            found = json.load(f)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def store_index():
    with open(INDEX + ".new", "w") as f:
        json.dump(index, f)
    os.replace(INDEX + ".new", INDEX)


def run_save(*args):
    env = dict(os.environ, COUCHCLIP_DIR=RING, COUCHCLIP_CLIPS=CLIPS)
    # Cutting a clip gives way to the recording and the lights.
    nice = ["nice", "-n", "10"] if args[0] == "export" else []
    p = subprocess.run(nice + ["sh", SAVE] + [str(a) for a in args],
                       capture_output=True, text=True, timeout=60, env=env)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or "couchclip-save.sh failed")
    return p.stdout.strip()


def recording():
    try:
        newest = max(e.stat().st_mtime for e in os.scandir(RING) if re.match(r"seg\d+\.ts$", e.name))
    except (OSError, ValueError):
        return False
    return time.time() - newest < STALE


def first_picture(path):
    """When the first picture of a segment is shown, in seconds of the recorder's clock."""
    with open(path, "rb") as f:
        data = f.read(188 * 400)
    for i in range(0, len(data) - 187, 188):
        p = data[i:i + 188]
        if p[0] != 0x47 or not p[1] & 0x40 or not p[3] & 0x10:
            continue
        p = p[5 + p[4] if p[3] & 0x20 else 4:]
        if len(p) >= 14 and p[:3] == b"\0\0\1" and p[3] & 0xF0 == 0xE0 and p[7] & 0x80:
            return ((p[9] >> 1 & 7) << 30 | p[10] << 22 | p[11] >> 1 << 15 | p[12] << 7 | p[13] >> 1) / 90000
    return None


def playlist():
    """The recorder's segments as a live stream, or None when nothing is being recorded."""
    if not recording():
        return None
    found = []
    # The oldest ones are about to be deleted, so a phone might come too late for them.
    for name in sorted(n for n in os.listdir(RING) if SEGMENT.match(n))[2:]:
        try:
            at = first_picture(os.path.join(RING, name))
        except OSError:  # deleted just now
            at = None
        found.append((name, at))
    if found and found[-1][1] is None:
        found.pop()  # only just begun: nothing is written yet
    # A segment ends where the next one starts. So the newest, still being written, is left out.
    parts = []
    for (name, at), (_, end) in zip(found, found[1:]):
        if at is None or end is None or not 0 < end - at < 20:
            parts = []  # only what plays on without a gap
        else:
            parts.append((name, end - at))
    if not parts:
        return None
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % max(3, *(round(t) for _, t in parts)),
             "#EXT-X-MEDIA-SEQUENCE:%d" % int(SEGMENT.match(parts[0][0]).group(1))]
    for name, t in parts:
        lines += ["#EXTINF:%.3f," % t, name]
    return "\n".join(lines) + "\n"


def lan_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # only looks up the route, sends nothing
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def make_certificate(address, path):
    """A certificate for this address, from an authority made only to sign it.

    A phone can be told to trust the authority. Its key is thrown away here, and it
    is only valid for this address, so it cannot be used to pose as another site.
    """
    with tempfile.TemporaryDirectory() as d:
        def openssl(*args):
            p = subprocess.run(["openssl"] + list(args), cwd=d, capture_output=True, text=True, timeout=60)
            if p.returncode:
                raise RuntimeError(p.stderr.strip())
        with open(d + "/conf", "w") as f:
            f.write("[req]\ndistinguished_name=name\n[name]\n"
                    "[authority]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\n"
                    "subjectKeyIdentifier=hash\n"
                    "nameConstraints=critical,permitted;IP:%s/255.255.255.255,permitted;DNS:couchclip.invalid\n"
                    "[server]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                    "extendedKeyUsage=serverAuth\nsubjectAltName=IP:%s\n"
                    "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n" % (address, address))
        new = ["-config", "conf", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-sha256"]
        days = ["-days", str(TLS_DAYS)]
        openssl("req", "-x509", "-extensions", "authority", "-subj", "/CN=CouchClip (%s)" % address,
                "-keyout", "authority.key", "-out", "authority.pem", *new, *days)
        openssl("req", "-new", "-subj", "/CN=CouchClip", "-keyout", "server.key", "-out", "server.csr", *new)
        openssl("x509", "-req", "-in", "server.csr", "-CA", "authority.pem", "-CAkey", "authority.key",
                "-set_serial", "0x" + secrets.token_hex(15), "-sha256", "-extfile", "conf", "-extensions", "server",
                "-out", "server.pem", *days)
        parts = [open(os.path.join(d, n)).read() for n in ("server.key", "server.pem", "authority.pem")]
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write("".join(parts))
    os.replace(path + ".new", path)


def keep_secure():
    """Serve HTTPS, with a certificate that fits the address the TV has now."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    checked = None
    while True:
        try:
            address, day = lan_address(), time.time() // 86400
            if address and checked != (address, day):
                path = TLS % address
                # Also made again in its last month.
                if subprocess.run(["openssl", "x509", "-in", path, "-noout", "-checkend", str(30 * 86400)],
                                  capture_output=True, timeout=60).returncode:
                    make_certificate(address, path)
                context.load_cert_chain(path)  # new connections get it, also on a running server
                if not secure["url"]:
                    server = SecureServer(("0.0.0.0", PORT + 1), Handler)
                    server.context = context
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                with open(path) as f:
                    secure["authority"] = "-----BEGIN" + f.read().rpartition("-----BEGIN")[2]
                secure["url"] = "https://%s:%d" % (address, PORT + 1)
                checked = address, day
        except Exception as e:  # clips can still be downloaded
            print("https: %s" % e, flush=True)
        time.sleep(60 if checked else 10)


def duration(path):
    """Seconds, from the movie header at the start of the file."""
    with open(path, "rb") as f:
        head = f.read(4096)
    i = head.find(b"mvhd")
    if i < 0 or head[i + 4] != 0:
        return 0
    scale, length = struct.unpack(">II", head[i + 16:i + 24])
    return length / scale if scale else 0


def press():
    with pressing:
        token = last_press["answer"]["token"]
        there = token in saving or token in index  # not when it failed, or was deleted
        if not there or time.monotonic() - last_press["at"] > SAME_PRESS:
            last_press["answer"] = new_clip()
            last_press["at"] = time.monotonic()
        return last_press["answer"]


def new_clip():
    if not recording():
        raise Problem("piccap" if piccap_capturing() else "off")
    snap = run_save("freeze")
    token = "".join(secrets.choice(LETTERS) for _ in range(14))
    saving.add(token)
    threading.Thread(target=save, args=(token, snap)).start()
    host = lan_address()
    # An app that gets another name back, or none, talks to the server of an earlier version.
    return {"app": APP, "token": token, "url": "HTTP://%s:%d/C/%s" % (host, PORT, token) if host else None}


def save(token, snap):
    try:
        with exporting:
            make_room()
            if shutil.disk_usage(CLIPS).free < MIN_FREE:
                raise Problem("full")
            path = run_save("export", snap, LENGTH)
            with lock:
                index[token] = entry_of(path)
                store_index()
            make_room(os.path.basename(path))
    except Exception as e:
        failed[token] = str(e) if isinstance(e, Problem) else "failed"
        print("save: %s" % e, flush=True)
        run_save("discard", snap)
    finally:
        saving.discard(token)


def sound_of(path):
    """Which sound a clip has: its header, at the start, names the format."""
    with open(path, "rb") as f:
        size = struct.unpack(">I", f.read(4))[0]  # ftyp, then moov
        f.seek(size)
        head = f.read(struct.unpack(">I", f.read(4))[0])
    return "aac" if b"mp4a" in head else "ac-3" if b"ac-3" in head else None


def is_silent(path):
    try:
        return silent(path)
    except (OSError, ValueError, TypeError, struct.error) as e:  # only a hint: never lose a clip over it
        print("sound of %s: %s" % (os.path.basename(path), e), flush=True)
        return False


def whole(path):
    """Whether all of a clip is there. A power cut can leave an empty file, or part of one."""
    try:
        with open(path, "rb") as f:
            size, at, kinds = os.fstat(f.fileno()).st_size, 0, set()
            while at < size:
                f.seek(at)
                length, kind = struct.unpack(">I4s", f.read(8))
                if length == 1:  # the real length follows
                    length = struct.unpack(">Q", f.read(8))[0]
                if length < 8:
                    return False
                kinds.add(kind)
                at += length
    except (OSError, struct.error):
        return False
    return at == size and {b"ftyp", b"moov", b"mdat"} <= kinds


def entry_of(path):
    s = os.stat(path)
    return {"file": os.path.basename(path), "saved": int(s.st_mtime),
            "duration": round(duration(path), 1), "size": s.st_size, "sound": sound_of(path),
            "silent": is_silent(path)}


def check_index():
    """Match the index to the files: some may have come or gone without this server.

    A damaged clip is not listed. Its file stays until make_room() gets to it."""
    there = set()
    for e in list(os.scandir(CLIPS)):
        if re.match(r"replay-.*\.mp4\.part$", e.name):  # a save that a power cut stopped
            remove(e.name)
        if re.match(r"replay-.*\.mp4$", e.name):
            if whole(e.path):
                there.add(e.name)
            else:
                print("damaged, not listed: %s" % e.name, flush=True)
    for token in [t for t, c in index.items() if c["file"] not in there]:
        del index[token]
    for c in index.values():
        if "sound" not in c:  # saved by an earlier version
            c["sound"] = sound_of(os.path.join(CLIPS, c["file"]))
        if "silent" not in c:
            c["silent"] = is_silent(os.path.join(CLIPS, c["file"]))
    for name in there - {c["file"] for c in index.values()}:
        index["".join(secrets.choice(LETTERS) for _ in range(14))] = entry_of(os.path.join(CLIPS, name))
    store_index()


def library_key():
    """The part of the link to all clips that cannot be guessed."""
    try:
        with open(KEY) as f:
            found = f.read().strip()
    except (OSError, ValueError):
        found = ""
    if re.fullmatch(r"[\w-]{16,}", found, re.ASCII):
        return found
    # There is none, or a power cut left it empty: that would open the list to anyone.
    made = secrets.token_urlsafe(12)
    with open(os.open(KEY + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(made)
        f.flush()
        os.fsync(f.fileno())
    os.replace(KEY + ".new", KEY)
    return made


def remove(name):
    try:
        os.remove(os.path.join(CLIPS, name))
    except FileNotFoundError:
        pass


def limit(used):
    """How much the clips may take: half of what they and the free space are together.

    So a TV of any size keeps as much free as the clips use, and when apps need
    more space the clips give way bit by bit.
    """
    return MAX_CLIPS or (shutil.disk_usage(CLIPS).free + used) // 2


def make_room(newest=None):
    """Delete the oldest clips while all of them take more than their limit."""
    found = [e for e in os.scandir(CLIPS) if re.match(r"replay-.*\.mp4$", e.name)]
    total = sum(e.stat().st_size for e in found)
    most = limit(total)
    for e in sorted(found, key=lambda e: e.stat().st_mtime):
        if total <= most:
            break
        if e.name == newest:
            continue
        total -= e.stat().st_size
        remove(e.name)
        with lock:
            for token in [t for t, c in index.items() if c["file"] == e.name]:
                del index[token]
            store_index()
        print("deleted %s to make room" % e.name, flush=True)


def delete(tokens):
    with lock:
        gone = [index.pop(t) for t in tokens if t in index]
        store_index()
    for c in gone:
        remove(c["file"])


def library():
    with lock:
        clips = [dict(c, token=t) for t, c in index.items()]
    clips.sort(key=lambda c: -c["saved"])
    used = sum(c["size"] for c in clips)
    return {"clips": [{k: c.get(k) for k in ("token", "saved", "duration", "size", "sound", "silent", "downloaded")} for c in clips],
            "used": used, "limit": limit(used), "saving": bool(saving), "secure": secure["url"]}


def turn_off():
    """Standby, as with the remote. Says whether it worked.

    Some TVs answer that it failed and go off all the same, so what counts is the state."""
    if not shutil.which("luna-send"):
        return False
    power = "luna://com.webos.service.tvpower/power/"
    answered = lambda s: s.rstrip().endswith("}")
    with exporting:  # not in the middle of saving a clip
        for reason in ("remoteKey", "localKey"):
            out = luna(power + "powerOff", {"reason": reason}, answered)
            if re.search(r'"returnValue":\s*true', out) or "is busy" in out:
                return True
            time.sleep(1.5)
            state = re.search(r'"state":\s*"([^"]+)"', luna(power + "getPowerState", {}, answered))
            if state and state.group(1) != "Active":
                return True
            print("turn off: %s" % out.strip()[-300:], flush=True)
    return False


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Phones drop connections all the time. Those would fill the log.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


class SecureServer(Server):
    def finish_request(self, request, client_address):
        # In the thread of this connection: a slow phone must not hold up the others.
        try:
            request.settimeout(Handler.timeout)
            with self.context.wrap_socket(request, server_side=True) as s:
                self.RequestHandlerClass(s, client_address, self)
        except OSError:  # a phone that does not trust the certificate hangs up
            pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "couchclip"
    sys_version = ""
    timeout = 60

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", kind="application/json", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def from_tv_app(self):
        """The app's own page: on this TV, and not a web site open in its browser."""
        return (self.client_address[0] == "127.0.0.1"
                and self.headers.get("Host") == "127.0.0.1:%d" % PORT
                and self.headers.get("Origin", "null") in ("null", "file://"))

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 20000:
            self.close_connection = True
            return self.reply(400, {"error": "request"})
        raw = self.rfile.read(length)
        if self.path == "/r/%s/delete" % key:
            try:
                delete([str(t) for t in json.loads(raw)["tokens"]])
            except (ValueError, KeyError, TypeError):
                return self.reply(400, {"error": "request"})
            return self.reply(200, library())
        if self.path == "/r/%s/off" % key:
            return self.reply(200, {}) if turn_off() else self.reply(500, {"error": "failed"})
        if not self.from_tv_app():
            return self.reply(403, {"error": "forbidden"})
        cors = [("Access-Control-Allow-Origin", self.headers.get("Origin", "null"))]
        try:
            body = json.loads(raw or b"{}")
            token = str(body.get("token", ""))
            if self.path == "/api/press":
                out = press()
            elif self.path == "/api/status":
                out = {"ready": token in index, "opened": token in opened,
                       "error": None if token in index or token in saving else failed.get(token, "failed")}
            elif self.path == "/api/done":
                card_closed.set()
                out = {}
            else:
                return self.reply(404, {"error": "path"}, headers=cors)
            self.reply(200, out, headers=cors)
        except Problem as e:
            self.reply(409, {"error": str(e)}, headers=cors)
        except (ValueError, AttributeError):
            self.reply(400, {"error": "request"}, headers=cors)
        except Exception as e:  # the app shows a message; the log says why
            print("%s: %s" % (self.path, e), flush=True)
            self.reply(500, {"error": "failed"}, headers=cors)

    def page(self, status, name="phone.html"):
        with open(os.path.join(HERE, name), "rb") as f:
            self.reply(status, f.read(), "text/html; charset=utf-8")

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/icon.png":
            with open(os.path.join(HERE, "assets/icon130.png"), "rb") as f:
                return self.reply(200, f.read(), "image/png")
        if path == "/couchclip.crt" and secure["authority"]:
            return self.reply(200, secure["authority"].encode(), "application/x-x509-ca-cert",
                              [("Content-Disposition", 'attachment; filename="couchclip.crt"')])
        if path == "/r/" + key:
            return self.page(200)
        if path == "/r/%s/clips" % key:
            return self.reply(200, library())
        if path.startswith("/r/%s/" % key):
            return self.live(path.rpartition("/")[2])
        m = re.match(r"/[cC]/([\w-]{12,14})(/status|/video\.mp4|/download)?$", path)
        if not m or (m.group(1) not in index and m.group(1) not in saving):
            return self.page(404)
        token, what = m.groups()
        if what is None:
            return self.page(200)
        if what == "/status":
            opened.add(token)
            return self.reply(200, {"ready": token in index, "key": key})
        entry = index.get(token)
        if not entry:
            return self.reply(404, {"error": "not ready"})
        m = re.search(r"(?:^|&)s=(\d+)(?:&|$)", query)
        seconds = m.group(1) if m and m.group(1) in CUTS else "60"
        self.send_clip(token, entry, int(seconds), what == "/download")

    do_HEAD = do_GET

    def live(self, name):
        if name == "live":
            return self.page(200, "live.html")
        if name == "live.m3u8":
            stream = playlist()
            if stream:
                return self.reply(200, stream.encode(), "application/vnd.apple.mpegurl")
        elif SEGMENT.match(name):
            try:
                with open(os.path.join(RING, name), "rb") as f:
                    return self.reply(200, f.read(), "video/mp2t")
            except OSError:  # deleted: the phone was too far behind
                pass
        self.reply(404, {"error": "nothing"})

    def send_clip(self, token, entry, seconds, download):
        path = os.path.join(CLIPS, entry["file"])
        header, offset = cut(path, seconds) if seconds < LENGTH else (b"", 0)
        with open(path, "rb") as f:
            size = len(header) + os.fstat(f.fileno()).st_size - offset
            start, end, status = 0, size - 1, 200
            # Safari only plays video from a server that answers ranges.
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2) or end), end)
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    return self.reply(416, headers=[("Content-Range", "bytes */%d" % size)])
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            if status == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            if download:
                self.send_header("Content-Disposition", 'attachment; filename="%s-%ds.mp4"' % (
                    re.sub(r"(-\d+)?-\d+s\.mp4$", "", entry["file"]), min(seconds, round(entry["duration"]))))
            self.end_headers()
            if self.command == "HEAD":
                return
            left = end - start + 1
            data = header[start:end + 1]
            f.seek(offset + max(0, start - len(header)))
            try:
                while left > 0:
                    data = data or f.read(min(left, 1 << 18))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
                    data = b""
            except OSError:  # the phone stopped reading
                self.close_connection = True
        if download and not left and end == size - 1:
            with lock:
                if token in index:
                    index[token]["downloaded"] = seconds
                    store_index()


def luna_answer(uri, params):
    """The answer to one luna call, or None."""
    def parsed(text):
        try:
            return json.JSONDecoder().raw_decode(text, text.index("{"))[0]
        except ValueError:
            return None
    return parsed(luna("luna://" + uri, params, lambda s: parsed(s) is not None))


class Loaded:
    """Keeps the app loaded without a window, so that the button shows the card at once.

    It ends each time the card closes, and a TV that is short of memory ends it too. Loading
    it again at once may then only make the TV end it again, so that waits longer each time."""
    def __init__(self):
        self.pid = None  # the app's process, once the TV has told
        self.since = None  # when it was loaded, or first seen
        self.loading = False
        self.drops = 0  # times in a row that the TV ended it soon after loading

    def look(self):
        """Load the app if it is not there. Returns how many seconds it can be left alone."""
        self.pid = None
        power = luna_answer("com.webos.service.tvpower/power/getPowerState", {}) or {}
        if power.get("state") != "Active":
            self.since = None  # it ends with the TV, which is no reason to wait
            return LOAD_CHECK
        apps = (luna_answer("com.webos.applicationManager/running", {}) or {}).get("running")
        if apps is None:
            return LOAD_CHECK
        loading, self.loading = self.loading, False
        now = time.monotonic()
        for app in apps:
            if app.get("id") == APP:
                if self.since is None:
                    self.since = now
                pid = str(app.get("webprocessid") or "")
                self.pid = int(pid) if pid.isdigit() else None
                return LOADING if loading and not self.pid else LOAD_CHECK
        if self.since is not None:
            self.drops = self.drops + 1 if now - self.since < DROPPED_WITHIN else 1
            self.since = None
            if self.drops > 1:
                return min(DROPPED_WAIT << min(self.drops - 2, 10), LOAD_CHECK)
        luna_answer("com.webos.applicationManager/launch", {"id": APP, "preload": "full"})
        self.since, self.loading = time.monotonic(), True
        return LOADING

    def rest(self, seconds):
        """Wait, but not on when the card closes or the app's process ends."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if card_closed.wait(min(GONE_CHECK, max(0, until - time.monotonic()))):
                card_closed.clear()
                time.sleep(1)  # the card fades out and closes
                self.since, self.drops = None, 0
                return
            if self.pid and not os.path.exists("/proc/%d" % self.pid):
                return


def keep_ready():
    """Keep the recorder running: calling its service starts it. Not next to PicCap,
    because the TV has one capture client at a time. Also keep the app loaded."""
    app = Loaded()
    while True:
        wait = LOAD_CHECK
        try:
            # A package that was replaced while this did not run has lost its rights.
            if not piccap_capturing() and setup.engine_status().get("elevated") is False:
                setup.give_rights()
            wait = app.look()
        except Exception as e:
            print("keep ready: %s" % e, flush=True)
        app.rest(wait)


def package():
    """Which package is there: changes when it is replaced. None if there is none."""
    try:
        s = os.stat(os.path.join(setup.HERE, "server.py"))
        return s.st_ino, s.st_mtime, s.st_size
    except OSError:
        return None


def watch_package():
    """Homebrew Channel replaces and removes the package without telling anyone, while this
    runs on. Start the new one, or put the TV back as it was."""
    ours, seen, gone = package(), None, 0
    while True:
        time.sleep(PACKAGE_CHECK)
        now = package()
        gone = 0 if now else gone + PACKAGE_CHECK
        if gone >= PACKAGE_GONE:
            print("the app was removed", flush=True)
            setup.clean_up()
            os._exit(0)
        if now and now != ours and now == seen:  # the same twice: no longer being written
            print("the app was updated", flush=True)
            # In a session of its own, because it ends this process.
            subprocess.Popen([sys.executable, os.path.join(setup.HERE, "setup.py"), "update"],
                             cwd="/", start_new_session=True)
            ours = now  # if that fails, go on with what runs
        seen = now


if __name__ == "__main__":
    os.makedirs(CLIPS, exist_ok=True)
    index = load_index()
    check_index()
    key = library_key()
    if os.path.isdir(RING):
        for name in os.listdir(RING):  # left by an earlier run
            if re.match(r"snap-\d", name):
                shutil.rmtree(os.path.join(RING, name), ignore_errors=True)
    if shutil.which("luna-send"):
        threading.Thread(target=keep_ready, daemon=True).start()
    if HERE == setup.HERE:
        threading.Thread(target=watch_package, daemon=True).start()
    threading.Thread(target=keep_secure, daemon=True).start()
    Server(("0.0.0.0", PORT), Handler).serve_forever()
