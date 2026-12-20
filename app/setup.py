#!/usr/bin/env python3
"""Runs on the TV: setup.py install | lights | remove. See tools/install-tv.sh.

The app and the recorder are installed as one package. The recorder is a service,
and Homebrew Channel's elevate-service lets it run as root and capture the screen.
"""
import io
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import traceback
import urllib.error
import urllib.request

ROOT = "/media/developer/couchclip"
HERE = ROOT + "/app"
HOOK = "/var/lib/webosbrew/init.d/70-couchclip"
APPS = "/media/developer/apps/usr/palm/applications/"
SERVICES = "/media/developer/apps/usr/palm/services/"
SERVICE = "org.couchclip.app.service"
ENGINE = ROOT + "/engine"
CONFIG = ROOT + "/config.json"
RING = "/tmp/couchclip"
ELEVATE = SERVICES + "org.webosbrew.hbchannel.service/elevate-service"
PICCAP_SERVICE = "org.webosbrew.piccap.service"
PICCAP = SERVICES + PICCAP_SERVICE
PICCAP_BOOT = "/var/lib/webosbrew/init.d/piccapautostart"
INSTALL_ERROR = ROOT + "/install-error.txt"  # for tools/tv-report.sh
PICCAP_OFF = ROOT + "/piccap-off"  # there while the lights are ours: remove puts PicCap back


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


def running(folder):
    """Processes whose program is in this folder."""
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.readlink("/proc/%s/exe" % pid).startswith(folder + "/"):
                found.append(int(pid))
        except OSError:
            pass
    return found


def piccap_capturing():
    """Its service may also run and do nothing: anything that asks for its status, like
    Glasshouse, starts it. Asking here does not, because it already runs."""
    return bool(running(PICCAP)) and engine_status(PICCAP_SERVICE).get("isRunning", True)


def piccap_autostart(want=None):
    """Whether PicCap's service captures as soon as it runs. Sets it, if want is given."""
    path = PICCAP + "/config.json"
    try:
        with open(path) as f:
            config = json.load(f)
    except (OSError, ValueError):
        return False
    was = config.get("autostart") is True
    if want is not None and want != was:
        config["autostart"] = want
        with open(path + ".new", "w") as f:
            json.dump(config, f)
        shutil.copymode(path, path + ".new")
        os.replace(path + ".new", path)
    return was


