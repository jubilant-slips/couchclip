#!/usr/bin/env python3
"""Runs on the TV, as root. It comes with the app's package, next to the recorder.

  setup.py state | setup [lights]         for the app itself, see index.html
  setup.py install | lights PACKAGE       for tools/install-tv.sh
  setup.py remove                         for tools/install-tv.sh
  setup.py update                         for the clip server, when the package was replaced

Homebrew Channel installs and removes the package, and runs nothing of ours while it
does. So the app does the rest when it is opened for the first time, and the clip server
watches for a new package, or none (watch_package() in server.py).

The recorder is a service, and Homebrew Channel's elevate-service lets it run as root and
capture the screen.
"""
import fcntl
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

# No "-" as in our GitHub name: the TV takes none in the name of a service, which has to start with the app's.
ID = "io.github.jubilantslips.couchclip"
SERVICE = ID + ".service"
APPS = "/media/developer/apps/usr/palm/applications/"
SERVICES = "/media/developer/apps/usr/palm/services/"
HERE = SERVICES + SERVICE  # the recorder, the clip server and this file
ROOT = "/media/developer/couchclip"  # settings and clips: outlive updates, and the app
CONFIG = ROOT + "/config.json"
HOOK = "/var/lib/webosbrew/init.d/70-couchclip"
RING = "/tmp/couchclip"
PROGRESS = "/tmp/couchclip-setup.json"  # how far setup is, for the app
ELEVATE = SERVICES + "org.webosbrew.hbchannel.service/elevate-service"
PICCAP_SERVICE = "org.webosbrew.piccap.service"
PICCAP = SERVICES + PICCAP_SERVICE
PICCAP_BOOT = "/var/lib/webosbrew/init.d/piccapautostart"
INSTALL_ERROR = ROOT + "/install-error.txt"  # for tools/tv-report.sh
PICCAP_OFF = ROOT + "/piccap-off"  # there while the lights are ours: remove puts PicCap back
OLD = "org.couchclip.app"  # up to 0.3.0, which had its programs in ROOT
OLD_FILES = ["app", "engine", "couchclip-save.sh", "ts2mp4.py"]


class Problem(SystemExit):
    """Why it stopped: text for a terminal, and a kind that index.html has words for."""
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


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


def stop_server():
    for folder in (HERE, ROOT + "/app"):
        subprocess.run(["pkill", "-f", folder + "/run.sh loop"])
        subprocess.run(["pkill", "-f", folder + "/server.py"])
        for _ in range(50):
            if subprocess.run(["pgrep", "-f", folder + "/(run.sh loop|server.py)"],
                              stdout=subprocess.DEVNULL).returncode:
                break
            time.sleep(0.1)


def stop_recorder():
    for service in (SERVICE, OLD + ".service"):
        stop(SERVICES + service)


def give_rights():
    """Let the recorder run as root. A new package starts without."""
    ok = subprocess.run([ELEVATE, SERVICE], stdout=subprocess.DEVNULL).returncode == 0
    stop(HERE)  # it may have been started before it had its rights
    return ok


