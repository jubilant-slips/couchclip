#!/usr/bin/env python3
"""Clip server for TV Replay.

The TV app (index.html) asks it to save what was just on screen, and a phone on
the same network opens the clip from the link in the QR code.

Only the TV itself can save or delete (/api/). From the network a clip can only
be opened by its link, which holds a random token; nothing lists the clips.
"""
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("TVREPLAY_PORT", "8095"))
RING = os.environ.get("TVREPLAY_DIR", "/tmp/tvreplay")
CLIPS = os.environ.get("TVREPLAY_CLIPS", "/media/developer/tvreplay/clips")
SAVE = os.environ.get("TVREPLAY_SAVE", os.path.join(HERE, "tvreplay-save.sh"))
INDEX = os.path.join(CLIPS, ".index.json")
LENGTHS = (15, 30, 60)
KEEP_SNAPSHOT = 180  # s; a snapshot holds its part of the buffer in memory
STALE = 10  # s without a new segment: nothing is being recorded
MIN_FREE = 200 << 20

lock = threading.Lock()  # guards index and snapshots
exporting = threading.Lock()  # one remux at a time, it is heavy for the TV
snapshots = {}  # token -> (snapshot id, time)


class Problem(Exception):
    """Something to tell the person holding the remote."""


def load_index():
    try:
        with open(INDEX) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def store_index():
    with open(INDEX + ".new", "w") as f:
        json.dump(index, f)
    os.replace(INDEX + ".new", INDEX)


def run_save(*args):
    env = dict(os.environ, TVREPLAY_DIR=RING, TVREPLAY_CLIPS=CLIPS, TVREPLAY_KEEP="1")
    # Cutting a clip gives way to the recording and the lights.
    nice = ["nice", "-n", "10"] if args[0] == "export" else []
    p = subprocess.run(nice + ["sh", SAVE] + [str(a) for a in args],
                       capture_output=True, text=True, timeout=60, env=env)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or "tvreplay-save.sh failed")
    return p.stdout.strip()


def drop(token):
    with exporting:  # not from under a clip being cut
        with lock:
            snap = snapshots.pop(token, None)
        if snap:
            run_save("discard", snap[0])


def drop_old():
    for token, (_, at) in list(snapshots.items()):
        if time.time() - at > KEEP_SNAPSHOT:
            drop(token)


def recording():
    try:
        newest = max(e.stat().st_mtime for e in os.scandir(RING) if re.match(r"seg\d+\.ts$", e.name))
    except (OSError, ValueError):
        return False
    return time.time() - newest < STALE


def lan_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # only looks up the route, sends nothing
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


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
    if not recording():
        raise Problem("off")
    snap = run_save("freeze")
    token = secrets.token_urlsafe(9)
    with lock:
        snapshots[token] = (snap, time.time())
    for other in [t for t in list(snapshots) if t != token]:
        threading.Thread(target=drop, args=(other,), daemon=True).start()
    host = lan_address()
    return {"token": token, "url": "http://%s:%d/c/%s" % (host, PORT, token) if host else None}


def clip(token, seconds):
    if seconds not in LENGTHS:
        raise Problem("length")
    with exporting:
        with lock:
            snap = snapshots.get(token)
        if not snap:
            raise Problem("gone")
        if shutil.disk_usage(CLIPS).free < MIN_FREE:
            raise Problem("full")
        path = run_save("export", snap[0], seconds)
        with lock:
            old = index.get(token)
            index[token] = {"file": os.path.basename(path), "saved": int(time.time()),
                            "duration": round(duration(path), 1), "size": os.path.getsize(path)}
            store_index()
        # Another length from the same press takes the place of the first.
        if old and old["file"] != index[token]["file"]:
            remove(old["file"])
    return describe(token)


def remove(name):
    try:
        os.remove(os.path.join(CLIPS, name))
    except FileNotFoundError:
        pass


def delete(token):
    with exporting:
        with lock:
            entry = index.pop(token, None)
            store_index()
        if entry:
            remove(entry["file"])
    drop(token)
    return {}


def describe(token):
    entry = index.get(token)
    if entry and os.path.exists(os.path.join(CLIPS, entry["file"])):
        return {"ready": True, "duration": entry["duration"], "size": entry["size"],
                "saved": entry["saved"], "opened": entry.get("opened", False)}
    return {"ready": False, "saving": token in snapshots}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "tvreplay"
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
        if not 0 <= length <= 1000:
            self.close_connection = True
            return self.reply(400, {"error": "request"})
        raw = self.rfile.read(length)
        if not self.from_tv_app():
            return self.reply(403, {"error": "forbidden"})
        cors = [("Access-Control-Allow-Origin", self.headers.get("Origin", "null"))]
        try:
            body = json.loads(raw or b"{}")
            token = str(body.get("token", ""))
            if self.path == "/api/press":
                out = press()
            elif self.path == "/api/clip":
                out = clip(token, body.get("seconds"))
            elif self.path == "/api/status":
                out = describe(token)
            elif self.path == "/api/delete":
                out = delete(token)
            elif self.path == "/api/done":
                drop(token)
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

    def do_GET(self):
        m = re.match(r"/c/([\w-]{12})(/status|/video\.mp4|/download)?$", self.path.split("?")[0])
        if not m or (m.group(1) not in index and m.group(1) not in snapshots):
            with open(os.path.join(HERE, "phone.html"), "rb") as f:
                return self.reply(404, f.read(), "text/html; charset=utf-8")
        token, what = m.groups()
        if what is None:
            with open(os.path.join(HERE, "phone.html"), "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        state = describe(token)
        if what == "/status":
            if state["ready"] and not state["opened"]:
                with lock:
                    if token in index:
                        index[token]["opened"] = True
                        store_index()
            return self.reply(200, state)
        if not state["ready"]:
            return self.reply(404, {"error": "not ready"})
        self.send_file(os.path.join(CLIPS, index[token]["file"]), what == "/download")

    do_HEAD = do_GET

    def send_file(self, path, download):
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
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
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(path))
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    data = f.read(min(left, 1 << 18))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
            except OSError:  # the phone stopped reading
                self.close_connection = True


def tidy():
    while True:
        time.sleep(30)
        try:
            drop_old()
        except Exception as e:
            print("tidy: %s" % e, flush=True)


if __name__ == "__main__":
    os.makedirs(CLIPS, exist_ok=True)
    index = load_index()
    if os.path.isdir(RING):
        for name in os.listdir(RING):  # left by an earlier run
            if re.match(r"snap-\d", name):
                shutil.rmtree(os.path.join(RING, name), ignore_errors=True)
    ThreadingHTTPServer.daemon_threads = True
    threading.Thread(target=tidy, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