def stop(folder):
    for sig, tries in ((signal.SIGINT, 80), (signal.SIGKILL, 20)):
        for pid in running(folder):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        for _ in range(tries):
            if not running(folder):
                return
            time.sleep(0.1)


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
            info.size, info.mode = len(data), 0o755 if data[:4] == b"\x7fELF" else 0o644
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def package(info):
    app, ver = info["id"], info["version"]
    read = lambda n: open(os.path.join(HERE, n), "rb").read()
    names = ["appinfo.json", "index.html", "qr.js", "assets/icon80.png", "assets/icon130.png"]
    files = [("./usr/palm/applications/%s/%s" % (app, n), read(n)) for n in names]
    files += [("./usr/palm/services/%s/%s" % (SERVICE, n), open(os.path.join(ENGINE, n), "rb").read())
              for n in sorted(os.listdir(ENGINE))]
    files.append(("./usr/palm/packages/%s/packageinfo.json" % app,
                  json.dumps({"id": app, "version": ver, "app": app, "loc_name": info["title"],
                              "vendor": info["vendor"], "services": [SERVICE]}).encode()))
    control = "Package: %s\nVersion: %s\nArchitecture: all\nMaintainer: couchclip\nDescription: %s\n" % (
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


def check_tv(lights):
    if not os.path.exists(ELEVATE):
        sys.exit("Homebrew Channel is not installed: the recorder needs it to run as root")
    try:
        # Only whether the encoder is there: nothing is encoded.
        out = subprocess.run(["gst-launch-1.0", "fakesrc", "num-buffers=1", "!", "fakesink", "rvenc"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15).stdout.decode(errors="replace")
    except subprocess.TimeoutExpired:
        out = ""
    except OSError as e:
        out = "no element: %s" % e
    if "no element" in out:
        sys.exit("this TV does not have the video encoder that CouchClip uses (rvenc)")
    if lights and not os.path.exists(PICCAP + "/config.json") and not os.path.exists(CONFIG):
        sys.exit("no PicCap settings found to take over the lights with")
    if not lights and (piccap_capturing() or piccap_autostart() or os.path.lexists(PICCAP_BOOT)):
        sys.exit("PicCap is on, and the TV lets only one app capture the screen. Either:\n"
                 "  - install with \"lights\": CouchClip then feeds your lights in PicCap's place, or\n"
                 "  - turn off PicCap and its autostart first, and do without the lights.")


def write_config(lights):
    config = {}
    if os.path.exists(CONFIG):
        with open(CONFIG) as f:
            config = json.load(f)
    if lights and not config.get("address") and os.path.exists(PICCAP + "/config.json"):
        with open(PICCAP + "/config.json") as f:
            config = json.load(f)
    config.update({"replay": True, "autostart": True})
    with open(CONFIG + ".new", "w") as f:
        json.dump(config, f, indent=2)
    os.replace(CONFIG + ".new", CONFIG)


def piccap_off():
    """PicCap stays installed, with its settings. It only stops, and no longer starts by itself:
    not with the TV, and not when something asks its service for the status."""
    was_on = piccap_capturing() or piccap_autostart() or os.path.lexists(PICCAP_BOOT)
    if was_on and not os.path.exists(PICCAP_OFF):
        with open(PICCAP_OFF, "w") as f:
            json.dump({"boot": os.readlink(PICCAP_BOOT) if os.path.islink(PICCAP_BOOT) else "",
                       "autostart": piccap_autostart()}, f)
    piccap_autostart(False)  # first, or it may be started again right after it stops
    if os.path.lexists(PICCAP_BOOT):
        os.remove(PICCAP_BOOT)
    stop(PICCAP)


def piccap_back():
    if not os.path.exists(PICCAP_OFF):
        return
    with open(PICCAP_OFF) as f:
        was = f.read()
    try:
        was = json.loads(was)
    except ValueError:  # an earlier version wrote only where the link at boot went
        was = {"boot": was, "autostart": bool(was)}
    if was["boot"] and not os.path.lexists(PICCAP_BOOT):
        os.symlink(was["boot"], PICCAP_BOOT)
    os.remove(PICCAP_OFF)
    if os.path.isdir(PICCAP):
        piccap_autostart(was["autostart"])
        stop(PICCAP)  # it reads its settings when it starts
        luna("luna://%s/%s" % (PICCAP_SERVICE, "status" if was["autostart"] else "start"), {},
             lambda s: s.rstrip().endswith("}"))
        print("PicCap is back on")


def engine_status(service=SERVICE):
    out = luna("luna://%s/status" % service, {}, lambda s: s.rstrip().endswith("}"))
    try:
        return json.loads(out[out.index("{"):out.rindex("}") + 1])
    except ValueError:
        return {}


def recording_since(start):
    try:
        return any(e.name.startswith("seg") and e.stat().st_mtime > start for e in os.scandir(RING))
    except OSError:
        return False


def give_up(why):
    """Leave things as they were: PicCap on if it was, and an earlier clip server too."""
    stop(SERVICES + SERVICE)
    piccap_back()
    if os.path.exists(HOOK):
        subprocess.run(["sh", HOOK])
    sys.exit(why)


def print_sound(status):
    """Finding the sound device takes a few seconds. Not finding it is no reason to stop."""
    for _ in range(10):
        replay = status.get("replay") or {}
        if not replay.get("sound"):
            return print("sound: off")
        if replay.get("soundDevice"):
            return print("sound: from %s" % replay["soundDevice"])
        time.sleep(1)
        status = engine_status()
    print("sound: no device found that is known to carry this TV's sound, so clips are silent for now")


def install(lights=False):
    check_tv(lights)
    info = json.load(open(HERE + "/appinfo.json"))
    write_config(lights)
    stop_server()
    stop(SERVICES + SERVICE)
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
        give_up("the TV did not take the app:\n" + out[-800:])
    print("app installed")
    if subprocess.run([ELEVATE, SERVICE], stdout=subprocess.DEVNULL).returncode:
        give_up("Homebrew Channel could not give the recorder its rights")
    stop(SERVICES + SERVICE)  # in case it was started before it had its rights

    if lights:
        piccap_off()
    start = time.time()
    status, ok = {}, False
    for _ in range(15):
        status = engine_status()
        ok = status.get("elevated") and status.get("videoBackend") and recording_since(start)
        if ok:
            break
        time.sleep(1)
    if not ok:
        give_up("the recorder did not start. It said:\n" + json.dumps(status, indent=2))
    print("recording; video: %s, UI: %s" % (status.get("videoBackend"), status.get("uiBackend")))
    print_sound(status)
    with open(CONFIG) as f:
        server = json.load(f).get("address")
    if server:  # also without "lights": the settings may be from an earlier install
        for _ in range(10):
            if status.get("connected"):
                break
            time.sleep(1)
            status = engine_status()
        print("lights: %s %s" % ("connected to" if status.get("connected") else "no answer yet from", server))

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
    stop(SERVICES + SERVICE)
    luna("luna://com.webos.appInstallService/dev/remove", {"id": info["id"], "subscribe": True},
         lambda s: not os.path.isdir(APPS + info["id"]) or "errorText" in s)
    shutil.rmtree(HERE)
    shutil.rmtree(ENGINE, ignore_errors=True)
    piccap_back()
    print("removed; your clips are still in %s/clips" % ROOT)


def install_and_note(lights):
    """Install, and keep why it failed for a report."""
    try:
        install(lights)
    except BaseException as e:
        with open(INSTALL_ERROR, "w") as f:
            f.write("%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                  e.code if isinstance(e, SystemExit) else traceback.format_exc()))
        print("To report this: install-tv.sh TV_ADDRESS report", file=sys.stderr)
        raise
    if os.path.exists(INSTALL_ERROR):
        os.remove(INSTALL_ERROR)


if __name__ == "__main__":
    {"install": lambda: install_and_note(False), "lights": lambda: install_and_note(True),
     "remove": remove}[sys.argv[1]]()
