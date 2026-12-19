#!/usr/bin/env python3
"""Runs on the TV: setup.py install | remove. See tools/install-tv.sh."""
import io
import json
import os
import select
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request

ROOT = "/media/developer/tvreplay"
HERE = ROOT + "/app"
HOOK = "/var/lib/webosbrew/init.d/70-tvreplay"
APPS = "/media/developer/apps/usr/palm/applications/"


def luna(uri, params, until):
    """Follow a luna call until until(line). luna-send prints nothing without a terminal."""
    pid, fd = os.forkpty()
    if pid == 0:
        os.execvp("luna-send", ["luna-send", "-i", uri, json.dumps(params)])
    out, end = b"", time.time() + 40
    while time.time() < end and not until(out.decode(errors="replace")):
        if select.select([fd], [], [], 0.5)[0]:
            try:
                out += os.read(fd, 4096)
            except OSError:
                break
    os.kill(pid, 15)
    os.waitpid(pid, 0)
    os.close(fd)
    return out.decode(errors="replace")


def tar_gz(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz", format=tarfile.USTAR_FORMAT) as t:
        seen = set()
        for name, data in files:
            parts = name.split("/")[1:-1]
            for i in range(len(parts)):
                folder = "./" + "/".join(parts[:i + 1])
                if folder not in seen:
                    seen.add(folder)
                    d = tarfile.TarInfo(folder)
                    d.type, d.mode = tarfile.DIRTYPE, 0o755
                    t.addfile(d)
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def package(info):
    app, ver = info["id"], info["version"]
    read = lambda n: open(os.path.join(HERE, n), "rb").read()
    names = ["appinfo.json", "index.html", "qr.js", "assets/icon80.png", "assets/icon130.png"]
    files = [("./usr/palm/applications/%s/%s" % (app, n), read(n)) for n in names]
    files.append(("./usr/palm/packages/%s/packageinfo.json" % app,
                  json.dumps({"id": app, "version": ver, "app": app, "loc_name": info["title"],
                              "vendor": info["vendor"]}).encode()))
    control = "Package: %s\nVersion: %s\nArchitecture: all\nMaintainer: tv-replay\nDescription: %s\n" % (
        app, ver, info["title"])
    out = b"!<arch>\n"
    for name, data in (("debian-binary", b"2.0\n"), ("control.tar.gz", tar_gz([("./control", control.encode())])),
                       ("data.tar.gz", tar_gz(files))):
        out += b"%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name.encode(), 0, 0, 0, b"100644", len(data))
        out += data + b"\n" * (len(data) % 2)
    return out


def stop_server():
    subprocess.run(["pkill", "-f", HERE + "/run.sh loop"])
    subprocess.run(["pkill", "-f", HERE + "/server.py"])
    for _ in range(50):
        if subprocess.run(["pgrep", "-f", HERE + "/(run.sh loop|server.py)"], stdout=subprocess.DEVNULL).returncode:
            return
        time.sleep(0.1)


def install():
    info = json.load(open(HERE + "/appinfo.json"))
    ipk = "/tmp/%s.ipk" % info["id"]
    with open(ipk, "wb") as f:
        f.write(package(info))
    try:
        out = luna("luna://com.webos.appInstallService/dev/install",
                   {"id": info["id"], "ipkUrl": ipk, "subscribe": True},
                   lambda s: '"state":"installed"' in s or "errorText" in s or "failed" in s)
    finally:
        os.remove(ipk)
    if '"state":"installed"' not in out:
        sys.exit("the TV did not take the app:\n" + out[-800:])
    print("app installed")

    stop_server()
    os.makedirs(os.path.dirname(HOOK), exist_ok=True)
    with open(HOOK, "w") as f:
        f.write("#!/bin/sh\nexec sh %s/run.sh\n" % HERE)
    os.chmod(HOOK, 0o755)
    subprocess.run(["sh", HOOK], check=True)
    for _ in range(20):
        time.sleep(0.5)
        try:
            urllib.request.urlopen("http://127.0.0.1:8095/", timeout=2)
        except urllib.error.HTTPError:  # 404: it is there
            return print("clip server running")
        except OSError:
            pass
    sys.exit("the clip server did not start, see %s/server.log" % ROOT)


def remove():
    info = json.load(open(HERE + "/appinfo.json"))
    if os.path.exists(HOOK):
        os.remove(HOOK)
    stop_server()
    luna("luna://com.webos.appInstallService/dev/remove", {"id": info["id"], "subscribe": True},
         lambda s: not os.path.isdir(APPS + info["id"]) or "errorText" in s)
    shutil.rmtree(HERE)
    print("removed; your clips are still in %s/clips" % ROOT)


if __name__ == "__main__":
    {"install": install, "remove": remove}[sys.argv[1]]()