def has_encoder():
    try:
        # Only whether the encoder is there: nothing is encoded.
        out = subprocess.run(["gst-launch-1.0", "fakesrc", "num-buffers=1", "!", "fakesink", "rvenc"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15).stdout.decode(errors="replace")
    except subprocess.TimeoutExpired:
        return True
    except OSError:
        return False
    return "no element" not in out


def piccap_on():
    return bool(piccap_capturing() or piccap_autostart() or os.path.lexists(PICCAP_BOOT))


def check_tv(lights):
    if not os.path.exists(ELEVATE):
        raise Problem("channel", "Homebrew Channel is not installed: the recorder needs it to run as root")
    if not has_encoder():
        raise Problem("encoder", "this TV does not have the video encoder that CouchClip uses (rvenc)")
    if lights and not os.path.exists(PICCAP + "/config.json") and not os.path.exists(CONFIG):
        raise Problem("nolights", "no PicCap settings found to take over the lights with")
    if not lights and piccap_on():
        raise Problem("piccap", "PicCap is on, and the TV lets only one app capture the screen. Either:\n"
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
    took_over = piccap_on() and not os.path.exists(PICCAP_OFF)
    if took_over:
        with open(PICCAP_OFF, "w") as f:
            json.dump({"boot": os.readlink(PICCAP_BOOT) if os.path.islink(PICCAP_BOOT) else "",
                       "autostart": piccap_autostart()}, f)
    piccap_autostart(False)  # first, or it may be started again right after it stops
    if os.path.lexists(PICCAP_BOOT):
        os.remove(PICCAP_BOOT)
    stop(PICCAP)
    return took_over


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


def give_up(kind, why, took_over=False):
    """Leave things as they were: PicCap on if it was, or else an earlier CouchClip, which may
    have had the lights already. Never both: the TV lets only one capture the screen."""
    stop_recorder()
    if took_over:
        piccap_back()
    if os.path.exists(HOOK):
        subprocess.run(["sh", HOOK])
    raise Problem(kind, why)


def find_sound(status):
    """Finding the sound device takes a few seconds. Not finding it is no reason to stop."""
    for _ in range(10):
        replay = status.get("replay") or {}
        if not replay.get("sound"):
            print("sound: off")
            return "off"
        if replay.get("soundDevice"):
            print("sound: from %s" % replay["soundDevice"])
            return "found"
        time.sleep(1)
        status = engine_status()
    print("sound: no device found that is known to carry this TV's sound, so clips are silent for now")
    return "missing"


def install(lights, ipk):
    """What Homebrew Channel does, for install-tv.sh. Then the rest."""
    check_tv(lights)
    stop_server()
    stop_recorder()
    out = luna("luna://com.webos.appInstallService/dev/install",
               {"id": ID, "ipkUrl": os.path.abspath(ipk), "subscribe": True},
               lambda s: '"state":"installed"' in s or "errorText" in s or "failed" in s)
    if '"state":"installed"' not in out:
        give_up("package", "the TV did not take the app:\n" + out[-800:])
    print("app installed")
    start(lights)


def start(lights=False):
    """The package is on the TV. Get it to record, now and whenever the TV starts."""
    check_tv(lights)
    os.makedirs(ROOT + "/clips", exist_ok=True)
    write_config(lights)
    stop_server()
    stop_recorder()
    if not give_rights():
        give_up("rights", "Homebrew Channel could not give the recorder its rights")

    took_over = lights and piccap_off()
    began = time.time()
    status, ok = {}, False
    for _ in range(15):
        status = engine_status()
        ok = status.get("elevated") and status.get("videoBackend") and recording_since(began)
        if ok:
            break
        time.sleep(1)
    if not ok:
        give_up("recorder", "the recorder did not start. It said:\n" + json.dumps(status, indent=2),
                took_over)
    print("recording; video: %s, UI: %s" % (status.get("videoBackend"), status.get("uiBackend")))
    sound = find_sound(status)
    with open(CONFIG) as f:
        server = json.load(f).get("address")
    if server:  # also without "lights": the settings may be from an earlier install
        for _ in range(10):
            if status.get("connected"):
                break
            time.sleep(1)
            status = engine_status()
        print("lights: %s %s" % ("connected to" if status.get("connected") else "no answer yet from", server))

    replaced = remove_old()
    # A link, so that nothing of ours runs at boot once the package is gone.
    os.makedirs(os.path.dirname(HOOK), exist_ok=True)
    if os.path.lexists(HOOK):
        os.remove(HOOK)
    os.chmod(HERE + "/run.sh", 0o755)
    os.symlink(HERE + "/run.sh", HOOK)
    start_server()
    print("clip server running")
    return {"lights": bool(server), "connected": bool(status.get("connected")), "replaced": replaced,
            "sound": sound}


def start_server():
    subprocess.run(["sh", HERE + "/run.sh"], check=True)
    for _ in range(20):
        time.sleep(0.5)
        try:
            urllib.request.urlopen("http://127.0.0.1:8095/", timeout=2)
        except urllib.error.HTTPError:  # 404: it is there
            return
        except OSError:
            pass
    raise Problem("server", "the clip server did not start, see %s/server.log" % ROOT)


def remove_package(app):
    luna("luna://com.webos.appInstallService/dev/remove", {"id": app, "subscribe": True},
         lambda s: not os.path.isdir(APPS + app) or "errorText" in s)


def remove_old():
    """The app under the name it had before, and its programs. Not the settings and clips."""
    there = os.path.isdir(APPS + OLD)
    if there:
        remove_package(OLD)
        print("removed the app under its old name, %s: point your button at the new one" % OLD)
    for name in OLD_FILES:
        path = os.path.join(ROOT, name)
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
    return there


def clean_up():
    """What the package leaves behind, when it is gone. Keeps clips and settings."""
    if os.path.lexists(HOOK):
        os.remove(HOOK)
    stop_recorder()
    shutil.rmtree(RING, ignore_errors=True)  # it is memory
    piccap_back()


def remove():
    stop_server()
    stop_recorder()
    for app in (ID, OLD):
        if os.path.isdir(APPS + app):
            remove_package(app)
    remove_old()
    clean_up()
    print("removed; your clips are still in %s/clips" % ROOT)


def update():
    """The package was replaced, or its server does not run: start again what it has now."""
    stop_server()
    give_rights()
    subprocess.run(["sh", HERE + "/run.sh"], check=True)


def noting(work):
    """Do it, and keep why it failed for a report."""
    try:
        done = work()
    except BaseException as e:
        os.makedirs(ROOT, exist_ok=True)
        with open(INSTALL_ERROR, "w") as f:
            f.write("%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                  e.code if isinstance(e, SystemExit) else traceback.format_exc()))
        print("To report this: install-tv.sh TV_ADDRESS report", file=sys.stderr)
        raise
    if os.path.exists(INSTALL_ERROR):
        os.remove(INSTALL_ERROR)
    return done


def state():
    """What the app has to know before it offers to set things up. Changes nothing."""
    problem = None
    if os.getuid() != 0:
        problem = "root"
    elif not os.path.exists(ELEVATE):
        problem = "channel"
    elif not has_encoder():
        problem = "encoder"
    old = os.path.isdir(APPS + OLD)
    return {"ready": os.path.lexists(HOOK) and not old, "problem": problem, "piccap": piccap_on(), "old": old}


def from_app(lights):
    """start(), telling the app how it went. The app does not wait for this to return,
    because Homebrew Channel started it and may not want to wait that long."""
    def tell(**what):
        with open(PROGRESS + ".new", "w") as f:
            json.dump(what, f)
        os.replace(PROGRESS + ".new", PROGRESS)
    with open(PROGRESS + ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return  # it is already being done: the app follows that one
        tell(busy=True)
        try:
            tell(done=True, **noting(lambda: start(lights)))
        except BaseException as e:
            tell(error=getattr(e, "kind", "failed"))
            raise


def main(what, *args):
    if what in ("install", "lights"):
        noting(lambda: install(what == "lights", *args))
    elif what == "setup":
        from_app(args == ("lights",))
    elif what == "state":
        print(json.dumps(state()))
    else:
        {"remove": remove, "update": update}[what]()


if __name__ == "__main__":
    main(*sys.argv[1:])
