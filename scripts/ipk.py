#!/usr/bin/env python3
"""Make the app's package, as Homebrew Channel installs it:

  scripts/ipk.py ENGINE_FOLDER VERSION OUT_FOLDER

ENGINE_FOLDER has the built recorder and its libraries. For a release, whose VERSION is
three numbers, it also writes what Homebrew Channel reads before it installs: a manifest,
and repo.json, a list with only this app, which can be added there as a repository.
"""
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import time

REPO = os.environ.get("GITHUB_REPOSITORY", "jubilant-slips/couchclip")
TOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DESCRIPTION = "docs/description.html"
APP = ["index.html", "qr.js", "assets/icon80.png", "assets/icon130.png"]
SERVICE = ["app/server.py", "app/setup.py", "app/mp4cut.py", "app/phone.html", "app/live.html", "app/run.sh",
           "tools/couchclip-save.sh", "tools/ts2mp4.py", "capture/services.json"]


def read(path):
    with open(os.path.join(TOP, path), "rb") as f:
        return f.read()


def tar_gz(files):
    """Names without "./" in front: the linter of repo.webosbrew.org looks for them so."""
    out, now, seen = io.BytesIO(), int(time.time()), set()
    with tarfile.open(fileobj=out, mode="w:gz", format=tarfile.USTAR_FORMAT) as t:
        for name, data in files:
            parts = name.split("/")[:-1]
            for i in range(len(parts)):
                folder = "/".join(parts[:i + 1])
                if folder not in seen:
                    seen.add(folder)
                    d = tarfile.TarInfo(folder)
                    d.type, d.mode, d.mtime = tarfile.DIRTYPE, 0o755, now
                    t.addfile(d)
            info = tarfile.TarInfo(name)
            info.size, info.mtime = len(data), now
            info.mode = 0o755 if data[:4] == b"\x7fELF" or data[:2] == b"#!" else 0o644
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def contents(engine, version):
    """What is in the package: appinfo.json, and [(path on the TV, data)]."""
    info = json.loads(read("app/appinfo.json"))
    # The TV only takes a version of three numbers, which a release has.
    if re.match(r"\d+\.\d+\.\d+$", version):
        info["version"] = version
    app, service = info["id"], json.loads(read("capture/services.json"))["id"]
    files = [("applications/%s/appinfo.json" % app, json.dumps(info, indent=2).encode())]
    files += [("applications/%s/%s" % (app, n), read("app/" + n)) for n in APP]
    ours = [(os.path.basename(n), read(n)) for n in SERVICE]
    ours += [("assets/icon130.png", read("app/assets/icon130.png")), ("version.txt", version.encode() + b"\n")]
    ours += [("licenses/" + n, read("licenses/" + n)) for n in sorted(os.listdir(os.path.join(TOP, "licenses")))]
    ours += [("licenses/hyperion-webos.txt", read("capture/LICENSE")), ("licenses/couchclip.txt", read("LICENSE"))]
    for n in sorted(os.listdir(engine)):
        with open(os.path.join(engine, n), "rb") as f:
            ours.append((n, f.read()))
    files += [("services/%s/%s" % (service, n), data) for n, data in ours]
    files.append(("packages/%s/packageinfo.json" % app,
                  json.dumps({"id": app, "version": info["version"], "app": app, "loc_name": info["title"],
                              "vendor": info["vendor"], "services": [service]}).encode()))
    return info, [("usr/palm/" + n, data) for n, data in files]


def ipk(info, files):
    control = ("Package: %s\nVersion: %s\nSection: misc\nPriority: optional\nArchitecture: all\n"
               "Installed-Size: %d\nMaintainer: %s\nDescription: %s\n" % (
                   info["id"], info["version"], sum(len(d) for _, d in files), info["vendor"], info["appDescription"]))
    out = b"!<arch>\n"
    for name, data in (("debian-binary", b"2.0\n"), ("control.tar.gz", tar_gz([("control", control.encode())])),
                       ("data.tar.gz", tar_gz(files))):
        out += b"%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name.encode(), 0, 0, 0, b"100644", len(data))
        out += data + b"\n" * (len(data) % 2)
    return out


def manifest(info, name, package):
    """Addresses in full: Homebrew Channel may read this from another place than the package."""
    return {"id": info["id"], "version": info["version"], "type": info["type"], "title": info["title"],
            "appDescription": info["appDescription"],
            "iconUri": "https://raw.githubusercontent.com/%s/%s/app/assets/icon130.png" % (REPO, info["version"]),
            "sourceUrl": "https://github.com/" + REPO, "rootRequired": True,
            "ipkUrl": "https://github.com/%s/releases/download/%s/%s" % (REPO, info["version"], name),
            "ipkHash": {"sha256": hashlib.sha256(package).hexdigest()}, "ipkSize": len(package)}


def main(engine, version, out):
    info, files = contents(engine, version)
    package = ipk(info, files)
    name = "%s_%s_all.ipk" % (info["id"], version)
    with open(os.path.join(out, name), "wb") as f:
        f.write(package)
    if info["version"] == version:
        m = manifest(info, name, package)
        with open(os.path.join(out, info["id"] + ".manifest.json"), "w") as f:
            json.dump(m, f, indent=2)
        with open(os.path.join(out, "repo.json"), "w") as f:
            json.dump({"packages": [{"id": m["id"], "title": m["title"], "iconUri": m["iconUri"],
                                     "shortDescription": m["appDescription"],
                                     # Homebrew Channel cuts off the first line of a text without <p>, so the
                                     # short one, which it shows without this, would not be seen.
                                     "fullDescriptionUrl": "https://raw.githubusercontent.com/%s/%s/%s" % (
                                         REPO, version, DESCRIPTION),
                                     "manifest": m}]}, f, indent=2)
    print(name)


if __name__ == "__main__":
    main(*sys.argv[1:])
